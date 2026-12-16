"""Regression checks for one-file-per-segment input, no model or real audio."""

from pathlib import Path
import unittest
from unittest.mock import patch

from audiobook.domain.models import ScriptSegment, Transcript, TranscriptSegment
from audiobook.pipeline.alignment import align_short_files
from audiobook.pipeline.review import build_review_issues


def script(*ids):
    return [ScriptSegment(key, "narration", "旁白", f"{key} 的原文") for key in ids]


class ShortAlignmentTests(unittest.TestCase):
    @patch("audiobook.pipeline.alignment.probe_duration", return_value=3.0)
    def test_reserve_named_file_before_order_fallback(self, probe):
        result = align_short_files(script("s1", "s2"), ["s2.mp3", "unnamed.wav"])
        self.assertEqual([("unnamed.wav", "review_required"), ("s2.mp3", "matched")],
                         [(r.audio_file, r.status) for r in result])
        self.assertEqual(["unnamed.wav", "s2.mp3"], [str(c.args[0]) for c in probe.call_args_list])

    @patch("audiobook.pipeline.alignment.probe_duration", return_value=3.0)
    def test_ambiguous_names_are_withheld_not_given_to_other_segments(self, probe):
        result = align_short_files(script("s1", "s2"), ["s2.mp3", "s2.wav", "other.mp3"])
        self.assertEqual(["other.mp3", None], [r.audio_file for r in result])
        self.assertEqual(["review_required", "review_required"], [r.status for r in result])
        self.assertIn("多个音频文件", result[1].notes)
        probe.assert_called_once_with(Path("other.mp3"))

    @patch("audiobook.pipeline.alignment.probe_duration", return_value=3.0)
    def test_same_upload_path_is_not_reused(self, probe):
        result = align_short_files(script("s1", "s2"), ["clip.wav", "clip.wav"])
        self.assertEqual(["clip.wav", None], [r.audio_file for r in result])
        self.assertEqual("missing", result[1].status)
        probe.assert_called_once()

    @patch("audiobook.pipeline.alignment.probe_duration", return_value=3.0)
    def test_duplicate_script_ids_are_withheld(self, probe):
        result = align_short_files(script("s1", "s1"), ["s1.wav"])
        self.assertEqual([(None, "review_required")] * 2, [(r.audio_file, r.status) for r in result])
        probe.assert_not_called()

    @patch("audiobook.pipeline.alignment.probe_duration")
    def test_invalid_duration_is_not_a_timecode(self, probe):
        for invalid in (None, -1, 0, float("nan"), float("inf")):
            with self.subTest(invalid=invalid):
                probe.return_value = invalid
                item, = align_short_files(script("s1"), ["s1.wav"])
                self.assertEqual(("review_required", None, None), (item.status, item.start, item.end))

    @patch("audiobook.pipeline.alignment.probe_duration", return_value=3.0)
    def test_unconfirmed_candidates_do_not_become_false_omissions(self, probe):
        segments = script("s1", "s2")
        aligned = align_short_files(segments, ["s2.mp3", "unnamed.wav"])
        t = Transcript("multiple", "zh", None, [
            TranscriptSegment(0, 2, "显然不匹配 s1", audio_file="unnamed.wav"),
            TranscriptSegment(0, 2, "s2 的原文", audio_file="s2.mp3"),
        ])
        self.assertEqual([("s1", "segmentation")],
                         [(i.segment_id, i.issue_type) for i in build_review_issues(segments, t, aligned)])

    @patch("audiobook.pipeline.alignment.probe_duration", return_value=3.0)
    def test_missing_audio_is_not_reported_as_narration_omission(self, probe):
        segments = script("s1")
        aligned = align_short_files(segments, [])
        items = build_review_issues(segments, Transcript("multiple", "zh", None, []), aligned)
        self.assertEqual(["segmentation"], [i.issue_type for i in items])
        self.assertIsNone(items[0].audio_start)

    @patch("audiobook.pipeline.alignment.probe_duration", return_value=3.0)
    def test_single_named_alignment_only_compares_its_own_audio(self, probe):
        segments = script("s1")
        aligned = align_short_files(segments, ["extra.mp3", "s1.mp3"])
        t = Transcript("multiple", "zh", None, [
            TranscriptSegment(0, 2, "extra audio", audio_file="extra.mp3"),
            TranscriptSegment(0, 2, "s1 的原文", audio_file="s1.mp3"),
        ])
        self.assertEqual([], build_review_issues(segments, t, aligned))
