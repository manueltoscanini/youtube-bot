import re
import shutil
import unicodedata
from collections import Counter
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path

CHANNELS = {'cosmobite': '@CosmoBite60', 'mythosbite': '@MythosBite', 'cryptobite': '@CryptoBite60'}
LOCAL_TZ = timezone(timedelta(hours=-3))
PUBLISH_HOURS = (9, 11, 13, 15, 17, 20)
DAILY_PER_CHANNEL = len(PUBLISH_HOURS)
DAILY_TOTAL = DAILY_PER_CHANNEL * len(CHANNELS)
QUEUE_WARNING_DAYS = 7


def normalize_title(title):
    title = re.sub(r'#\w+', '', title.lower())
    title = ''.join(c for c in unicodedata.normalize('NFKD', title) if not unicodedata.combining(c))
    return ' '.join(re.sub(r'[^a-z0-9 ]', ' ', title).split())


def similar_title(left, right):
    a, b = normalize_title(left), normalize_title(right)
    if not a or not b:
        return False
    stop = {'the', 'a', 'an', 'of', 'and', 'in', 'to', 'why', 'how'}
    x, y = set(a.split()) - stop, set(b.split()) - stop
    return a == b or SequenceMatcher(None, a, b).ratio() >= .88 or bool(x and y and len(x & y) / len(x | y) >= .8)


def parse_time(value):
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('Timestamp must include a timezone')
    return result


def next_publish_at(existing, now):
    tail = [parse_time(t).astimezone(LOCAL_TZ) for t in existing]
    earliest = now.astimezone(LOCAL_TZ) + timedelta(hours=2)
    counts = Counter(t.date() for t in tail)
    last = max(tail, default=earliest - timedelta(seconds=1))
    day = max(earliest.date(), last.date())
    for _ in range(3660):
        if counts[day] < DAILY_PER_CHANNEL:
            for hour in PUBLISH_HOURS:
                slot = datetime(day.year, day.month, day.day, hour, tzinfo=LOCAL_TZ)
                if slot >= earliest and slot > last:
                    return slot.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
        day += timedelta(days=1)
    raise RuntimeError('Schedule exceeds ten years')


def queue_summary(videos, now):
    dates = {}
    for video in videos:
        status = video.get('status', {})
        if (status.get('privacyStatus') != 'private' or not status.get('publishAt') or
                status.get('uploadStatus') in ('failed', 'rejected', 'deleted') or
                video.get('processingDetails', {}).get('processingStatus') in ('failed', 'terminated')):
            continue
        date = parse_time(status['publishAt'])
        if date > now:
            dates[video['id']] = date
    count = len(dates)
    return {'count': count, 'days': round(count / DAILY_PER_CHANNEL, 1),
            'low': count <= DAILY_PER_CHANNEL * QUEUE_WARNING_DAYS,
            'last_publish_at': max(dates.values()).astimezone(LOCAL_TZ).isoformat() if dates else None}


def daily_uploads(jobs, day, channel=None):
    return sum(j.get('upload_day') == day and (channel is None or j['channel'] == channel)
               for j in jobs.values())


def job_path(root, job):
    if not re.fullmatch(r'[a-f0-9]{32}', job['id']):
        raise ValueError('Invalid job ID')
    root = Path(root).resolve()
    target = root / job['id']
    if target.is_symlink() or target.resolve().parent != root:
        raise ValueError('Unsafe job directory')
    return target


def cleanup_job(root, job):
    if job.get('status') != 'uploaded' or not job.get('confirmed'):
        raise ValueError('Upload has not been confirmed')
    target = job_path(root, job)
    if target.exists():
        # Never follow nested junctions/symlinks during recursive cleanup.
        if any(p.is_symlink() or getattr(p, 'is_junction', lambda: False)() for p in target.rglob('*')):
            raise ValueError('Links inside job directory')
        shutil.rmtree(target)
