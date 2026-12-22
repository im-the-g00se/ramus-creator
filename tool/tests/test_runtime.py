from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from ramus_idef0 import runtime


class ReleaseCache(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name) / 'user cache'
        self.release = Path(tmp.name) / 'release.zip'
        with ZipFile(self.release, 'w') as archive:
            archive.writestr('ramus-2.0/lib/ramus/core.jar', b'core')
            archive.writestr('ramus-2.0/lib/thirdparty/core.jar', b'core')
            archive.writestr('ramus-2.0/bin/launcher.jar', b'launcher')
        pins = patch.multiple(runtime, _URL=self.release.as_uri(),
                              _ZIP_SHA256=sha256(self.release.read_bytes()).hexdigest(),
                              _JARS_SHA256=sha256(b'core.jar\0' + sha256(b'core').digest()).hexdigest())
        pins.start()
        self.addCleanup(pins.stop)

    def test_second_run_works_without_release(self):
        runtime._cached_release(self.cache)
        self.release.unlink()

        jars = runtime._cached_release(self.cache)

        self.assertEqual([jar.read_bytes() for jar in jars], [b'core'])

    def test_truncated_download_does_not_poison_cache(self):
        original = self.release.read_bytes()
        self.release.write_bytes(original[:10])

        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            runtime._cached_release(self.cache)

        self.release.write_bytes(original)
        self.assertEqual([jar.read_bytes() for jar in runtime._cached_release(self.cache)], [b'core'])

    def test_modified_cache_is_rejected_before_launch(self):
        jar, = runtime._cached_release(self.cache)
        jar.write_bytes(b'changed')

        with self.assertRaisesRegex(ValueError, 'целостность'):
            runtime._cached_release(self.cache)
