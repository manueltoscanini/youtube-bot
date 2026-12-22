import json
import os
import threading
from pathlib import Path, PurePosixPath


def checked_key(key):
    p = PurePosixPath(key)
    if p.is_absolute() or '..' in p.parts or '\\' in key or ':' in key or not p.parts:
        raise ValueError('Unsafe storage key')
    return key


def initial_state():
    return {'version': 1, 'jobs': {}, 'requests': {}, 'reports': {}, 'channel_ids': {}}


class LocalStore:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.lock = None

    def _path(self, key):
        p = self.root / checked_key(key)
        if not p.resolve().is_relative_to(self.root):
            raise ValueError('Storage path escapes root')
        return p

    def __enter__(self):
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = open(self.root / '.lock', 'a+b')
        self.lock.seek(0)
        self.lock.write(b'0')
        self.lock.flush()
        self.lock.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(self.lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            self.lock.close()
            self.lock = None
            raise RuntimeError('Another autopilot is running') from error
        try:
            self.state = self.get_json('state.json', initial_state())
            if self.state.get('version') != 1:
                raise RuntimeError('Unsupported state version')
        except Exception:
            self.__exit__(None, None, None)
            raise
        return self

    def assert_owned(self):
        if self.lock is None:
            raise RuntimeError('State lock is not held')

    def save(self):
        self.assert_owned()
        self.put_json('state.json', self.state)

    def put_json(self, key, data):
        self.assert_owned()
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + '.tmp')
        with open(temporary, 'w', encoding='utf-8') as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)

    def get_json(self, key, default=None):
        path = self._path(key)
        return json.loads(path.read_text(encoding='utf-8')) if path.exists() else default

    def put_file(self, key, path):
        import shutil
        self.assert_owned()
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + '.tmp')
        shutil.copyfile(path, temporary)
        os.replace(temporary, target)

    def get_file(self, key, path):
        import shutil
        shutil.copyfile(self._path(key), path)

    def exists(self, key):
        return self._path(key).is_file()

    def delete(self, key):
        self.assert_owned()
        self._path(key).unlink(missing_ok=True)

    def __exit__(self, *args):
        if self.lock is not None:
            self.lock.close()
            self.lock = None


class BlobStore:
    """The entire run owns a renewable lease; ambiguous ownership stops mutations."""
    def __init__(self, account_url, container='autopilot', client=None):
        if client is None:
            from azure.identity import DefaultAzureCredential
            from azure.storage.blob import BlobServiceClient
            client = BlobServiceClient(account_url, credential=DefaultAzureCredential())
        self.container = client.get_container_client(container)
        self.lease = None
        self.lost = threading.Event()
        self.stop = threading.Event()

    def __enter__(self):
        from azure.core.exceptions import ResourceExistsError
        blob = self.container.get_blob_client('state.json')
        try:
            blob.upload_blob(json.dumps(initial_state()), overwrite=False)
        except ResourceExistsError:
            pass
        self.lease = blob.acquire_lease(lease_duration=60)
        self.worker = threading.Thread(target=self._renew, daemon=True)
        self.worker.start()
        try:
            self.state = json.loads(blob.download_blob(lease=self.lease).readall())
            if self.state.get('version') != 1:
                raise RuntimeError('Unsupported state version')
            return self
        except Exception:
            self.__exit__(None, None, None)
            raise

    def _renew(self):
        while not self.stop.wait(20):
            try:
                self.lease.renew(timeout=10)
            except Exception:
                self.lost.set()
                return

    def assert_owned(self):
        if not self.lease or self.lost.is_set():
            raise RuntimeError('Blob lease lost; stopping autopilot')
        # Verify on the server before each upload intent or state transition.
        self.lease.renew(timeout=10)

    def save(self):
        self.assert_owned()
        self.container.get_blob_client('state.json').upload_blob(
            json.dumps(self.state, ensure_ascii=False), overwrite=True, lease=self.lease)

    def put_json(self, key, data):
        self.assert_owned()
        self.container.get_blob_client(checked_key(key)).upload_blob(json.dumps(data), overwrite=True)

    def get_json(self, key, default=None):
        from azure.core.exceptions import ResourceNotFoundError
        try:
            return json.loads(self.container.get_blob_client(checked_key(key)).download_blob().readall())
        except ResourceNotFoundError:
            return default

    def put_file(self, key, path):
        self.assert_owned()
        with open(path, 'rb') as stream:
            self.container.get_blob_client(checked_key(key)).upload_blob(stream, overwrite=True)

    def get_file(self, key, path):
        with open(path, 'wb') as stream:
            self.container.get_blob_client(checked_key(key)).download_blob().readinto(stream)

    def exists(self, key):
        return bool(self.container.get_blob_client(checked_key(key)).exists())

    def delete(self, key):
        from azure.core.exceptions import ResourceNotFoundError
        self.assert_owned()
        try:
            self.container.get_blob_client(checked_key(key)).delete_blob()
        except ResourceNotFoundError:
            pass

    def __exit__(self, *args):
        self.stop.set()
        if hasattr(self, 'worker'):
            self.worker.join(timeout=15)
        if self.lease:
            try:
                self.lease.release(timeout=10)
            finally:
                self.lease = None
