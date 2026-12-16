"""Numeric punctuation must survive comparison, but not change alignment."""
from unittest.mock import patch

import pytest

from audiobook.pipeline.text import classify_difference, normalize_text, similarity
from audiobook.providers.asr import MockASRProvider
from audiobook.providers.llm import OpenAICompatibleLLM
from audiobook.workflow import run_review

LOST_MARKS = [
    ("压力是1.5兆帕。", "压力是15兆帕。"),
    ("温度为-12度。", "温度为12度。"),
    ("利率是3%。", "利率是3。"),
]


@pytest.mark.parametrize(
    "reference,recognized",
    LOST_MARKS
    + [
        ("增长+3。", "增长3。"),
        ("温度为−12度。", "温度为12度。"),
        ("流量约.5升。", "流量约5升。"),
        ("百分比是3 %。", "百分比是3。"),
        ("读数1,500。", "读数1500。"),
        ("读数1, 500。", "读数1500。"),
        ("读数1,5。", "读数15。"),
        ("读数1,5。", "读数1.5。"),
    ],
)
def test_important_numeric_spellings_are_not_treated_as_equal(reference, recognized):
    kind, _confidence, _suggestion = classify_difference(reference, recognized)
    assert kind in {"omission", "replacement"}


@pytest.mark.parametrize(
    "reference,recognized",
    [
        ("你好，世界！", "你好世界"),
        ("Hello, world!", "hello world"),
        ("Wait...5 minutes.", "Wait, 5 minutes!"),
        ("Please check No.5.", "Please check No 5!"),
        ("有三章——然后继续。", "有三章，然后继续"),
        ("保持 3。温度结束。", "保持3：温度结束"),
        ("保持 -12度。", "保持−12度"),
        ("读数＋１．５％。", "读数+1.5%"),
        ("读数１，５００。", "读数1,500"),
    ],
)
def test_ordinary_punctuation_and_glyph_styles_are_still_tolerated(reference, recognized):
    assert classify_difference(reference, recognized) == (None, 1.0, "")


def test_alignment_still_uses_its_original_normalizer():
    for reference, recognized in LOST_MARKS:
        assert normalize_text(reference) == normalize_text(recognized)
        assert similarity(reference, recognized) == 1.0


@pytest.mark.parametrize("mode", ["short", "long"])
@pytest.mark.parametrize("reference,recognized", LOST_MARKS)
def test_mock_asr_review_flags_numbers_without_moving_alignment(mode, reference, recognized):
    clip = "fixture_001.wav"
    asr = MockASRProvider({clip: {"segments": [{"start": 0.2, "end": 0.7, "text": recognized}]}})
    local = OpenAICompatibleLLM("https://example.invalid", "", "disabled")
    with patch("audiobook.workflow.quality_events_for_files", return_value=[]), patch(
        "audiobook.pipeline.alignment.probe_duration", return_value=1.0
    ), patch("audiobook.providers.llm.urllib.request.urlopen") as wire:
        out = run_review(reference, [clip], mode=mode, chapter_id="fixture", llm=local, asr=asr)
    wire.assert_not_called()
    link, = out["alignments"]
    assert link.status == "matched" and link.confidence == (1.0 if mode == "long" else 0.99)
    issue, = out["issues"]
    assert (issue.issue_type, issue.expected_text, issue.heard_text) == ("omission", reference, recognized)
    assert issue.audio_file == clip and issue.needs_human_relisten
    assert (issue.audio_start, issue.audio_end) == ((0.2, 0.7) if mode == "long" else (0.0, 1.0))
