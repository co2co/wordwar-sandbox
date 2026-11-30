from __future__ import annotations

from collections import OrderedDict
import re
from typing import Any

import edge_tts
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/tts", tags=["tts"])

DEFAULT_VOICE = "zh-CN-YunjianNeural"
DEFAULT_RATE = "-6%"
DEFAULT_PITCH = "-5Hz"

RECOMMENDED_VOICES: list[dict[str, str]] = [
    {
        "id": "zh-CN-YunjianNeural",
        "label": "云健 · 沧桑史官（男）",
        "style": "浑厚沧桑，适合史诗编年史与老史官旁白",
        "rate": "-6%",
        "pitch": "-5Hz",
    },
    {
        "id": "zh-CN-YunyangNeural",
        "label": "云扬 · 庄重播音（男）",
        "style": "沉稳克制，适合正史战报与帝王诏令",
        "rate": "-4%",
        "pitch": "-3Hz",
    },
    {
        "id": "zh-CN-YunxiNeural",
        "label": "云希 · 清朗说书（男）",
        "style": "清朗流畅，适合小说叙事与年轻谋士",
        "rate": "+0%",
        "pitch": "+0Hz",
    },
    {
        "id": "zh-CN-XiaoxiaoNeural",
        "label": "晓晓 · 温润评述（女）",
        "style": "温润沉着，适合古风女声旁白",
        "rate": "-2%",
        "pitch": "+0Hz",
    },
]

# Dedicated voice profiles aligned with each monarch's gender & persona in avatars/SOUL.md
ENTITY_VOICE_PROFILES: dict[str, dict[str, str]] = {
    "chronicler": {
        "name": "沧澜老史官",
        "gender": "male",
        "voice": "zh-CN-YunjianNeural",
        "rate": "-6%",
        "pitch": "-5Hz",
    },
    "nation_1": {
        "name": "景朝国主",
        "gender": "male",
        "voice": "zh-CN-YunyangNeural",
        "rate": "-4%",
        "pitch": "-3Hz",
    },
    "nation_2": {
        "name": "大渊统帅",
        "gender": "male",
        "voice": "zh-CN-YunjianNeural",
        "rate": "+4%",
        "pitch": "-3Hz",
    },
    "nation_3": {
        "name": "西岐军主",
        "gender": "male",
        "voice": "zh-CN-YunyangNeural",
        "rate": "-8%",
        "pitch": "-6Hz",
    },
    "nation_4": {
        "name": "南泽国主",
        "gender": "male",
        "voice": "zh-CN-YunxiNeural",
        "rate": "-5%",
        "pitch": "-2Hz",
    },
    "nation_5": {
        "name": "东澜执政官",
        "gender": "female",
        "voice": "zh-CN-XiaoxiaoNeural",
        "rate": "+2%",
        "pitch": "-2Hz",
    },
    "nation_6": {
        "name": "蓬国岛主",
        "gender": "female",
        "voice": "zh-CN-XiaoyiNeural",
        "rate": "+4%",
        "pitch": "-2Hz",
    },
    "nation_7": {
        "name": "岚国国主",
        "gender": "male",
        "voice": "zh-CN-YunxiNeural",
        "rate": "+6%",
        "pitch": "+3Hz",
    },
    "nation_8": {
        "name": "朔国汗王",
        "gender": "male",
        "voice": "zh-CN-YunjianNeural",
        "rate": "+6%",
        "pitch": "+2Hz",
    },
}

_VOICE_DEFAULTS: dict[str, tuple[str, str]] = {
    v["id"]: (v["rate"], v["pitch"]) for v in RECOMMENDED_VOICES
}
_VALID_VOICE_RE = re.compile(r"^[a-z]{2,3}-[A-Z]{2}(?:-[a-zA-Z]+)?-[A-Za-z]+Neural$")
_VALID_RATE_RE = re.compile(r"^[+-]\d{1,2}%$")
_VALID_PITCH_RE = re.compile(r"^[+-]\d{1,2}Hz$")

_MAX_CACHE_ITEMS = 64
_AUDIO_CACHE: OrderedDict[tuple[str, str, str, str], bytes] = OrderedDict()


class TTSSpeakRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)
    entity_id: str | None = Field(default=None)
    voice: str | None = Field(default=None)
    rate: str | None = Field(default=None)
    pitch: str | None = Field(default=None)


def sanitize_chronicle_text(raw: str) -> str:
    """Clean Markdown syntax and excessive whitespace for natural Chinese TTS narration."""
    text = raw.strip()
    if not text:
        return ""
    text = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    text = re.sub(r"[#*_`~>]+", "", text)
    text = re.sub(r"\r\n?", "\n", text)
    text = re.sub(r"\n{2,}", "。\n", text)
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


def resolve_voice_params(
    entity_id: str | None,
    voice: str | None,
    rate: str | None,
    pitch: str | None,
) -> tuple[str, str, str]:
    """Resolve effective (voice, rate, pitch) with entity preset fallback and explicit overrides."""
    profile = ENTITY_VOICE_PROFILES.get((entity_id or "").strip())
    if profile:
        base_voice = profile["voice"]
        base_rate = profile["rate"]
        base_pitch = profile["pitch"]
    else:
        base_voice = DEFAULT_VOICE
        base_rate = DEFAULT_RATE
        base_pitch = DEFAULT_PITCH

    eff_voice = (voice or base_voice).strip()
    if voice and voice.strip() != base_voice:
        v_rate, v_pitch = _VOICE_DEFAULTS.get(eff_voice, (DEFAULT_RATE, DEFAULT_PITCH))
        eff_rate = (rate or v_rate).strip()
        eff_pitch = (pitch or v_pitch).strip()
    else:
        eff_rate = (rate or base_rate).strip()
        eff_pitch = (pitch or base_pitch).strip()
    return eff_voice, eff_rate, eff_pitch


async def synthesize_edge_tts(text: str, voice: str, rate: str, pitch: str) -> bytes:
    """Synthesize MP3 audio bytes via Microsoft Edge TTS."""
    communicate = edge_tts.Communicate(text=text, voice=voice, rate=rate, pitch=pitch)
    chunks: list[bytes] = []
    async for chunk in communicate.stream():
        if chunk.get("type") == "audio":
            data = chunk.get("data")
            if data:
                chunks.append(data)
    audio = b"".join(chunks)
    if not audio:
        raise RuntimeError("Edge TTS 返回空音频流")
    return audio


def _cache_get(key: tuple[str, str, str, str]) -> bytes | None:
    data = _AUDIO_CACHE.get(key)
    if data is not None:
        _AUDIO_CACHE.move_to_end(key)
    return data


def _cache_put(key: tuple[str, str, str, str], data: bytes) -> None:
    _AUDIO_CACHE[key] = data
    _AUDIO_CACHE.move_to_end(key)
    while len(_AUDIO_CACHE) > _MAX_CACHE_ITEMS:
        _AUDIO_CACHE.popitem(last=False)


@router.get("/voices")
def list_tts_voices() -> dict[str, Any]:
    return {
        "default_voice": DEFAULT_VOICE,
        "voices": RECOMMENDED_VOICES,
        "entity_profiles": ENTITY_VOICE_PROFILES,
    }


@router.post("/speak")
async def speak_chronicle(req: TTSSpeakRequest) -> Response:
    clean_text = sanitize_chronicle_text(req.text)
    if not clean_text:
        raise HTTPException(status_code=400, detail="朗读文本不能为空")

    voice, rate, pitch = resolve_voice_params(
        entity_id=req.entity_id,
        voice=req.voice,
        rate=req.rate,
        pitch=req.pitch,
    )
    if not _VALID_VOICE_RE.match(voice):
        raise HTTPException(status_code=400, detail=f"无效的音色名称: {voice}")
    if not _VALID_RATE_RE.match(rate):
        raise HTTPException(status_code=400, detail=f"无效的语速参数: {rate}")
    if not _VALID_PITCH_RE.match(pitch):
        raise HTTPException(status_code=400, detail=f"无效的音调参数: {pitch}")

    cache_key = (clean_text, voice, rate, pitch)
    cached = _cache_get(cache_key)
    if cached is not None:
        return Response(
            content=cached,
            media_type="audio/mpeg",
            headers={
                "X-TTS-Cache": "hit",
                "X-TTS-Voice": voice,
                "Cache-Control": "private, max-age=3600",
            },
        )

    try:
        audio_bytes = await synthesize_edge_tts(clean_text, voice=voice, rate=rate, pitch=pitch)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Edge TTS 语音合成失败: {exc}") from exc

    _cache_put(cache_key, audio_bytes)
    return Response(
        content=audio_bytes,
        media_type="audio/mpeg",
        headers={
            "X-TTS-Cache": "miss",
            "X-TTS-Voice": voice,
            "Cache-Control": "private, max-age=3600",
        },
    )
