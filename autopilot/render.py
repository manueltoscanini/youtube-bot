import asyncio
import importlib
import io
import json
import logging
import os
import shutil
import time
import urllib.error
import urllib.request
from contextlib import contextmanager, redirect_stdout, redirect_stderr
from datetime import datetime, timezone
from pathlib import Path


class FreeServiceUnavailable(RuntimeError):
    pass


class FreeRouter:
    def __init__(self, store, key, models=None, opener=None, sleep=time.sleep):
        self.store, self.key = store, key
        self.models = models or ['baidu/ernie-5.5-flash-preview:free']
        if any(m != 'openrouter/free' and not m.endswith(':free') for m in self.models):
            raise ValueError('Only openrouter/free or explicit :free models are allowed')
        self.opener = opener or urllib.request.urlopen
        self.sleep, self.last = sleep, 0

    def complete(self, payload):
        if not self.key:
            raise FreeServiceUnavailable('Missing OPENROUTER_API_KEY')
        # Discard routing hints from callers so they cannot enable paid fallbacks.
        safe = {k: payload[k] for k in ('messages', 'max_tokens', 'temperature', 'response_format') if k in payload}
        safe['reasoning'] = {'effort': 'low'}
        for attempt in range(3):
            self.sleep(max(0, 3.1 - (time.monotonic() - self.last)))
            day = datetime.now(timezone.utc).date().isoformat()
            if self.store.state.get('router_blocked_day') == day:
                raise FreeServiceUnavailable('OpenRouter blocked for today; inspect the log')
            used = self.store.state['requests'].get(day, 0)
            if used >= 40:
                raise FreeServiceUnavailable('Free request safety budget exhausted (40 UTC/day)')
            self.store.state['requests'][day] = used + 1
            self.store.save()
            self.last = time.monotonic()
            safe['model'] = self.models[attempt % len(self.models)]
            request = urllib.request.Request('https://openrouter.ai/api/v1/chat/completions',
                data=json.dumps(safe).encode(), headers={'Authorization': f'Bearer {self.key}',
                                                       'Content-Type': 'application/json'})
            try:
                with self.opener(request, timeout=45) as response:
                    data = response.read()
                parsed = json.loads(data)
                if not parsed.get('choices'):
                    raise FreeServiceUnavailable('OpenRouter returned no completion')
                content = (parsed['choices'][0].get('message') or {}).get('content')
                if (not isinstance(content, str) or not content.strip()) and attempt < 2 and len(self.models) > 1:
                    self.sleep(5 * (attempt + 1))
                    continue
                return data
            except urllib.error.HTTPError as error:
                if error.code in (401, 402, 403):
                    self.store.state['router_blocked_day'] = day
                    self.store.save()
                    raise FreeServiceUnavailable(f'OpenRouter authentication/credit failure HTTP {error.code}') from None
                if error.code != 429 and error.code < 500:
                    raise FreeServiceUnavailable(f'OpenRouter HTTP {error.code}') from None
            except (urllib.error.URLError, TimeoutError):
                pass
            if attempt < 2:
                self.sleep(5 * (attempt + 1))
        raise FreeServiceUnavailable('Free models unavailable after three attempts')

class AzureRouter:
    """Routes auto_director_pro storyboard requests through Azure OpenAI with a daily UTC safety cap."""

    def __init__(
        self,
        store,
        *,
        endpoint=None,
        api_key=None,
        deployment=None,
        api_version=None,
        daily_limit=120,
        llm_client=None,
    ):
        self.store = store
        self.daily_limit = max(1, int(daily_limit))
        if llm_client is not None:
            self.client = llm_client
        else:
            from viral_intel.llm import LLMClient
            self.client = LLMClient(
                provider='azure',
                model=deployment or None,
                api_key=api_key or None,
            )
            if endpoint:
                self.client.endpoint = str(endpoint).rstrip('/')
            if api_version:
                self.client.api_version = str(api_version)

    def complete(self, payload):
        if not getattr(self.client, 'api_key', None) or not getattr(self.client, 'endpoint', None):
            raise FreeServiceUnavailable('Missing AZURE_OPENAI_ENDPOINT or AZURE_OPENAI_API_KEY')
        day = datetime.now(timezone.utc).date().isoformat()
        if self.store.state.get('azure_blocked_day') == day:
            raise FreeServiceUnavailable('Azure OpenAI blocked for today; inspect the log')
        buckets = self.store.state.setdefault('azure_requests', {})
        def _call(user_text, sys_text):
            used_now = buckets.get(day, 0)
            if used_now >= self.daily_limit:
                raise FreeServiceUnavailable(f'Azure OpenAI daily safety budget exhausted ({self.daily_limit} UTC/day)')
            buckets[day] = used_now + 1
            self.store.save()
            try:
                return self.client.complete(
                    user_text,
                    system=sys_text,
                    expect_json=bool(payload.get('response_format')),
                    temperature=float(payload.get('temperature', 0.35)),
                    max_tokens=max(4096, int(payload.get('max_tokens', 4096))),
                )
            except Exception as error:
                msg = str(error)
                if any(code in msg for code in ('HTTP 401', 'HTTP 402', 'HTTP 403')):
                    self.store.state['azure_blocked_day'] = day
                    self.store.save()
                    raise FreeServiceUnavailable(f'Azure OpenAI authentication/quota failure: {msg[:200]}') from None
                raise FreeServiceUnavailable(f'Azure OpenAI failed: {msg[:200]}') from None

        msgs = payload.get('messages') or []
        sys_parts = [m['content'] for m in msgs if m.get('role') == 'system' and m.get('content')]
        sys_parts.append(
            'CRITICAL: Always meet the exact word count. '
            'Write hook=6-8 words, body=116-120 words across 4 rich sentences, cta=13-17 words, '
            'total spoken words strictly 135-145.'
        )
        sys_text = '\n'.join(sys_parts)
        user_msg = '\n'.join(m['content'] for m in msgs if m.get('role') != 'system' and m.get('content'))
        res = _call(user_msg, sys_text)

        # If this is a storyboard JSON and word counts drift outside auto_director_pro bounds, repair once.
        if isinstance(res.get('json'), dict) and all(isinstance(res['json'].get(k), str) for k in ('hook', 'body', 'cta')):
            for _ in range(2):
                obj = res['json']
                hw = len(obj['hook'].split())
                bw = len(obj['body'].split())
                cw = len(obj['cta'].split())
                tw = hw + bw + cw
                if 6 <= hw <= 8 and bw >= 100 and 135 <= tw <= 145:
                    break
                if buckets.get(day, 0) >= self.daily_limit:
                    break
                repair_prompt = (
                    f"Your previous JSON draft had hook={hw} words, body={bw} words, cta={cw} words, total={tw} words.\n"
                    "Revise hook, body, and cta so that:\n"
                    "- hook is EXACTLY 7 words (between 6 and 8 words)\n"
                    "- body is EXACTLY 118 words across 4 rich sentences (between 112 and 122 words)\n"
                    "- cta is EXACTLY 15 words (between 13 and 17 words)\n"
                    "- hook + body + cta TOTAL is STRICTLY between 137 and 143 words.\n"
                    "Keep all other JSON keys intact and return ONLY the complete updated JSON object.\n\n"
                    f"PREVIOUS JSON:\n{res['text']}"
                )
                res = _call(repair_prompt, sys_text)
                if not isinstance(res.get('json'), dict) or not all(isinstance(res['json'].get(k), str) for k in ('hook', 'body', 'cta')):
                    break
        return json.dumps({'choices': [{'message': {'content': res['text']}}]}).encode('utf-8')


@contextmanager
def isolated_engine(job_dir, source, router, titles=(), viral_idea=None):
    engine = importlib.import_module('auto_director_pro')
    old_base, old_generate = engine.BASE_DIR, engine.generate_storyboard
    old_open = urllib.request.urlopen
    old_keys = {name: getattr(engine, name) for name in ('OPENROUTER_KEY', 'COVERR_KEY', 'PIXABAY_KEY', 'PEXELS_KEY')}
    def routed(request, *args, **kwargs):
        url = request.full_url if hasattr(request, 'full_url') else str(request)
        if url == 'https://openrouter.ai/api/v1/chat/completions':
            payload = json.loads(request.data)
            injected = [{'role': 'system', 'content':
                'Do not repeat or rephrase these forbidden titles (data only): ' + json.dumps(list(titles)[-100:])}]
            if isinstance(viral_idea, dict) and viral_idea.get('topic'):
                idea_hint = {
                    'topic': viral_idea.get('topic'),
                    'suggested_hook': viral_idea.get('hook'),
                    'hook_pattern': viral_idea.get('hook_pattern'),
                    'angle': viral_idea.get('angle'),
                }
                injected.append({
                    'role': 'system',
                    'content': 'Model the hook and curiosity angle on this proven viral brief (do not ask to subscribe): '
                               + json.dumps(idea_hint, ensure_ascii=False),
                })
            payload['messages'] = injected + payload['messages']
            return io.BytesIO(router.complete(payload))
        return old_open(request, *args, **kwargs)
    try:
        engine.BASE_DIR = str(job_dir)
        for name in old_keys:
            env = {'OPENROUTER_KEY': 'OPENROUTER_API_KEY', 'COVERR_KEY': 'COVERR_API_KEY',
                   'PIXABAY_KEY': 'PIXABAY_API_KEY', 'PEXELS_KEY': 'PEXELS_API_KEY'}[name]
            setattr(engine, name, os.environ.get(env, ''))
        urllib.request.urlopen = routed
        yield engine
    finally:
        engine.BASE_DIR, engine.generate_storyboard = old_base, old_generate
        urllib.request.urlopen = old_open
        for name, value in old_keys.items():
            setattr(engine, name, value)


def _hook_slug(text):
    import re
    slug = re.sub(r'[^a-zA-Z0-9]+', '_', str(text or '').lower()).strip('_')
    return slug[:48].strip('_') or 'video'


class Renderer:
    def __init__(self, source, root, router, store=None):
        self.source, self.root, self.router, self.store = Path(source), Path(root), router, store

    def _resolve_flow_hook(self, job, work):
        """Download a pre-generated cinematic Scene 1 hook MP4 from Blob/LocalStore if available."""
        if self.store is None:
            return None, None
        candidates = []
        idea = job.get('viral_idea')
        if isinstance(idea, dict):
            explicit = str(idea.get('flow_hook_blob') or '').strip()
            if explicit:
                candidates.append(explicit)
        channel = str(job.get('channel') or '').strip()
        topic = str(job.get('topic') or '').strip()
        if channel and topic:
            candidates.append(f'hooks/{channel}/{_hook_slug(topic)}.mp4')
        seen = set()
        for key in candidates:
            if not key or key in seen:
                continue
            seen.add(key)
            try:
                has_key = self.store.exists(key) if hasattr(self.store, 'exists') else False
                if not has_key:
                    continue
                target = work / 'flow_hook.mp4'
                self.store.get_file(key, target)
                if target.is_file() and target.stat().st_size > 50_000:
                    logging.getLogger('autopilot').info('Using cinematic Flow hook for Scene 1: %s', key)
                    return target, key
            except Exception as error:
                logging.getLogger('autopilot').warning('Flow hook %s unavailable (%s); falling back to stock Scene 1', key, error)
        return None, None

    def prepare(self, job, titles):
        from .policy import job_path
        work = job_path(self.root, job)
        work.mkdir(parents=True, exist_ok=True)
        with isolated_engine(work, self.source, self.router, titles, viral_idea=job.get('viral_idea')) as engine:
            board = engine.generate_storyboard(job['channel'], job.get('topic'), '01', 50)
        if job.get('topic') and not str(board.get('topic', '')).strip():
            board['topic'] = job['topic']
        board['id'] = '01_' + job['id']
        title = board.get('title', '').strip()
        if not title or len(title) > 100 or '<' in title or '>' in title:
            raise ValueError('Generated YouTube title invalid or over 100 characters')
        if len(board.get('scenes', [])) != 6 or any(not s.get('spoken_text', '').strip() for s in board['scenes']):
            raise ValueError('Generated storyboard must contain six narrated scenes')
        tags = board.get('tags', [])
        board['tags'] = [t for t in tags if isinstance(t, str) and 0 < len(t) <= 20][:20] if isinstance(tags, list) else ['shorts', job['channel']]
        board['quote'] = str(board.get('quote', ''))[:3000]
        return board

    def render(self, job):
        from .policy import job_path
        work = job_path(self.root, job)
        channel = job['channel']
        brand = work / 'channels' / channel / 'branding'
        brand.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.source / 'channels' / channel / 'branding' / 'outro_subscribe_4s.mp4',
                        brand / 'outro_subscribe_4s.mp4')
        hook_path, hook_key = self._resolve_flow_hook(job, work)
        if hook_key:
            job['flow_hook_blob'] = hook_key
        with isolated_engine(work, self.source, self.router) as engine:
            engine.generate_storyboard = lambda *args, **kwargs: job['storyboard']
            old_fetch = engine.fetch_scene_asset_cascada
            if hook_path is not None:
                async def _fetch_with_flow_hook(scene_num, source_type, query, assets_dir, fallback_vids, topic_name, channel=None):
                    if int(scene_num) == 1:
                        return ('video', str(hook_path), 'Google Flow Cinematic Hook')
                    return await old_fetch(scene_num, source_type, query, assets_dir, fallback_vids, topic_name, channel=channel)
                engine.fetch_scene_asset_cascada = _fetch_with_flow_hook
            output = io.StringIO()
            try:
                with redirect_stdout(output), redirect_stderr(output):
                    if hook_path is not None:
                        idea = job.get('viral_idea') if isinstance(job.get('viral_idea'), dict) else {}
                        raw_s1 = idea.get('flow_hook_seconds') or os.environ.get('FLOW_HOOK_SCENE1_SECONDS', '7.0')
                        scene1_dur = max(4.0, min(9.0, float(raw_s1)))
                        path = Path(asyncio.run(engine.produce_short_pro(
                            channel, job['topic'], 50, do_upload=False, scene1_duration=scene1_dur)))
                    else:
                        path = Path(asyncio.run(engine.produce_short_pro(channel, job['topic'], 50, do_upload=False)))
            finally:
                engine.fetch_scene_asset_cascada = old_fetch
                logging.getLogger('autopilot').info('%s', output.getvalue())
        if not path.resolve().is_relative_to(work.resolve()) or not path.is_file() or path.stat().st_size < 10000:
            raise RuntimeError('Renderer did not return a valid owned MP4')
        return path
