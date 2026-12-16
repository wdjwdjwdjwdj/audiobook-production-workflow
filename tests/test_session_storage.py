"""Offline upload integrity regressions using only synthetic byte strings."""

from pathlib import Path
import unittest
from unittest.mock import patch

from audiobook.domain.models import ScriptSegment
from audiobook.pipeline.alignment import align_short_files
from audiobook.storage.session import JobStorage


class SessionStorageTests(unittest.TestCase):
    def setUp(self):
        self.storage = JobStorage()
        self.addCleanup(self.storage.clear)

    def test_same_name_uploads_keep_both_payloads_and_the_original_stem(self):
        first = self.storage.save_bytes("segment_A.wav", b"synthetic one")
        second = self.storage.save_bytes("segment_A.wav", b"synthetic two")
        self.assertNotEqual(first, second)
        self.assertEqual(first.name, second.name)
        self.assertEqual("segment_A", first.stem)
        self.assertEqual(b"synthetic one", first.read_bytes())
        self.assertEqual(b"synthetic two", second.read_bytes())
        self.assertEqual(self.storage.root, first.parent.parent)
        self.assertEqual(self.storage.root, second.parent.parent)

    def test_nested_label_is_reduced_to_basename_and_normal_id_still_matches(self):
        upload = self.storage.save_bytes("fictional\\chapter\\s1.wav", b"test fixture")
        other = self.storage.save_bytes("fictional/chapter/s2.wav", b"test fixture")
        self.assertEqual(("s1.wav", "s2.wav"), (upload.name, other.name))
        with patch("audiobook.pipeline.alignment.probe_duration", return_value=1.0):
            item, = align_short_files([ScriptSegment("s1", "narration", "旁白", "test")], [other, upload])
        self.assertEqual(("matched", str(upload)), (item.status, item.audio_file))

    def test_same_id_uploads_arrive_as_distinct_candidates(self):
        paths = [self.storage.save_bytes("s1.wav", data) for data in (b"synthetic first", b"synthetic second")]
        with patch("audiobook.pipeline.alignment.probe_duration") as probe:
            item, = align_short_files([ScriptSegment("s1", "narration", "旁白", "test")], paths)
        probe.assert_not_called()
        self.assertEqual(("review_required", None), (item.status, item.audio_file))
        self.assertIn("多个音频文件", item.notes)

    def test_clear_removes_both_upload_subdirectories(self):
        first, second = [self.storage.save_bytes("same.wav", data) for data in (b"x", b"y")]
        self.storage.clear()
        self.assertFalse(first.exists() or second.exists() or self.storage.root.exists())


if __name__ == "__main__":
    unittest.main()
