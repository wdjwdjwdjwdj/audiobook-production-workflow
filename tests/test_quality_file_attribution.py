"""Prove audio-quality issue file identity through review and export, offline."""
from __future__ import annotations

from array import array
from io import BytesIO
import json
import math
from pathlib import Path
import shutil
import sys
import unittest
import wave
from zipfile import ZipFile

from audiobook.domain.models import ScriptSegment, Transcript, TranscriptSegment
from audiobook.pipeline.alignment import align_short_files
from audiobook.pipeline.review import build_review_issues, quality_events_for_files
from audiobook.report import project_zip
from audiobook.storage.session import JobStorage


def pcm_wav(silence: bool) -> bytes:
    rate = 16_000
    # One second tone either side of four seconds of silence.
    samples = array("h", (round(8000 * math.sin(2 * math.pi * 440 * i / rate)) for i in range(rate)))
    if sys.byteorder != "little":
        samples.byteswap()
    tone = samples.tobytes()
    with BytesIO() as output:
        with wave.open(output, "wb") as stream:
            stream.setparams((1, 2, rate, 0, "NONE", "not compressed"))
            stream.writeframes(tone + (bytes(2 * rate * 4) if silence else tone * 4) + tone)
        return output.getvalue()


class QualityFileAttributionTests(unittest.TestCase):
    def test_quality_event_keeps_file_and_does_not_invent_missing_file(self):
        path = "/fixture/中文音频.WAV"
        events = [
            {"audio_file": path, "issue_type": "silence", "audio_start": 1.0, "audio_end": 5.0},
            {"issue_type": "tooling", "message": "no path supplied"},
        ]
        silence, tooling = build_review_issues([], Transcript("multiple", "zh", None, []), [], events)
        self.assertEqual((path, 1.0, 5.0, "available"), (silence.audio_file, silence.audio_start,
                                                        silence.audio_end, silence.timecode_status))
        self.assertIsNone(tooling.audio_file)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "real FFmpeg unavailable")
    def test_unicode_uppercase_wave_identity_in_export(self):
        store = JobStorage()
        self.addCleanup(store.clear)
        quiet_id, clean_id = "章节A_001", "章节a_002"
        quiet, clean = (store.save_bytes(quiet_id + ".WAV", pcm_wav(True)),
                        store.save_bytes(clean_id + ".WAV", pcm_wav(False)))
        script = [ScriptSegment(quiet_id, "narration", "旁白", "测试文本一。"),
                  ScriptSegment(clean_id, "narration", "旁白", "测试文本二。")]
        # Upload order is reversed. Exact stems, not extension case or position, determine alignment.
        alignments = align_short_files(script, [clean, quiet])
        self.assertEqual([("matched", str(quiet), 6.0), ("matched", str(clean), 6.0)],
                         [(a.status, a.audio_file, a.end) for a in alignments])
        mismatch, = align_short_files(
            [ScriptSegment("章节a_001", "narration", "旁白", "仅大小写不同。")], [quiet])
        self.assertEqual(("review_required", "manual"), (mismatch.status, mismatch.match_type))
        events = quality_events_for_files([str(clean), str(quiet)])
        silence = [e for e in events if e["issue_type"] == "silence"]
        self.assertEqual(1, len(silence), events)
        self.assertEqual(str(quiet), silence[0]["audio_file"])
        self.assertAlmostEqual(1.0, silence[0]["audio_start"], places=2)
        self.assertAlmostEqual(5.0, silence[0]["audio_end"], places=2)
        # Handwritten test transcript isolates the media/QA path; no ASR inference.
        transcript = Transcript("multiple", "zh", None, [
            TranscriptSegment(0.0, 6.0, script[0].text, audio_file=str(quiet)),
            TranscriptSegment(0.0, 6.0, script[1].text, audio_file=str(clean)),
        ])
        issues = build_review_issues(script, transcript, alignments, events)
        with ZipFile(BytesIO(project_zip(script, transcript, alignments, issues))) as z:
            self.assertIsNone(z.testzip())
            reviews = json.loads(z.read("review.json"))["issues"]
        detected, = reviews
        self.assertEqual("silence", detected["issue_type"])
        self.assertEqual(str(quiet), detected["audio_file"])
        self.assertEqual(quiet.name, Path(detected["audio_file"]).name)
        self.assertEqual("available", detected["timecode_status"])
