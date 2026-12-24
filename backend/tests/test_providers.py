import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx
import pytest

from app.providers import ENDPOINTS, models, stream


@pytest.mark.parametrize("name", list(ENDPOINTS))
def test_protocol(turn, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    prefix = f"FORGEPILOT_{name.upper()}_"
    monkeypatch.setenv(prefix + "KEY", "fixture-only")
    monkeypatch.setenv(prefix + "MODEL", "test-model")
    assert models()[name] == "test-model"

    @contextmanager
    def simulated(method: str, url: str, **kwargs: Any) -> Iterator[httpx.Response]:
        assert url == ENDPOINTS[name] and method == "POST"
        body = kwargs["json"]
        assert body["stream"] and body["model"] == "test-model"
        if name == "anthropic":
            assert body["system"] and kwargs["headers"]["x-api-key"] == "fixture-only"
            frames = [
                {"type": "message_start", "message": {"usage": {"input_tokens": 4}}},
                {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "你好"}},
                {
                    "type": "message_delta",
                    "delta": {"stop_reason": "end_turn"},
                    "usage": {"output_tokens": 2},
                },
                {"type": "message_stop"},
            ]
        else:
            assert body["messages"][0]["role"] == "system"
            assert kwargs["headers"]["Authorization"] == "Bearer fixture-only"
            frames = [
                {"choices": [{"delta": {"content": "你好"}}]},
                {"choices": [], "usage": {"total_tokens": 6}},
            ]
        raw = "".join("data: " + json.dumps(frame) + "\n\n" for frame in frames)
        if name != "anthropic":
            raw += "data: [DONE]\n\n"
        yield httpx.Response(200, text=raw, request=httpx.Request(method, url))

    monkeypatch.setattr(httpx, "stream", simulated)
    usage: dict[str, int] = {}
    assert list(stream(name, "test-model", [{"role": "user", "content": "hi"}], usage, turn)) == [
        "你好"
    ]
    assert usage["total"] == 6


def test_unconfigured(turn, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FORGEPILOT_OPENAI_KEY", raising=False)
    assert "openai" not in models()
    with pytest.raises(ValueError):
        list(stream("openai", "test-model", [], {}, turn))
    with pytest.raises(ValueError, match="模型配置"):
        list(stream("openai", "test-model", [{"role": "user", "content": "你好"}], {}, turn))
