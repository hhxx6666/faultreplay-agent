import io
import json
from typing import Self
from urllib.error import HTTPError

import pytest

import faultreplay.openai as openai_adapter
from faultreplay.cli import main
from faultreplay.replay import InputError


class DummyResponse:
    def __init__(self, payload: dict) -> None:
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> bool:
        return False


def test_openai_responses_url_handles_defaults_and_trailing_responses(monkeypatch):
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    assert openai_adapter.openai_responses_url() == "https://api.openai.com/v1/responses"
    assert openai_adapter.openai_responses_url("https://gateway.example/v1/") == "https://gateway.example/v1/responses"
    assert (
        openai_adapter.openai_responses_url("https://gateway.example/v1/responses")
        == "https://gateway.example/v1/responses"
    )
    assert (
        openai_adapter.openai_responses_url("https://gateway.example/v1/RESPONSES/")
        == "https://gateway.example/v1/responses"
    )
    for bad in ("ftp://gateway.example/v1", "file:///etc/passwd", "not-a-url"):
        with pytest.raises(InputError, match="http or https"):
            openai_adapter.openai_responses_url(bad)


def test_suggest_posts_structured_schema_with_unredirected_auth(monkeypatch):
    captured = {}

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["method"] = request.get_method()
        captured["timeout"] = timeout
        captured["headers"] = dict(request.header_items())
        captured["unredirected"] = dict(request.unredirected_hdrs)
        captured["body"] = json.loads(request.data.decode("utf-8"))
        return DummyResponse({
            "status": "completed",
            "output": [{
                "type": "message",
                "content": [{"type": "output_text", "text": '{"remove_ids":["temp-01","temp-02"]}'}],
            }],
        })

    monkeypatch.setattr(openai_adapter, "urlopen", fake_urlopen)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-secret")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://compat.example/v1/responses")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-4.1-mini")
    monkeypatch.setenv("OPENAI_TIMEOUT", "12.5")

    reply = openai_adapter.suggest("system instructions", '{"events":[]}')
    assert reply == '{"remove_ids":["temp-01","temp-02"]}'
    assert captured["url"] == "https://compat.example/v1/responses"
    assert captured["method"] == "POST"
    assert captured["timeout"] == 12.5
    assert captured["unredirected"]["Authorization"] == "Bearer sk-test-secret"
    assert "Authorization" not in {k for k in captured["headers"] if k not in captured["unredirected"]}
    assert captured["body"]["model"] == "gpt-4.1-mini"
    assert captured["body"]["instructions"] == "system instructions"
    assert captured["body"]["input"] == '{"events":[]}'
    assert captured["body"]["store"] is False
    assert captured["body"]["text"]["format"]["strict"] is True
    assert captured["body"]["text"]["format"]["schema"]["required"] == ["remove_ids"]


def test_suggest_error_handling_and_output_text_fallback(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(InputError, match="OPENAI_API_KEY"):
        openai_adapter.suggest("sys", "{}")

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("OPENAI_TIMEOUT", "0")
    with pytest.raises(InputError, match="OPENAI_TIMEOUT"):
        openai_adapter.suggest("sys", "{}")
    monkeypatch.delenv("OPENAI_TIMEOUT", raising=False)

    def raise_http(request, timeout):
        raise HTTPError(request.full_url, 429, "Too Many Requests", {}, io.BytesIO(b"rate limited"))

    monkeypatch.setattr(openai_adapter, "urlopen", raise_http)
    with pytest.raises(InputError, match="OpenAI HTTP 429"):
        openai_adapter.suggest("sys", "{}")

    monkeypatch.setattr(openai_adapter, "urlopen", lambda _req, timeout: DummyResponse({"status": "incomplete"}))
    with pytest.raises(InputError, match="did not complete"):
        openai_adapter.suggest("sys", "{}")

    monkeypatch.setattr(
        openai_adapter,
        "urlopen",
        lambda _req, timeout: DummyResponse({"status": "completed", "output_text": '{"remove_ids":[]}'}),
    )
    assert openai_adapter.suggest("sys", "{}") == '{"remove_ids":[]}'


def test_cli_demo_supports_builtin_openai_adapter_and_offline_fallback(tmp_path, monkeypatch):
    calls = 0

    def fake_urlopen(request, timeout):
        nonlocal calls
        calls += 1
        body = json.loads(request.data.decode("utf-8"))
        message = json.loads(body["input"])
        noise = [event["id"] for event in message["events"] if event["type"] != "sensor.motion"]
        suggestion = noise if noise else []
        return DummyResponse({
            "status": "completed",
            "output": [{
                "type": "message",
                "content": [{"type": "output_text", "text": json.dumps({"remove_ids": suggestion})}],
            }],
        })

    monkeypatch.setattr(openai_adapter, "urlopen", fake_urlopen)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-demo-test")
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    assert openai_adapter.DEFAULT_OPENAI_MODEL == "gpt-5.4-mini"

    out_ok = tmp_path / "openai-ok"
    assert main(["demo", "--model", "faultreplay.openai:suggest", "--output", str(out_ok)]) == 0
    assert calls >= 1
    manifest = json.loads((out_ok / "current.json").read_text(encoding="utf-8"))
    report = (out_ok / manifest["artifacts"]["report"]).read_text(encoding="utf-8")
    assert "Single-deletion verified — yes" in report
    assert "model" in report

    # Without OPENAI_API_KEY, the adapter fails safely and offline reduction still succeeds.
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    out_fallback = tmp_path / "openai-fallback"
    assert main(["demo", "--model", "faultreplay.openai:suggest", "--output", str(out_fallback)]) == 0
    manifest_fb = json.loads((out_fallback / "current.json").read_text(encoding="utf-8"))
    report_fb = (out_fallback / manifest_fb["artifacts"]["report"]).read_text(encoding="utf-8")
    assert "OPENAI_API_KEY is not set" in report_fb
    assert "Single-deletion verified — yes" in report_fb
