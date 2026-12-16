"""Offline proofs that review cannot substitute annotated wording for source."""
from contextlib import nullcontext
from io import BytesIO
import json
import sys
from unittest.mock import Mock, patch

import pytest

from audiobook.domain.models import ReviewIssue, ScriptSegment, Transcript
from audiobook.pipeline.script import fallback_annotate
from audiobook.providers.asr import MockASRProvider
from audiobook.providers.llm import OpenAICompatibleLLM
from audiobook.report import markdown_report, project_zip
from audiobook.workflow import run_review
from zipfile import ZipFile


def local_adapter(rows):
    """Return the actual adapter and its synthetic HTTP response body."""
    provider = OpenAICompatibleLLM("https://example.invalid", "fixture", "fixture")
    content = json.dumps({"segments": rows}, ensure_ascii=False)
    return provider, BytesIO(json.dumps({"choices": [{"message": {"content": content}}]},
                                       ensure_ascii=False).encode("utf-8"))


def test_changed_remote_annotation_stops_before_audio_processing():
    provider, response = local_adapter([{"segment_id": "s1", "text": "系统完全停滞。"}])
    asr = Mock()
    with patch("audiobook.providers.llm.urllib.request.urlopen", return_value=response) as vendor, patch(
        "audiobook.workflow.quality_events_for_files"
    ) as quality:
        with pytest.raises(ValueError, match="第 1 段与原文不一致") as info:
            run_review("系统几乎停滞。", ["offline.wav"], mode="long", llm=provider, asr=asr)
    assert "几乎" not in str(info.value) and "完全" not in str(info.value)
    vendor.assert_called_once()
    asr.transcribe.assert_not_called()
    quality.assert_not_called()


def test_exact_annotations_keep_metadata_and_review_still_compares_original_words():
    source = "系统几乎停滞。"
    provider, response = local_adapter([
        {"segment_id": "s1", "text": source, "speaker": "晓雨", "emotion": "calm", "pause_after_ms": 180}
    ])
    asr = MockASRProvider({"offline.wav": {"segments": [
        {"start": 0.0, "end": 1.0, "text": "系统完全停滞。"}
    ]}})
    with patch("audiobook.providers.llm.urllib.request.urlopen", return_value=response), patch(
        "audiobook.workflow.quality_events_for_files", return_value=[]
    ):
        out = run_review(source, ["offline.wav"], mode="long", llm=provider, asr=asr)
    kept, = out["script"]
    assert (kept.text, kept.speaker, kept.emotion, kept.pause_after_ms) == (source, "晓雨", "calm", 180)
    text_issue, = [issue for issue in out["issues"] if issue.issue_type == "replacement"]
    assert (text_issue.expected_text, text_issue.heard_text) == (source, "系统完全停滞。")


@pytest.mark.parametrize("original,pieces,diagnostic", [
    ("第一句。第二句。", ["第一句。"], "未覆盖全部原文"),
    ("第一句。第二句。", ["第二句。", "第一句。"], "与原文不一致"),
    ("第一句。第二句。", ["第一句。", "第一句。"], "与原文不一致"),
    ("第一句。", ["第一句。", "附加句。"], "与原文不一致"),
    ("设备 US 12。", ["设备 US12。"], "与原文不一致"),
    ("设备 US12。", ["设备 us12。"], "与原文不一致"),
    ("选项：Ａ。", ["选项:A."], "与原文不一致"),
    ("系统几乎停滞。", ["系统几乎停滞"], "未覆盖全部原文"),
])
def test_custom_annotation_also_has_no_permission_to_edit(original, pieces, diagnostic):
    provider = Mock()
    provider.annotate_script.return_value = [ScriptSegment(f"s{i}", "narration", "旁白", text)
                                             for i, text in enumerate(pieces)]
    asr = Mock()
    with pytest.raises(ValueError, match=diagnostic):
        run_review(original, ["offline.wav"], mode="long", llm=provider, asr=asr)
    asr.transcribe.assert_not_called()


def test_deterministic_fallback_preserves_interior_quote_spacing_and_boundaries():
    source = "  “系统几乎停滞。  ”\n\n  下一句。\t\n"
    expected = ["“系统几乎停滞。  ”", "下一句。"]
    provider = OpenAICompatibleLLM("https://example.invalid", "", "fixture")  # disabled
    asr = MockASRProvider({"offline.wav": {"segments": [
        {"start": i, "end": i+1, "text": text} for i, text in enumerate(expected)
    ]}})
    with patch("audiobook.providers.llm.urllib.request.urlopen") as vendor, patch(
        "audiobook.workflow.quality_events_for_files", return_value=[]
    ):
        out = run_review(source, ["offline.wav"], mode="long", llm=provider, asr=asr)
    vendor.assert_not_called()
    assert [piece.text for piece in fallback_annotate(source)] == expected
    assert [piece.text.strip() for piece in out["script"]] == expected
    assert "".join(piece.text for piece in out["script"]) == source


def test_script_zip_reconstructs_exact_decoded_original_with_real_boundaries():
    source = " \tUS 12。\r\n\u3000下一句。\t"
    rows = [
        {"segment_id": "s1", "text": "US", "speaker": "甲"},
        {"segment_id": "s2", "text": "12。", "speaker": "乙"},
        {"segment_id": "s3", "text": "下一句。", "speaker": "丙"},
    ]
    provider, response = local_adapter(rows)
    asr = MockASRProvider({"offline.wav": {"segments": [
        {"start": i, "end": i+1, "text": row["text"]} for i, row in enumerate(rows)
    ]}})
    with patch("audiobook.providers.llm.urllib.request.urlopen", return_value=response), patch(
        "audiobook.workflow.quality_events_for_files", return_value=[]
    ):
        out = run_review(source, ["offline.wav"], mode="long", llm=provider, asr=asr)
    assert not out["issues"]
    with ZipFile(BytesIO(project_zip(out["script"], out["transcript"], out["alignments"], out["issues"]))) as archive:
        result = json.loads(archive.read("script.json"))["segments"]
    assert "".join(segment["text"] for segment in result) == source
    assert [(s["segment_id"], s["speaker"]) for s in result] == [("s1", "甲"), ("s2", "乙"), ("s3", "丙")]


def test_markdown_issues_keep_all_cells_in_one_line():
    issue = ReviewIssue("i1", "s1", "replacement", "medium", 0.1, "\r\n甲|乙\n第三行",
                        "新词\n分行", "多行\n建议")
    report = markdown_report([issue])
    rows = [row for row in report.splitlines() if row.startswith("| i1")]
    assert len(rows) == 1
    assert "甲\\|乙 第三行 | 新词 分行 | 多行 建议 |" in rows[0]


def test_new_failed_run_cannot_show_old_streamlit_result():
    import app

    class Session(dict):
        __getattr__ = dict.__getitem__
    st = Mock()
    st.session_state = Session(job_storage=Mock(), result={
        "mode": "long", "script": [], "transcript": Transcript("old.wav", "zh", None, []),
        "alignments": [], "issues": [],
    })
    st.sidebar = nullcontext()
    st.status.return_value = nullcontext()
    st.tabs.return_value = [nullcontext() for _ in range(4)]
    st.button.side_effect = [False, True]
    st.selectbox.return_value = "一章长音频"
    upload = Mock()
    upload.getvalue.return_value = "测试文字。".encode("utf-8")
    st.file_uploader.side_effect = [upload, [upload]]
    with patch.dict(sys.modules, {"streamlit": st}), patch(
        "audiobook.workflow.run_review", side_effect=ValueError("已停止审听")
    ):
        app.main()
    assert "result" not in st.session_state
    st.error.assert_called_once_with("已停止审听")
    st.download_button.assert_not_called()
