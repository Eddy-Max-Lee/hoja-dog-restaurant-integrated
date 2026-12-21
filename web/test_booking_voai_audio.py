"""VOAI voices the clerk only. Azure voices the agent and backs up the clerk."""
from unittest.mock import patch

from web import main


WAV = b"RIFF" + (4).to_bytes(4, "little") + b"WAVE"


def test_voai_voice_is_used_and_public_line_is_cached(monkeypatch):
    monkeypatch.setenv("VOAI_API", "test-voai-key")
    main._booking_voai_cache.clear()
    audio = type("Audio", (), {"ok": True, "content": WAV})()
    with patch.object(main.requests, "post", return_value=audio) as post:
        client = main.app.test_client()
        payload = {"role": "clerk", "text": "您好", "locale": "zh-TW"}
        first = client.post("/u/booking-preview/audio", json=payload)
        second = client.post("/u/booking-preview/audio", json=payload)

    assert first.status_code == second.status_code == 200
    assert first.headers["X-Audio-Provider"] == second.headers["X-Audio-Provider"] == "VOAI"
    assert first.headers["X-Audio-Cache"] == "MISS"
    assert second.headers["X-Audio-Cache"] == "HIT"
    assert post.call_count == 1
    assert post.call_args.args[0] == "https://connect.voai.ai/TTS/Speech"
    assert post.call_args.kwargs["json"] == {
        "version": "Sota+", "text": "您好", "speaker": "佑希", "style": "聊天", "speed": 1,
    }


def test_voai_failure_uses_azure(monkeypatch):
    monkeypatch.setenv("VOAI_API", "test-voai-key")
    monkeypatch.setenv("AZURE_SPEECH_KEY", "test-azure-key")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "eastasia")
    main._booking_voai_cache.clear()
    main._booking_azure_cache.clear()
    bad = type("Audio", (), {"ok": False, "content": b""})()
    good = type("Audio", (), {"ok": True, "content": WAV})()
    with patch.object(main.requests, "post", side_effect=[bad, good]) as post:
        result = main.app.test_client().post("/u/booking-preview/audio", json={
            "role": "clerk", "text": "您好", "locale": "zh-TW", "private": True,
        })

    assert result.status_code == 200
    assert result.headers["X-Audio-Provider"] == "Azure"
    assert post.call_count == 2
    assert post.call_args_list[0].args[0] == "https://connect.voai.ai/TTS/Speech"
    assert post.call_args_list[1].args[0].endswith("/cognitiveservices/v1")


def test_voai_private_line_is_not_cached(monkeypatch):
    monkeypatch.setenv("VOAI_API", "test-voai-key")
    main._booking_voai_cache.clear()
    audio = type("Audio", (), {"ok": True, "content": WAV})()
    with patch.object(main.requests, "post", return_value=audio) as post:
        client = main.app.test_client()
        payload = {"role": "clerk", "text": "王先生您好", "locale": "zh-TW", "private": True}
        first = client.post("/u/booking-preview/audio", json=payload)
        second = client.post("/u/booking-preview/audio", json=payload)

    assert first.headers["X-Audio-Cache"] == second.headers["X-Audio-Cache"] == "BYPASS"
    assert post.call_count == 2
    assert not main._booking_voai_cache


def test_agent_uses_azure_even_when_voai_is_configured(monkeypatch):
    monkeypatch.setenv("VOAI_API", "test-voai-key")
    monkeypatch.setenv("AZURE_SPEECH_KEY", "test-azure-key")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "eastasia")
    audio = type("Audio", (), {"ok": True, "content": WAV})()
    with patch.object(main.requests, "post", return_value=audio) as post:
        result = main.app.test_client().post("/u/booking-preview/audio", json={
            "role": "agent", "text": "您好，我想訂位。", "locale": "zh-TW", "private": True,
        })
    assert result.headers["X-Audio-Provider"] == "Azure"
    assert post.call_count == 1
    assert b"zh-TW-HsiaoChenNeural" in post.call_args.kwargs["data"]
    assert b"prosody" not in post.call_args.kwargs["data"]


def test_filter_suppresses_background_without_changing_duration_or_speech_band():
    import io
    import wave
    import numpy as np

    rate = 24000
    t = np.arange(rate * 6) / rate
    music = 0.025 * np.sin(2 * np.pi * 131 * t)
    voice = 0.1 * np.sin(2 * np.pi * 1450 * t) * (t >= 2)
    wav = io.BytesIO()
    with wave.open(wav, "wb") as dst:
        dst.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        dst.writeframes(((music + voice) * 32768).astype("<i2").tobytes())
    clean = main.filter_voai_wav(wav.getvalue())
    with wave.open(io.BytesIO(clean)) as src:
        assert src.getframerate() == rate and src.getnframes() == len(t)
        result = np.frombuffer(src.readframes(len(t)), "<i2") / 32768
    assert result[:rate].std() < music[:rate].std() * 0.1
    assert (result[rate * 3:] - voice[rate * 3:]).std() < 0.005


def test_voai_filters_before_cache_and_for_private_clips(monkeypatch):
    monkeypatch.setenv("VOAI_API", "test")
    main._booking_voai_cache.clear()
    audio = type("Audio", (), {"ok": True, "content": WAV})()
    with patch.object(main.requests, "post", return_value=audio), \
            patch.object(main, "filter_voai_wav", return_value=b"filtered") as apply_filter:
        client = main.app.test_client()
        for private in (False, False, True):
            result = client.post("/u/booking-preview/audio", json={
                "role": "clerk", "text": "您好", "locale": "zh-TW", "private": private,
            })
            assert result.data == b"filtered"
        assert apply_filter.call_count == 2
