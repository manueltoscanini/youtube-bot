import hashlib
import io
from pathlib import Path
import tarfile
import tempfile
import unittest
import runpy

unpack_archive = runpy.run_path(str(Path(__file__).parent / 'azure' / 'bootstrap.py'))['unpack_archive']


class BootstrapTests(unittest.TestCase):
    def archive(self, name='autopilot_daily.py'):
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode='w:gz') as archive:
            item = tarfile.TarInfo(name)
            item.size = 5
            archive.addfile(item, io.BytesIO(b'pilot'))
        return stream.getvalue()

    def test_verified_archive_extracts_entry_point(self):
        data = self.archive()
        with tempfile.TemporaryDirectory() as root:
            unpack_archive(data, hashlib.sha256(data).hexdigest(), Path(root))
            self.assertEqual((Path(root) / 'autopilot_daily.py').read_bytes(), b'pilot')

    def test_wrong_checksum_writes_nothing(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(ValueError):
                unpack_archive(self.archive(), '0' * 64, Path(root))
            self.assertEqual(list(Path(root).iterdir()), [])

    def test_archive_cannot_escape_destination(self):
        data = self.archive('../outside.py')
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(ValueError):
                unpack_archive(data, hashlib.sha256(data).hexdigest(), Path(root))
            self.assertEqual(list(Path(root).iterdir()), [])


if __name__ == '__main__':
    unittest.main()
