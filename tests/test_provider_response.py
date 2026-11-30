"""Keep incomplete model output separate from letter decisions."""
import json
import time

import httpx
import pytest

from medika.config import Settings
from medika.provider import BaselineProvider, OUTPUT_TOKEN_LIMITS, ProviderError, SYSTEM_PROMPT


def response(content, finish_reason="stop", tokens=100):
    return httpx.Response(200, json={
        "choices": [{"finish_reason": finish_reason, "message": {"content": content}}],
        "usage": {"prompt_tokens": 50, "completion_tokens": tokens,
                  "completion_tokens_details": {"reasoning_tokens": 20}},
    })


def provider_with_replies(monkeypatch, replies):
    provider = BaselineProvider(Settings(model="qwen-38"))
    provider.last_verified = time.time()
    calls = []
    iterator = iter(replies)

    def request(method, route, **kwargs):
        calls.append(kwargs["json"])
        reply = next(iterator)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(provider, "_request", request)
    return provider, calls


def test_truncation_retries_once_and_keeps_original_model_prompt_and_images(monkeypatch):
    complete = {"document_type": "sick_letter", "summary": "Dokumen rekaan", "rest_days": 2}
    provider, calls = provider_with_replies(monkeypatch, [
        response('{"document_type":', "length", 8192), response(json.dumps(complete)),
    ])
    images = ["data:image/jpeg;base64,ZmFrZQ=="]
    raw, metrics = provider.analyze(images)
    assert raw == complete
    assert [call["max_tokens"] for call in calls] == list(OUTPUT_TOKEN_LIMITS)
    assert calls[0]["messages"] == calls[1]["messages"]
    assert calls[0]["messages"][0]["content"] == SYSTEM_PROMPT
    assert calls[0]["messages"][1]["content"][-1]["image_url"]["url"] == images[0]
    assert all(call["model"] == "qwen-38" and call["temperature"] == 0 for call in calls)
    assert metrics["model_attempts"] == 2
    assert metrics["output_tokens"] == 8292
    assert metrics["input_tokens"] == 100
    assert metrics["reasoning_tokens"] == 40


def test_complete_response_needs_only_one_attempt(monkeypatch):
    provider, calls = provider_with_replies(monkeypatch, [response('{"ok":true}')])
    raw, metrics = provider.analyze(["data:image/jpeg;base64,ZmFrZQ=="])
    assert raw == {"ok": True} and len(calls) == 1
    assert metrics["model_attempts"] == 1


def test_persistent_truncation_never_accepts_even_valid_partial_json(monkeypatch):
    provider, calls = provider_with_replies(monkeypatch, [
        response('{"passed":true}', "length"), response('{"passed":true}', "length"),
    ])
    with pytest.raises(ProviderError, match="terpotong setelah percobaan ulang"):
        provider.analyze(["data:image/jpeg;base64,ZmFrZQ=="])
    assert len(calls) == 2


@pytest.mark.parametrize("reply", [response('not JSON'), ProviderError("Layanan model belum dapat dihubungi.")])
def test_other_failures_are_not_silently_retried_or_replaced(monkeypatch, reply):
    provider, calls = provider_with_replies(monkeypatch, [reply])
    with pytest.raises(ProviderError):
        provider.analyze(["data:image/jpeg;base64,ZmFrZQ=="])
    assert len(calls) == 1
