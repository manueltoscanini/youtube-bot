"""One supervised batch of ten authored CryptoBite shorts; daily policy stays unchanged."""
import copy
import json
import logging
import os
import time
from pathlib import Path

import autopilot_standard as pilot
from autopilot.policy import daily_uploads, similar_title
from autopilot.render import Renderer
from autopilot.state import BlobStore
from autopilot.youtube import confirmed, connect

TRIAL_KEY = 'trials/crypto10-20261121.json'


class PreparedRenderer(Renderer):
    def __init__(self, source, root, router, boards):
        super().__init__(source, root, router)
        self.boards = boards

    def prepare(self, job, titles):
        if job['channel'] != 'cryptobite':
            raise ValueError('This trial is exclusively for CryptoBite')
        for row in self.boards:
            if any(similar_title(row['topic'], t) or similar_title(row['title'], t) for t in titles):
                continue
            words = [len(text.split()) for text in row['texts']]
            if len(words) != 6 or not 135 <= sum(words) <= 145 or not 6 <= words[0] <= 8:
                raise ValueError('Incomplete authored script')
            board = {k: row[k] for k in ('topic', 'title', 'card_title', 'topic_label')}
            board.update(id='01_' + job['id'], tags=['shorts', 'cryptobite', 'blockchain'],
                         quote='Educational explanation.\nSource: ' + row['reference'],
                         scenes=[{'scene_num': i + 1, 'spoken_text': text,
                                  'source_type': ('pexels_video', 'coverr_video', 'pixabay_video')[i % 3],
                                  'search_query': row['queries'][i]} for i, text in enumerate(row['texts'])])
            return board
        raise ValueError('All ten authored topics already exist or were rejected')


def wait_for_processing(client, video_id, job, sleep=time.sleep):
    for attempt in range(180):
        video = client.get(video_id)
        if confirmed(video, job):
            return True
        if video and (video.get('status', {}).get('uploadStatus') in ('failed', 'rejected', 'deleted') or
                      video.get('processingDetails', {}).get('processingStatus') in ('failed', 'terminated')):
            return False
        if attempt % 12 == 0:
            pilot.LOG.info('Waiting for YouTube processing: %s', video_id)
        if attempt < 179:
            sleep(5)
    return False


def trial_limits(jobs, baseline_ids, day):
    used = sum(j['channel'] == 'cryptobite' and key not in baseline_ids and bool(j.get('upload_day'))
               for key, j in jobs.items())
    remaining = max(0, 10 - used)
    return (daily_uploads(jobs, day, 'cryptobite') + remaining,
            daily_uploads(jobs, day) + remaining)


def main():
    if os.environ.get('AUTOPILOT_ENABLED', '').lower() != 'true':
        raise RuntimeError('Publishing must be explicitly enabled')
    root = Path(os.environ.get('AUTOPILOT_WORK_DIR', '/work'))
    root.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.WARNING, format='%(asctime)s %(levelname)s %(message)s',
                        handlers=[logging.FileHandler(root / 'autopilot.log', encoding='utf-8'), logging.StreamHandler()])
    pilot.LOG.setLevel(logging.INFO)
    pilot.LOG.addFilter(pilot.RedactingFilter())
    boards = json.loads((Path(__file__).parent / 'crypto10_storyboards.json').read_text(encoding='utf-8'))
    with BlobStore(os.environ['AZURE_STORAGE_ACCOUNT_URL'], os.environ.get('AZURE_STORAGE_CONTAINER', 'autopilot')) as store:
        try:
            client = connect(store, 'cryptobite')
            remote = pilot.reconcile(store, client, 'cryptobite', root)
            if any(j['channel'] == 'cryptobite' and j['status'] in ('uploading', 'uncertain')
                   for j in store.state['jobs'].values()):
                raise RuntimeError('Resolve existing uncertain CryptoBite uploads before this trial')
            trial = store.get_json(TRIAL_KEY)
            if trial is None:
                trial = {'started_at': pilot.now_local().isoformat(), 'baseline_ids': list(store.state['jobs']),
                         'baseline_videos': {v['id']: v.get('status', {}) for v in remote}}
                store.put_json(TRIAL_KEY, trial)
            day = pilot.now_local().date().isoformat()
            previous = (pilot.DAILY_PER_CHANNEL, pilot.DAILY_TOTAL, pilot.wait_confirmed)
            pilot.DAILY_PER_CHANNEL, pilot.DAILY_TOTAL = trial_limits(store.state['jobs'], trial['baseline_ids'], day)
            pilot.wait_confirmed = wait_for_processing
            failures = store.state.setdefault('channel_failures', {}).setdefault(day, {})
            if 'cryptobite' in failures:
                trial.setdefault('prior_failure', failures.pop('cryptobite'))
                store.put_json(TRIAL_KEY, trial)
                store.save()
            try:
                pilot.run_daily(store, {'cryptobite': client}, PreparedRenderer(pilot.SOURCE, root, None, boards), root)
            finally:
                pilot.DAILY_PER_CHANNEL, pilot.DAILY_TOTAL, pilot.wait_confirmed = previous
            jobs = [j for key, j in store.state['jobs'].items()
                    if key not in trial['baseline_ids'] and j['channel'] == 'cryptobite' and j.get('upload_day')]
            videos = [client.get(j['video_id']) for j in jobs if j.get('video_id')]
            trial['verified_at'] = pilot.now_local().isoformat()
            trial['videos'] = [{'id': v['id'], 'title': v['snippet']['title'], 'status': v.get('status', {}),
                                'processing': v.get('processingDetails', {})} for v in videos if v]
            trial['confirmed'] = sum(confirmed(v, j) for v, j in zip(videos, [j for j in jobs if j.get('video_id')]))
            trial['complete'] = len(jobs) == trial['confirmed'] == 10
            store.put_json(TRIAL_KEY, trial)
            pilot.LOG.info('CryptoBite trial confirmed %s/10', trial['confirmed'])
            return 0 if trial['complete'] else 1
        finally:
            store.put_file('trials/crypto10-20261121.log', root / 'autopilot.log')


if __name__ == '__main__':
    raise SystemExit(main())
