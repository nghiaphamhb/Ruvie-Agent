"""Local blob store removes folders that deleted blobs leave empty."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ruvie.adapters.blob_storage import LocalBlobStore


class LocalBlobStoreDeleteTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.blobs = LocalBlobStore(self.root)

    def tearDown(self):
        self.directory.cleanup()

    def test_delete_prunes_empty_folders_but_keeps_root(self):
        uri = self.blobs.put(key="projects/p1/documents/d1.txt", content=b"a", mime_type="text/plain")
        self.blobs.delete(uri)
        self.assertTrue(self.root.is_dir())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_delete_keeps_folders_that_still_hold_other_blobs(self):
        first = self.blobs.put(key="company/documents/d1.txt", content=b"a", mime_type="text/plain")
        second = self.blobs.put(key="company/documents/d2.txt", content=b"b", mime_type="text/plain")
        self.blobs.delete(first)
        self.assertEqual(self.blobs.get(second), b"b")
        self.blobs.delete(second)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_delete_outside_root_or_of_root_changes_nothing(self):
        outside = self.root.parent / f"{self.root.name}-outside.txt"
        outside.write_bytes(b"keep")
        try:
            self.blobs.delete(outside.as_uri())
            self.blobs.delete(self.root.as_uri())
            self.assertTrue(outside.exists())
            self.assertTrue(self.root.is_dir())
        finally:
            outside.unlink(missing_ok=True)

    def test_put_recreates_a_folder_pruned_between_mkdir_and_write(self):
        original = Path.write_bytes
        calls = []

        def pruned_once(path, data):
            calls.append(path)
            if len(calls) == 1:
                path.parent.rmdir()
            return original(path, data)

        with mock.patch.object(Path, "write_bytes", pruned_once):
            uri = self.blobs.put(key="company/documents/d1.txt", content=b"a", mime_type="text/plain")
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.blobs.get(uri), b"a")


if __name__ == "__main__":
    unittest.main()
