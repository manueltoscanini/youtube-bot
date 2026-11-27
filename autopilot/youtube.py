import json
from datetime import datetime, timezone

from .policy import CHANNELS, parse_time


class QuotaExceeded(RuntimeError):
    pass


def execute(request):
    try:
        return request.execute(num_retries=2)
    except Exception as error:
        if b'quotaExceeded' in getattr(error, 'content', b''):
            raise QuotaExceeded('YouTube daily quota exhausted') from error
        raise


def connect(store, channel):
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build
    data = store.get_json(f'credentials/{channel}.json')
    if not data or not data.get('refresh_token'):
        raise RuntimeError(f'{channel}: import OAuth credentials first')
    creds = Credentials.from_authorized_user_info(data)
    if not creds.valid:
        # No InstalledAppFlow here: invalid grants require deliberate local reauthorization.
        creds.refresh(Request())
        store.put_json(f'credentials/{channel}.json', json.loads(creds.to_json()))
    return YouTube(build('youtube', 'v3', credentials=creds, cache_discovery=False), store, channel)


class YouTube:
    def __init__(self, service, store, channel):
        self.service, self.store, self.channel = service, store, channel

    def scan(self):
        items = execute(self.service.channels().list(part='snippet,contentDetails', mine=True)).get('items', [])
        if len(items) != 1:
            raise RuntimeError('Expected exactly one authenticated YouTube channel')
        channel = items[0]
        pinned = self.store.state['channel_ids'].get(self.channel)
        if ((pinned and channel['id'] != pinned) or
                (not pinned and channel['snippet'].get('customUrl', '').lower() != CHANNELS[self.channel].lower())):
            raise RuntimeError(f'{self.channel}: OAuth token belongs to a different channel')
        self.store.state['channel_ids'][self.channel] = channel['id']
        self.store.save()
        playlist = channel['contentDetails']['relatedPlaylists']['uploads']
        ids, token, seen, total = [], None, set(), None
        while True:
            args = {'part': 'contentDetails', 'playlistId': playlist, 'maxResults': 50}
            if token:
                args['pageToken'] = token
            data = execute(self.service.playlistItems().list(**args))
            if not isinstance(data.get('items'), list):
                raise RuntimeError('Malformed YouTube playlist page')
            page_total = data.get('pageInfo', {}).get('totalResults')
            if page_total is not None:
                if not isinstance(page_total, int) or (total is not None and page_total != total):
                    raise RuntimeError('Playlist changed during scan; retry a complete scan later')
                total = page_total
            page_ids = [item['contentDetails']['videoId'] for item in data['items']]
            if any(not isinstance(vid, str) or not vid for vid in page_ids):
                raise RuntimeError('Playlist contains invalid video IDs')
            ids.extend(page_ids)
            token = data.get('nextPageToken')
            if not token:
                break
            if token in seen:
                raise RuntimeError('YouTube pagination repeated a page')
            seen.add(token)
        if total is not None and len(ids) != total:
            raise RuntimeError('Incomplete or inconsistent YouTube playlist scan')
        ids = list(dict.fromkeys(ids))
        videos = []
        for start in range(0, len(ids), 50):
            batch = ids[start:start + 50]
            items = execute(self.service.videos().list(
                part='snippet,status,processingDetails', id=','.join(batch))).get('items', [])
            if len(items) != len(batch) or {item['id'] for item in items} != set(batch):
                raise RuntimeError('Incomplete YouTube scan; resolve deleted/inaccessible playlist entries before running')
            by_id = {item['id']: item for item in items}
            videos.extend(by_id[vid] for vid in batch)
        return videos

    def get(self, video_id):
        items = execute(self.service.videos().list(part='snippet,status,processingDetails', id=video_id)).get('items', [])
        return items[0] if items else None

    def upload(self, path, job):
        from googleapiclient.http import MediaFileUpload
        if parse_time(job['publish_at']) <= datetime.now(timezone.utc):
            raise ValueError('Refusing publishAt in the past')
        self.store.assert_owned()
        board = job['storyboard']
        request = self.service.videos().insert(
            part='snippet,status', notifySubscribers=False,
            body={'snippet': {'title': board['title'][:100],
                              'description': f"{board.get('quote', '')}\n\n[autopilot:{job['id']}]",
                              'tags': board.get('tags', [])[:20], 'categoryId': '27'},
                  'status': {'privacyStatus': 'private', 'publishAt': job['publish_at'],
                             'selfDeclaredMadeForKids': False}},
            media_body=MediaFileUpload(str(path), chunksize=8 * 1024 * 1024, resumable=True))
        result = None
        while result is None:
            self.store.assert_owned()
            # No automatic media retries: an ambiguous final response must be reconciled.
            _, result = request.next_chunk(num_retries=0)
        return result['id']


def confirmed(video, job):
    if not video or f"[autopilot:{job['id']}]" not in video.get('snippet', {}).get('description', ''):
        return False
    status = video.get('status', {})
    processing = video.get('processingDetails', {}).get('processingStatus')
    if (status.get('uploadStatus') in ('failed', 'rejected', 'deleted') or
            processing in ('failed', 'terminated', 'processing')):
        return False
    if status.get('uploadStatus') != 'processed' and processing != 'succeeded':
        return False
    if status.get('privacyStatus') == 'private' and status.get('publishAt'):
        return parse_time(status['publishAt']) == parse_time(job['publish_at'])
    # A previous run may already have reached its scheduled publication time.
    return status.get('privacyStatus') == 'public' and parse_time(job['publish_at']) <= datetime.now(timezone.utc)
