"""Daily Azure job. Default command is an offline plan; publishing needs explicit enablement."""
import argparse
import json
import logging
import os
import pickle
import re
import shutil
import sys
import time
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

from autopilot.policy import (CHANNELS, LOCAL_TZ, DAILY_PER_CHANNEL, DAILY_TOTAL, PUBLISH_HOURS,
                              cleanup_job, daily_uploads, job_path, next_publish_at, queue_summary, similar_title)
from autopilot.render import AzureRouter, FreeRouter, Renderer, FreeServiceUnavailable
from autopilot.state import BlobStore, LocalStore
from autopilot.viral import ViralTopicProvider, seed_local_viral_state
from autopilot.youtube import QuotaExceeded, confirmed, connect

SOURCE = Path(__file__).resolve().parent
LOG = logging.getLogger('autopilot')


def now_local():
    return datetime.now(LOCAL_TZ)


def redact(text):
    for key, value in os.environ.items():
        if len(value) > 6 and any(word in key for word in ('TOKEN', 'SECRET', 'API_KEY', 'PASSWORD')):
            text = text.replace(value, '[redacted]')
    text = re.sub(r'(?i)([?&](?:key|token|api_key)=)[^&\s]+', r'\1[redacted]', text)
    return re.sub(r'https://api.telegram.org/bot[^/\s]+', 'https://api.telegram.org/bot[redacted]', text)


def log_error(channel, error):
    LOG.error('%s: %s: %s', channel, type(error).__name__, redact(str(error)))


class RedactingFilter(logging.Filter):
    def filter(self, record):
        record.msg, record.args = redact(record.getMessage()), ()
        return True


def load_env():
    path = SOURCE / '.env'
    allowed = {'OPENROUTER_API_KEY', 'OPENROUTER_FREE_MODELS', 'PEXELS_API_KEY', 'PIXABAY_API_KEY',
               'COVERR_API_KEY', 'TELEGRAM_BOT_TOKEN', 'TELEGRAM_CHAT_ID',
               'AZURE_OPENAI_ENDPOINT', 'AZURE_OPENAI_API_KEY', 'AZURE_OPENAI_DEPLOYMENT',
               'AZURE_OPENAI_API_VERSION', 'AZURE_OPENAI_DAILY_LIMIT',
               'VIRAL_INTEL_ENABLED', 'VIRAL_INTEL_TOP', 'VIRAL_INTEL_IDEAS'}
    if path.exists():
        for line in path.read_text(encoding='utf-8-sig').splitlines():
            key, sep, value = line.partition('=')
            if sep and key.strip() in allowed:
                os.environ.setdefault(key.strip(), value.strip().strip('\"\''))


def local_catalogs(source, channel):
    folder = Path(source) / 'channels' / channel
    paths = [folder / 'catalog.json', folder / 'catalog_50s.json']
    if channel == 'cryptobite':
        paths.append(Path(source) / 'catalog.json')
    titles = []
    for path in paths:
        if path.exists():
            data = json.loads(path.read_text(encoding='utf-8-sig'))
            titles.extend(x['title'] for x in data if isinstance(x, dict) and x.get('title'))
    return list(dict.fromkeys(titles))


def known_titles(store, channel, remote, exclude=None):
    titles = list(store.get_json(f'seed/{channel}.json', []))
    titles.extend(local_catalogs(SOURCE, channel))
    for job in store.state['jobs'].values():
        if job['channel'] == channel and job['id'] != exclude:
            titles.extend([job.get('topic', ''), job.get('storyboard', {}).get('title', '')])
            titles.extend(job.get('rejected_topics', []))
    # Uploads playlist arrives newest first; the prompt takes the last 100.
    titles.extend(v['snippet']['title'] for v in reversed(remote))
    return list(dict.fromkeys(t for t in reversed(titles) if t))[::-1]


def clean_confirmed(store, job, root):
    if job.get('cleaned'):
        return
    cleanup_job(root, job)
    store.delete(f"pending/{job['id']}.mp4")
    if job.get('flow_hook_blob'):
        store.delete(job['flow_hook_blob'])
    job['cleaned'] = True
    store.save()


def reserved_times(remote, jobs, channel):
    dates = {v['id']: v['status']['publishAt'] for v in remote if v.get('status', {}).get('publishAt')}
    for job in jobs.values():
        if job['channel'] == channel and job.get('confirmed') and job.get('publish_at'):
            dates.setdefault(job.get('video_id', job['id']), job['publish_at'])
    return list(dates.values())


def wait_confirmed(client, video_id, job, sleep=time.sleep, max_attempts=None):
    attempts = max_attempts if max_attempts is not None else max(1, int(os.environ.get('AUTOPILOT_WAIT_ATTEMPTS', '12')))
    for attempt in range(attempts):
        video = client.get(video_id)
        if confirmed(video, job):
            return True
        if video and (video.get('status', {}).get('uploadStatus') in ('failed', 'rejected', 'deleted') or
                      video.get('processingDetails', {}).get('processingStatus') in ('failed', 'terminated')):
            return False
        if attempt < attempts - 1:
            sleep(5)
    return False


def reconcile(store, client, channel, root):
    remote = client.scan()
    for job in list(store.state['jobs'].values()):
        if job['channel'] != channel:
            continue
        if job['status'] == 'uploaded':
            clean_confirmed(store, job, root)
        elif job['status'] in ('uploading', 'uncertain'):
            marker = f"[autopilot:{job['id']}]"
            matches = [v for v in remote if marker in v.get('snippet', {}).get('description', '')]
            if not matches and job.get('video_id'):
                video = client.get(job['video_id'])
                matches = [video] if video else []
            if len(matches) == 1 and confirmed(matches[0], job):
                job.update(status='uploaded', confirmed=True, video_id=matches[0]['id'])
                store.save()
                clean_confirmed(store, job, root)
            else:
                job['status'] = 'uncertain'
                store.save()
    return remote


def discard_unuploaded(root, job):
    if job.get('upload_day'):
        raise RuntimeError('Cannot discard a job with an upload intent')
    path = job_path(root, job)
    if path.exists():
        if any(p.is_symlink() or getattr(p, 'is_junction', lambda: False)() for p in path.rglob('*')):
            raise RuntimeError('Links in unuploaded job')
        shutil.rmtree(path)


def run_daily(store, clients, renderer, root, topic_provider=None, batch_per_channel=None):
    jobs = store.state['jobs']
    day = now_local().date().isoformat()
    failures = store.state.setdefault('channel_failures', {}).setdefault(day, {})
    if batch_per_channel:
        cleared = [ch for ch in clients if failures.pop(ch, None) is not None]
        if cleared:
            store.save()
    baseline_per_channel = {ch: daily_uploads(jobs, day, ch) for ch in clients}
    baseline_total = daily_uploads(jobs, day)
    per_channel_limit = (lambda ch: baseline_per_channel[ch] + batch_per_channel) if batch_per_channel else (lambda ch: DAILY_PER_CHANNEL)
    total_limit = (baseline_total + batch_per_channel * len(clients)) if batch_per_channel else DAILY_TOTAL
    ordered = []
    now = now_local()
    for index, (channel, client) in enumerate(clients.items()):
        try:
            remote = reconcile(store, client, channel, root)
            queued = queue_summary(remote, now)['count']
            ordered.append((queued, index, channel, client, remote))
        except (QuotaExceeded, FreeServiceUnavailable) as error:
            store.state.setdefault('run_errors', {}).setdefault(day, []).append(redact(str(error))[:300])
            store.save()
            log_error(channel, error)
            return
        except Exception as error:
            failures[channel] = redact(f'{type(error).__name__}: {error}')[:300]
            store.save()
            log_error(channel, error)
    ordered.sort(key=lambda item: (item[0], item[1]))
    if ordered:
        LOG.info('Channel priority (shortest queue first): %s',
                 ', '.join(f'{channel}={queued}' for queued, _, channel, _, _ in ordered))
    for _, _, channel, client, remote in ordered:
        try:
            if any(j['channel'] == channel and j['status'] in ('uncertain', 'uploading') for j in jobs.values()):
                LOG.error('%s: unresolved upload; channel paused until reconciliation', channel)
                continue
            if channel in failures:
                continue
            while daily_uploads(jobs, day, channel) < per_channel_limit(channel) and daily_uploads(jobs, day) < total_limit:
                active = [j for j in jobs.values() if j['channel'] == channel and j['status'] in ('preparing', 'rendering', 'ready')]
                if active:
                    job = active[0]
                else:
                    pending = sum(j['status'] in ('preparing', 'rendering', 'ready', 'uploading', 'uncertain') for j in jobs.values())
                    if pending >= 12:
                        raise RuntimeError('Pending backlog is full; inspect unresolved jobs')
                    job = {'id': uuid.uuid4().hex, 'channel': channel, 'status': 'preparing',
                           'created_at': now_local().isoformat(), 'attempts': 0, 'rejected_topics': []}
                    jobs[job['id']] = job
                    store.save()
                if job['status'] != 'ready':
                    while job['attempts'] < 3:
                        job['attempts'] += 1
                        store.save()
                        try:
                            remote = client.scan()
                            titles = known_titles(store, channel, remote, job['id']) + job['rejected_topics']
                            job.pop('topic', None)
                            job.pop('viral_idea', None)
                            if topic_provider is not None:
                                idea = topic_provider.next_idea(channel, titles, job_id=job['id'])
                                if idea and idea.get('topic'):
                                    job['topic'] = idea['topic']
                                    job['viral_idea'] = idea
                            job['storyboard'] = renderer.prepare(job, titles)
                            job['topic'] = job['storyboard']['topic']
                            if any(similar_title(job['topic'], t) for t in titles):
                                raise ValueError('Proposed topic resembles an existing topic')
                            if any(similar_title(job['storyboard']['title'], t) for t in titles):
                                raise ValueError('Generated title resembles an existing topic')
                            job['status'] = 'rendering'
                            store.save()
                            path = renderer.render(job)
                            store.put_file(f"pending/{job['id']}.mp4", path)
                            job['status'] = 'ready'
                            store.save()
                            break
                        except (QuotaExceeded, FreeServiceUnavailable):
                            raise
                        except Exception as error:
                            log_error(channel, error)
                            job['rejected_topics'].extend([job.get('topic', ''), job.get('storyboard', {}).get('title', '')])
                            job['status'] = 'preparing'
                            store.save()
                            discard_unuploaded(root, job)
                    if job['status'] != 'ready':
                        job['status'] = 'failed'
                        store.save()
                        discard_unuploaded(root, job)
                        store.delete(f"pending/{job['id']}.mp4")
                        raise RuntimeError('Generation failed after three attempts; skipping channel today')
                # Rescan immediately before the only insertion point, including manual uploads.
                remote = client.scan()
                titles = known_titles(store, channel, remote, job['id'])
                if any(similar_title(job['storyboard']['title'], t) or similar_title(job['topic'], t) for t in titles):
                    job['rejected_topics'].extend([job['topic'], job['storyboard']['title']])
                    job['status'] = 'preparing' if job['attempts'] < 3 else 'failed'
                    store.save()
                    discard_unuploaded(root, job)
                    store.delete(f"pending/{job['id']}.mp4")
                    if job['status'] == 'failed':
                        raise RuntimeError('Three duplicate/generation attempts; skipping channel today')
                    LOG.warning('%s: duplicate detected before upload; choosing a new topic', channel)
                    continue
                day = now_local().date().isoformat()
                if daily_uploads(jobs, day, channel) >= per_channel_limit(channel) or daily_uploads(jobs, day) >= total_limit:
                    break
                job['publish_at'] = next_publish_at(reserved_times(remote, jobs, channel), now_local())
                work = job_path(root, job)
                work.mkdir(parents=True, exist_ok=True)
                path = work / 'upload.mp4'
                store.get_file(f"pending/{job['id']}.mp4", path)
                # A durable intent consumes a daily slot even if the server response is lost.
                job.update(status='uploading', upload_day=day, confirmed=False)
                store.save()
                try:
                    job['video_id'] = client.upload(path, job)
                    store.save()
                    if not wait_confirmed(client, job['video_id'], job):
                        raise RuntimeError('YouTube has not confirmed processing and the expected private schedule')
                except Exception as error:
                    job['status'] = 'uncertain'
                    store.save()
                    if b'quotaExceeded' in getattr(error, 'content', b''):
                        raise QuotaExceeded('YouTube quota exhausted during upload') from error
                    raise
                job.update(status='uploaded', confirmed=True)
                store.save()
                clean_confirmed(store, job, root)
                LOG.info('%s: scheduled %s at %s', channel, job['video_id'], job['publish_at'])
        except (QuotaExceeded, FreeServiceUnavailable) as error:
            store.state.setdefault('run_errors', {}).setdefault(day, []).append(redact(str(error))[:300])
            store.save()
            log_error(channel, error)
            break
        except Exception as error:
            failures[channel] = redact(f'{type(error).__name__}: {error}')[:300]
            store.save()
            log_error(channel, error)


def telegram_sender(text):
    token, chat = os.environ['TELEGRAM_BOT_TOKEN'], os.environ['TELEGRAM_CHAT_ID']
    request = urllib.request.Request(f'https://api.telegram.org/bot{token}/sendMessage',
        data=json.dumps({'chat_id': chat, 'text': text}).encode(), headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=20) as response:
        if not json.load(response).get('ok'):
            raise RuntimeError('Telegram rejected the report')


def collect_queues(clients, now=None):
    now = now or now_local()
    queues = {}
    for channel in CHANNELS:
        queues[channel] = None
        if channel not in clients:
            continue
        try:
            queues[channel] = queue_summary(clients[channel].scan(), now)
            LOG.info('%s: %s future scheduled videos', channel, queues[channel]['count'])
        except Exception as error:
            log_error(f'Queue {channel}', error)
    return queues


def report(store, day, sender=None, queues=None):
    if sender is None and not (os.environ.get('TELEGRAM_BOT_TOKEN') and os.environ.get('TELEGRAM_CHAT_ID')):
        return
    if day in store.state['reports']:
        return
    today = [j for j in store.state['jobs'].values() if j.get('upload_day') == day]
    done = [j for j in today if j['status'] == 'uploaded' and j.get('confirmed')]
    lines = [f'Piloto {day}: {len(done)}/{DAILY_TOTAL} videos programados y confirmados.']
    for channel in CHANNELS:
        queue = (queues or {}).get(channel)
        lines.append(f"{channel}: {sum(j['channel'] == channel for j in done)}/{DAILY_PER_CHANNEL} hoy.")
        if queue is None:
            lines.append('Cola no verificada: revisar acceso a YouTube; no se presume vacía.')
            continue
        if queue['low']:
            lines.append(f"ALERTA {channel}: quedan {queue['count']} videos programados "
                         f"(~{queue['days']:g} días a {DAILY_PER_CHANNEL}/día). Reserva de una semana o menos.")
        else:
            lines.append(f"Cola: {queue['count']} videos (~{queue['days']:g} días a {DAILY_PER_CHANNEL}/día).")
        if queue['last_publish_at']:
            lines.append(f"Último programado (UTC-3): {queue['last_publish_at']}")
    lines.append(f"Uncertain uploads: {sum(j['status'] == 'uncertain' for j in store.state['jobs'].values())}")
    lines.extend(f'{c}: {error}' for c, error in store.state.get('channel_failures', {}).get(day, {}).items())
    lines.extend(store.state.get('run_errors', {}).get(day, []))
    if store.state.get('router_blocked_day') == datetime.now(timezone.utc).date().isoformat():
        lines.append('OpenRouter blocked: check credentials/credit. No paid fallback was used.')
    if store.state.get('azure_blocked_day') == datetime.now(timezone.utc).date().isoformat():
        lines.append('Azure OpenAI blocked: check endpoint/key/quota.')
    store.state['reports'][day] = 'sending'
    store.save()
    try:
        (sender or telegram_sender)(redact('\n'.join(lines))[:4000])
        store.state['reports'][day] = 'sent'
    except Exception as error:
        store.state['reports'][day] = 'uncertain'
        log_error('Telegram', error)
    store.save()


def import_local(store, source):
    # Only load pickle files from the owner's trusted local project, never from the cloud.
    for channel in CHANNELS:
        path = Path(source) / 'channels' / channel / 'token.pickle'
        with open(path, 'rb') as stream:
            credentials = pickle.load(stream)
        data = json.loads(credentials.to_json())
        if not data.get('refresh_token'):
            raise RuntimeError(f'{channel}: missing refresh token')
        data.pop('token', None)
        data.pop('expiry', None)
        store.put_json(f'credentials/{channel}.json', data)
        store.put_json(f'seed/{channel}.json', local_catalogs(source, channel))
    seed_local_viral_state(store, source)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', nargs='?', default='plan', choices=('plan', 'import-local', 'check', 'reconcile', 'run'))
    parser.add_argument('--state-dir', default=str(SOURCE / '.autopilot-state'))
    parser.add_argument('--work-dir', default=os.environ.get('AUTOPILOT_WORK_DIR', str(SOURCE / '.autopilot-work')))
    args = parser.parse_args(argv)
    if args.command == 'plan':
        hours = ' / '.join(f'{hour:02d}:00' for hour in PUBLISH_HOURS)
        print(f'Azure daily job: 12:00 UTC. Publish {hours} UTC-3. Max {DAILY_PER_CHANNEL}/channel, {DAILY_TOTAL}/day.')
        print(f'Daily Telegram report warns when any channel has {DAILY_PER_CHANNEL * 7} or fewer future scheduled videos (7 days at {DAILY_PER_CHANNEL}/day).')
        print('OpenRouter: free only; max 40 requests/UTC day. No generation or upload in plan mode.')
        print('Commands: import-local, check (read YouTube), reconcile, run (requires AUTOPILOT_ENABLED=true).')
        return 0
    load_env()
    if args.command == 'run' and os.environ.get('AUTOPILOT_ENABLED', '').lower() != 'true':
        parser.error('Publishing disabled; set AUTOPILOT_ENABLED=true deliberately')
    root = Path(args.work_dir)
    root.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s',
                        handlers=[logging.FileHandler(root / 'autopilot.log', encoding='utf-8'), logging.StreamHandler()])
    LOG.addFilter(RedactingFilter())
    store = BlobStore(os.environ['AZURE_STORAGE_ACCOUNT_URL'], os.environ.get('AZURE_STORAGE_CONTAINER', 'autopilot')) if os.environ.get('AZURE_STORAGE_ACCOUNT_URL') else LocalStore(args.state_dir)
    try:
        with store:
            if args.command == 'import-local':
                import_local(store, SOURCE)
                print('Imported OAuth credentials and title seeds to private state storage. No uploads.')
                return 0
            selected_channels = list(CHANNELS)
            raw_channels = os.environ.get('AUTOPILOT_CHANNELS', '').strip()
            if raw_channels:
                requested = [c.strip().lower() for c in raw_channels.split(',') if c.strip()]
                invalid = [c for c in requested if c not in CHANNELS]
                if invalid:
                    raise ValueError(f'Unknown AUTOPILOT_CHANNELS: {invalid}')
                selected_channels = requested
            batch_per_channel = None
            raw_batch = os.environ.get('AUTOPILOT_BATCH_PER_CHANNEL', '').strip()
            if raw_batch:
                batch_per_channel = max(1, int(raw_batch))
            is_override_batch = bool(raw_channels or batch_per_channel)

            clients = {}
            check_result = {'checked_at': now_local().isoformat(), 'channels': {}, 'errors': {}}
            for channel in selected_channels:
                try:
                    clients[channel] = connect(store, channel)
                    if args.command == 'check':
                        remote = clients[channel].scan()
                        check_result['channels'][channel] = {'video_count': len(remote), 'channel_verified': True}
                        print(f'{channel}: {len(remote)} existing videos; authenticated channel verified.')
                    elif args.command == 'reconcile':
                        reconcile(store, clients[channel], channel, root)
                except Exception as error:
                    log_error(channel, error)
                    check_result['errors'][channel] = redact(f'{type(error).__name__}: {error}')[:300]
                    if args.command == 'run':
                        day = now_local().date().isoformat()
                        store.state.setdefault('channel_failures', {}).setdefault(day, {})[channel] = redact(f'{type(error).__name__}: {error}')[:300]
                        store.save()
                    clients.pop(channel, None)
            if args.command == 'check':
                store.put_json('checks/latest.json', check_result)
            if args.command == 'run':
                use_azure = bool(os.environ.get('AZURE_OPENAI_ENDPOINT') and os.environ.get('AZURE_OPENAI_API_KEY'))
                if use_azure:
                    daily_limit = int(os.environ.get('AZURE_OPENAI_DAILY_LIMIT', '200'))
                    router = AzureRouter(
                        store,
                        endpoint=os.environ.get('AZURE_OPENAI_ENDPOINT'),
                        api_key=os.environ.get('AZURE_OPENAI_API_KEY'),
                        deployment=os.environ.get('AZURE_OPENAI_DEPLOYMENT', 'gpt-5.4-mini'),
                        api_version=os.environ.get('AZURE_OPENAI_API_VERSION', '2024-12-01-preview'),
                        daily_limit=daily_limit,
                    )
                    LOG.info('LLM provider: Azure OpenAI (%s)', router.client.deployment)
                else:
                    router = FreeRouter(store, os.environ.get('OPENROUTER_API_KEY', ''),
                        models=os.environ.get('OPENROUTER_FREE_MODELS', 'baidu/ernie-5.5-flash-preview:free,openrouter/free').split(','))
                    LOG.info('LLM provider: OpenRouter free')
                viral_flag = os.environ.get('VIRAL_INTEL_ENABLED', 'true' if use_azure else 'false').lower()
                topic_provider = None
                if viral_flag == 'true':
                    default_ideas = max(6, (batch_per_channel or 6) + 2)
                    topic_provider = ViralTopicProvider(
                        store,
                        SOURCE,
                        llm_client=router.client if use_azure else None,
                        top_outliers=int(os.environ.get('VIRAL_INTEL_TOP', '3')),
                        ideas_per_batch=int(os.environ.get('VIRAL_INTEL_IDEAS', str(default_ideas))),
                        youtube_clients=clients,
                    )
                    LOG.info('Viral Intel topic provider enabled (top=%s, ideas=%s)',
                             topic_provider.top_outliers, topic_provider.ideas_per_batch)
                day = now_local().date().isoformat()
                before_confirmed = sum(
                    j.get('upload_day') == day and j.get('confirmed', False) and j.get('channel') in selected_channels
                    for j in store.state['jobs'].values()
                )
                try:
                    run_daily(
                        store,
                        clients,
                        Renderer(SOURCE, root, router, store=store),
                        root,
                        topic_provider=topic_provider,
                        batch_per_channel=batch_per_channel,
                    )
                finally:
                    if not is_override_batch:
                        report(store, now_local().date().isoformat(), queues=collect_queues(clients))
                        store.put_file(f"logs/{now_local().date().isoformat()}.log", root / 'autopilot.log')
                    else:
                        stamp = now_local().strftime('%Y-%m-%d_%H%M%S')
                        tag = '-'.join(selected_channels)
                        store.put_file(f"logs/batch-{tag}-{stamp}.log", root / 'autopilot.log')
        if args.command == 'run':
            day = now_local().date().isoformat()
            if batch_per_channel:
                after_confirmed = sum(
                    j.get('upload_day') == day and j.get('confirmed', False) and j.get('channel') in selected_channels
                    for j in store.state['jobs'].values()
                )
                return 0 if (after_confirmed - before_confirmed) >= batch_per_channel * len(selected_channels) else 1
            done = sum(j.get('upload_day') == day and j.get('confirmed', False) for j in store.state['jobs'].values())
            return 0 if done == DAILY_TOTAL else 1
        return 0 if len(clients) == len(selected_channels) else 1
    except Exception as error:
        log_error('Autopilot stopped', error)
        return 1


if __name__ == '__main__':
    sys.exit(main())
