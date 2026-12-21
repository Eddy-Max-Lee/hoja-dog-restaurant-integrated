"""The booking preview must use Taiwan Mandarin without exposing its key or private lines."""
import os
from unittest.mock import patch

import pytest

from web import main


WAV = b"RIFF" + (4).to_bytes(4, "little") + b"WAVE"


@pytest.fixture(autouse=True)
def disable_voai_for_azure_tests(monkeypatch):
    monkeypatch.setenv("VOAI_API", "")


def test_booking_audio_uses_azure_taiwan_voice_and_caches_public_lines():
    main._booking_azure_cache.clear()
    response = type("AzureResponse", (), {"ok": True, "content": WAV})()
    with patch.dict(os.environ, {"AZURE_SPEECH_KEY": "test-key", "AZURE_SPEECH_REGION": "eastasia"}), \
            patch.object(main.requests, "post", return_value=response) as post:
        client = main.app.test_client()
        payload = {"role": "agent", "text": "你好 & <訂位>", "locale": "zh-TW"}
        first = client.post("/u/booking-preview/audio", json=payload)
        second = client.post("/u/booking-preview/audio", json=payload)

    assert first.status_code == second.status_code == 200
    assert first.headers["X-Audio-Cache"] == "MISS"
    assert second.headers["X-Audio-Cache"] == "HIT"
    assert post.call_count == 1
    assert post.call_args.args[0] == "https://eastasia.tts.speech.microsoft.com/cognitiveservices/v1"
    assert b'zh-TW-HsiaoChenNeural' in post.call_args.kwargs["data"]
    assert b'&amp; &lt;' in post.call_args.kwargs["data"]


def test_booking_audio_never_caches_private_lines():
    main._booking_azure_cache.clear()
    response = type("AzureResponse", (), {"ok": True, "content": WAV})()
    with patch.dict(os.environ, {"AZURE_SPEECH_KEY": "test-key", "AZURE_SPEECH_REGION": "eastasia"}), \
            patch.object(main.requests, "post", return_value=response) as post:
        client = main.app.test_client()
        payload = {"role": "clerk", "text": "王先生的訂位", "locale": "zh-TW", "private": True}
        first = client.post("/u/booking-preview/audio", json=payload)
        second = client.post("/u/booking-preview/audio", json=payload)

    assert first.status_code == second.status_code == 200
    assert first.headers["X-Audio-Cache"] == second.headers["X-Audio-Cache"] == "BYPASS"
    assert post.call_count == 2
    assert b'zh-TW-YunJheNeural' in post.call_args.kwargs["data"]
    assert not main._booking_azure_cache


def test_booking_audio_without_key_keeps_existing_local_fallback():
    response = type("LocalResponse", (), {"ok": False, "status_code": 424})()
    with patch.dict(os.environ, {"AZURE_SPEECH_KEY": "", "AZURE_SPEECH_REGION": "eastasia"}), \
            patch.object(main.requests, "post", return_value=response) as post:
        result = main.app.test_client().post("/u/booking-preview/audio", json={
            "role": "agent", "text": "您好", "locale": "zh-TW",
        })

    assert result.status_code == 424
    assert post.call_args.args[0] == "http://127.0.0.1:8791/speech"


def test_booking_audio_accepts_resource_endpoint():
    main._booking_azure_cache.clear()
    response = type("AzureResponse", (), {"ok": True, "content": WAV})()
    settings = {
        "AZURE_SPEECH_KEY": "test-key",
        "AZURE_SPEECH_REGION": "eastasia",
        "AZURE_SPEECH_ENDPOINT": "https://hoja-speech.cognitiveservices.azure.com/",
    }
    with patch.dict(os.environ, settings), patch.object(main.requests, "post", return_value=response) as post:
        result = main.app.test_client().post("/u/booking-preview/audio", json={
            "role": "agent", "text": "您好", "locale": "zh-TW", "private": True,
        })

    assert result.status_code == 200
    assert post.call_args.args[0] == "https://hoja-speech.cognitiveservices.azure.com/tts/cognitiveservices/v1"
