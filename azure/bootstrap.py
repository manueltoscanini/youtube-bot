"""Start the pinned private deployment on a stock Linux Python image."""
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tarfile
import urllib.parse
import urllib.request


def unpack_archive(data, checksum, destination):
    if hashlib.sha256(data).hexdigest() != checksum:
        raise ValueError('Deployment checksum mismatch')
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
        for member in archive.getmembers():
            path = PurePosixPath(member.name)
            if path.is_absolute() or '..' in path.parts or '\\' in member.name or ':' in member.name or not (member.isfile() or member.isdir()):
                raise ValueError('Unsafe deployment archive member')
        archive.extractall(destination, filter='data')


def main():
    query = urllib.parse.urlencode({'resource': 'https://storage.azure.com/',
        'api-version': '2019-08-01', 'client_id': os.environ['AZURE_CLIENT_ID']})
    request = urllib.request.Request(os.environ['IDENTITY_ENDPOINT'] + '?' + query,
        headers={'X-IDENTITY-HEADER': os.environ['IDENTITY_HEADER']})
    with urllib.request.urlopen(request, timeout=30) as response:
        token = json.load(response)['access_token']
    request = urllib.request.Request(os.environ['AUTOPILOT_CODE_URL'],
        headers={'Authorization': 'Bearer ' + token, 'x-ms-version': '2023-11-03'})
    with urllib.request.urlopen(request, timeout=60) as response:
        data = response.read()
    root = Path('/app')
    root.mkdir(exist_ok=True)
    unpack_archive(data, os.environ['AUTOPILOT_CODE_SHA256'], root)
    os.chdir(root)
    print('Verified private deployment; preparing Linux runtime.', flush=True)
    os.environ['DEBIAN_FRONTEND'] = 'noninteractive'
    subprocess.run(['apt-get', 'update', '-qq'], check=True, timeout=180)
    subprocess.run(['apt-get', 'install', '-y', '-qq', '--no-install-recommends',
        'ffmpeg', 'fontconfig', 'fonts-liberation2', 'fonts-dejavu-core', 'libatomic1'], check=True, timeout=240)
    subprocess.run([sys.executable, '-m', 'pip', 'install', '--quiet', '--no-cache-dir',
        '-r', 'requirements.txt'], check=True, timeout=300)
    subprocess.run([sys.executable, '-m', 'playwright', 'install', '--with-deps', 'chromium'],
        check=True, timeout=300)
    Path(os.environ.get('AUTOPILOT_WORK_DIR', '/work')).mkdir(parents=True, exist_ok=True)
    os.replace(root / 'autopilot_renderer.py', root / 'auto_director_pro.py')
    command = os.environ.get('AUTOPILOT_COMMAND', 'check')
    if command not in ('check', 'reconcile', 'run'):
        raise ValueError('Invalid autopilot command')
    os.execv(sys.executable, [sys.executable, '-u', 'autopilot_daily.py', command])


if __name__ == '__main__':
    main()
