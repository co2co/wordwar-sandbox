from __future__ import annotations

from fastapi.testclient import TestClient
import pytest

from backend.app.api import tts_routes
from backend.app.main import app


client = TestClient(app)


def test_list_tts_voices():
    resp = client.get("/api/tts/voices")
    assert resp.status_code == 200
    data = resp.json()
    assert data["default_voice"] == "zh-CN-YunjianNeural"
    ids = [v["id"] for v in data["voices"]]
    assert "zh-CN-YunjianNeural" in ids
    assert "zh-CN-YunyangNeural" in ids

    profiles = data["entity_profiles"]
    assert profiles["chronicler"]["voice"] == "zh-CN-YunjianNeural"
    assert profiles["nation_4"]["voice"] == "zh-CN-YunxiNeural"
    assert profiles["nation_4"]["rate"] == "-5%"
    assert profiles["nation_5"]["gender"] == "female"
    assert profiles["nation_5"]["voice"] == "zh-CN-XiaoxiaoNeural"
    assert profiles["nation_6"]["gender"] == "female"
    assert profiles["nation_6"]["voice"] == "zh-CN-XiaoyiNeural"
    for i in range(1, 9):
        assert f"nation_{i}" in profiles


def test_sanitize_chronicle_text():
    raw = "## 第1年春季\n\n**燕国**出兵`北境`，诸侯震动。\n\n> 史官曰：乱世始矣。"
    cleaned = tts_routes.sanitize_chronicle_text(raw)
    assert "**" not in cleaned
    assert "##" not in cleaned
    assert "`" not in cleaned
    assert "燕国出兵北境" in cleaned


def test_speak_entity_profiles_and_cache(monkeypatch: pytest.MonkeyPatch):
    tts_routes._AUDIO_CACHE.clear()
    calls: list[tuple[str, str, str, str]] = []

    async def fake_synth(text: str, voice: str, rate: str, pitch: str) -> bytes:
        calls.append((text, voice, rate, pitch))
        return b"ID3FAKE_MP3_PAYLOAD"

    monkeypatch.setattr(tts_routes, "synthesize_edge_tts", fake_synth)

    # Default chronicler -> cache miss
    r1 = client.post("/api/tts/speak", json={"text": "沧澜元年春，诸侯并起。", "entity_id": "chronicler"})
    assert r1.status_code == 200
    assert r1.headers["content-type"].startswith("audio/mpeg")
    assert r1.headers["x-tts-cache"] == "miss"
    assert r1.headers["x-tts-voice"] == "zh-CN-YunjianNeural"
    assert calls[0] == ("沧澜元年春，诸侯并起。", "zh-CN-YunjianNeural", "-6%", "-5Hz")

    # Same text + entity -> cache hit
    r2 = client.post("/api/tts/speak", json={"text": "沧澜元年春，诸侯并起。", "entity_id": "chronicler"})
    assert r2.status_code == 200
    assert r2.headers["x-tts-cache"] == "hit"
    assert len(calls) == 1

    # Nation 4 (南泽) secret note -> zh-CN-YunxiNeural (-5%, -2Hz)
    r_n4 = client.post(
        "/api/tts/speak",
        json={"text": "南泽密致景朝：今冬暂且休战。", "entity_id": "nation_4"},
    )
    assert r_n4.status_code == 200
    assert r_n4.headers["x-tts-voice"] == "zh-CN-YunxiNeural"
    assert calls[1] == ("南泽密致景朝：今冬暂且休战。", "zh-CN-YunxiNeural", "-5%", "-2Hz")

    # Nation 6 (蓬国女岛主) secret note -> zh-CN-XiaoyiNeural
    r_n6 = client.post(
        "/api/tts/speak",
        json={"text": "蓬国密致东澜：海峡航道共守。", "entity_id": "nation_6"},
    )
    assert r_n6.status_code == 200
    assert r_n6.headers["x-tts-voice"] == "zh-CN-XiaoyiNeural"
    assert calls[2] == ("蓬国密致东澜：海峡航道共守。", "zh-CN-XiaoyiNeural", "+4%", "-2Hz")

    # Invalid voice -> 400
    r_bad_voice = client.post(
        "/api/tts/speak",
        json={"text": "测试", "voice": "invalid;voice"},
    )
    assert r_bad_voice.status_code == 400

    # Empty after markdown cleanup -> 400
    r_empty = client.post("/api/tts/speak", json={"text": "### ***"})
    assert r_empty.status_code == 400
