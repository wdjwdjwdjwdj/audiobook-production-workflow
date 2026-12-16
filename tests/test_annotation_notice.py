"""Headless UI and annotation request tests. Never contacts a real service."""
from contextlib import nullcontext
from io import BytesIO
import json
import os
import sys
from unittest.mock import Mock, patch
from urllib.error import URLError

import pytest

import app
from audiobook.providers.asr import MockASRProvider
from audiobook.providers.llm import OpenAICompatibleLLM


class Session(dict):
    __getattr__ = dict.__getitem__
    __setattr__ = dict.__setitem__


SOURCE = "这是一句离线合成原文。"
AUDIO = "private-synthetic-audio.wav"
ROLE = "合成角色甲"
SCENE = "测试场景"
CHAPTER = "synthetic-chapter"
API_KEY = "synth-key-should-not-be-displayed"


def headless_run(*, key, click, provider_result):
    events = []
    st = Mock()
    st.session_state = Session(job_storage=Mock())
    st.session_state.job_storage.save_bytes.return_value = AUDIO
    st.sidebar = nullcontext()
    st.status.return_value = nullcontext(Mock())
    st.tabs.return_value = [nullcontext() for _ in range(4)]
    st.text_input.return_value = CHAPTER
    st.text_area.side_effect = [ROLE, SCENE]
    st.selectbox.return_value = "一章长音频"
    st.file_uploader.side_effect = [
        Mock(getvalue=Mock(return_value=SOURCE.encode())),
        [Mock(getvalue=Mock(return_value=b"not a real audio upload"))],
    ]

    def button(label, *args, **kwargs):
        if label == "运行画本与审听":
            events.append("run_option")
            return click
        return False

    def network(request, **kwargs):
        events.append("transport")
        if isinstance(provider_result, Exception):
            raise provider_result
        return BytesIO(json.dumps(provider_result, ensure_ascii=False).encode())

    asr = MockASRProvider({AUDIO: {"segments": [{"text": SOURCE, "start": 0.0, "end": 0.9}]}})
    st.button.side_effect = button
    st.warning.side_effect = lambda *args: events.append("scope_notice")
    config = {"LLM_BASE_URL": "https://example.invalid/synthetic-path", "LLM_API_KEY": key,
              "LLM_MODEL": "synthetic"}
    with patch.dict(os.environ, config), patch.dict(sys.modules, {"streamlit": st}), patch(
        "audiobook.providers.llm.urllib.request.urlopen", side_effect=network
    ) as transport, patch("audiobook.providers.asr.FasterWhisperProvider", return_value=asr), patch(
        "audiobook.workflow.quality_events_for_files", return_value=[]
    ):
        app.main()
    return st, events, transport


def body(text=SOURCE):
    return {"choices": [{"message": {"content": json.dumps({"segments": [
        {"segment_id": "s1", "text": text, "speaker": "旁白"}
    ]}, ensure_ascii=False)}}]}


def test_configured_warning_is_visible_before_run_and_covers_actual_request_scope():
    st, events, wire = headless_run(key=API_KEY, click=True, provider_result=body())
    assert events == ["scope_notice", "run_option", "transport"]
    warning = st.warning.call_args.args[0]
    for item in ("example.invalid", "完整原文", "章节 ID", "已知角色", "场景说明", "不会在这次请求中发送录音"):
        assert item in warning
    assert not any(item in warning for item in ("synthetic-path", API_KEY, SOURCE))
    payload = json.loads(wire.call_args.args[0].data)
    source_prompt = payload["messages"][1]["content"]
    assert all(text in source_prompt for text in (SOURCE, ROLE, SCENE, CHAPTER))
    assert AUDIO not in json.dumps(payload, ensure_ascii=False)
    st.error.assert_not_called()
    assert st.session_state["result"]["script"][0].text == SOURCE


def test_warning_render_does_not_trigger_a_request():
    st, events, wire = headless_run(key=API_KEY, click=False, provider_result=body())
    assert events == ["scope_notice", "run_option"]
    wire.assert_not_called()
    assert "result" not in st.session_state


def test_empty_key_still_uses_local_default_even_after_run():
    st, events, wire = headless_run(key="", click=True, provider_result=body())
    assert events == ["run_option"]
    wire.assert_not_called()
    st.warning.assert_not_called()
    st.error.assert_not_called()
    assert st.session_state["result"]["script"][0].text == SOURCE


def test_provider_diagnostic_is_not_copied_to_ui():
    error = URLError(f"synthetic error with markers {SOURCE} {API_KEY}")
    st, events, wire = headless_run(key=API_KEY, click=True, provider_result=error)
    assert events == ["scope_notice", "run_option", "transport"]
    wire.assert_called_once()
    shown = st.error.call_args.args[0]
    assert "API 画本失败" in shown
    assert all(item not in shown for item in (SOURCE, API_KEY, "synthetic error"))
    assert "result" not in st.session_state


def test_displayed_host_never_includes_url_extras_and_malformed_url_is_safe():
    endpoint = "https://synthetic-user:synthetic-password@example.invalid/private?token=synthetic#fragment"
    assert app._annotation_service_label(endpoint) == "example.invalid"
    assert app._annotation_service_label("https://[malformed") == "配置的服务"
    provider = OpenAICompatibleLLM("private-fixture-with-no-scheme", API_KEY, "fixture")
    with patch("audiobook.providers.llm.urllib.request.urlopen") as wire:
        with pytest.raises(RuntimeError, match="API 画本失败") as info:
            provider.annotate_script(SOURCE)
    wire.assert_not_called()
    assert "private-fixture" not in str(info.value) and SOURCE not in str(info.value)
