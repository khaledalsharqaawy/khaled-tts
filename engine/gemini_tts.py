"""أصوات Gemini السحابية (اختيارية) لمحرك خالد.

بتقرا المفتاح من متغير البيئة GEMINI_API_KEY أو من ملف المستخدم
(نفس مكان مفتاح قارئ الصور: ~/.config/khaled-ocr/gemini.key)،
وعمرها ما بتحطه في الحزمة ولا في أي رسالة خطأ.

لو مفيش مفتاح أو مفيش إنترنت أو الحد خلص، بيرمي GeminiError
والمحرك بيرجع للمحلي.
"""
from __future__ import annotations

import base64
import io
import json
import os
import urllib.error
import urllib.request
import wave
from pathlib import Path

API_ROOT = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_MODEL = "gemini-3.8-flash-tts"
FALLBACK_MODEL = "gemini-2.5-flash-preview-tts"
TIMEOUT = 30

# الأصوات الجاهزة في Gemini TTS (الأساسية + مكتبة الأصوات الموسّعة).
PREBUILT_VOICES = [
    "Kore", "Puck", "Charon", "Fenrir", "Aoede", "Leda", "Orus", "Zephyr",
    "Achernar", "Achird", "Algenib", "Algieba", "Alnilam", "Autonoe",
    "Despina", "Enceladus", "Erinome", "Gacrux", "Iapetus", "Laomedeia",
    "Pulcherrima", "Rasalgethi", "Sadachbia", "Sadaltager", "Schedar",
    "Sulafat", "Umbriel", "Vindemiatrix", "Zubenelgenubi",
]

KEY_FILES = [
    Path.home() / ".config" / "khaled-ocr" / "gemini.key",
    Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "khaled" / "gemini.key",
]


class GeminiError(RuntimeError):
    """فشل الاتصال بجيمناي. الرسالة آمنة (مفيهاش مفتاح)."""


def _sanitize(text: str) -> str:
    key = find_key()
    if key:
        text = text.replace(key, "[مفتاح مخفي]")
    return text[:400]


def find_key() -> str | None:
    for var in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        v = os.environ.get(var)
        if v and v.strip():
            return v.strip()
    for p in KEY_FILES:
        try:
            if p.is_file():
                v = p.read_text(encoding="utf-8").strip()
                if v:
                    return v
        except OSError:
            continue
    return None


def available() -> bool:
    return find_key() is not None


def voices() -> list[str]:
    """قائمة أصوات جيمناي المتاحة."""
    return list(PREBUILT_VOICES)


def _request(url: str, payload: dict, key: str) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url, data=data,
        headers={"Content-Type": "application/json", "x-goog-api-key": key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "ignore")
        except Exception:
            pass
        raise GeminiError(_sanitize(f"HTTP {exc.code}: {detail}")) from None
    except urllib.error.URLError as exc:
        raise GeminiError(_sanitize(f"مفيش اتصال: {exc.reason}")) from None
    except Exception as exc:  # noqa: BLE001
        raise GeminiError(_sanitize(f"{type(exc).__name__}: {exc}")) from None


def _decode_audio(raw: bytes) -> tuple[bytes, int]:
    """يرجّع (PCM 16 بت أحادي, معدل العينات)."""
    if raw[:4] == b"RIFF":
        with wave.open(io.BytesIO(raw), "rb") as w:
            return w.readframes(w.getnframes()), w.getframerate()
    return raw, 24000


def _collect_b64(obj, out: list) -> None:
    """يجمع كل حقول data للصوت من ردود مختلفة الشكل."""
    if isinstance(obj, dict):
        mime = obj.get("mimeType") or obj.get("mime_type") or ""
        if "data" in obj and isinstance(obj["data"], str) and (
            "audio" in mime.lower() or "inlineData" in obj or "inline_data" in obj
            or mime == ""
        ):
            out.append(obj["data"])
        for v in obj.values():
            _collect_b64(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _collect_b64(v, out)


def synthesize(text: str, voice: str = "Kore", model: str | None = None) -> tuple[bytes, int]:
    """نص -> (PCM 16 بت أحادي, معدل العينات)."""
    key = find_key()
    if not key:
        raise GeminiError("مفيش مفتاح Gemini")
    text = (text or "").strip()
    if not text:
        raise GeminiError("نص فاضي")
    model = model or os.environ.get("KHALED_GEMINI_MODEL") or DEFAULT_MODEL

    # (١) واجهة Interactions الحديثة
    try:
        resp = _request(f"{API_ROOT}/interactions", {
            "model": model,
            "input": [{
                "type": "user_input",
                "content": [{"type": "text", "text": text}],
            }],
            "response_format": {"type": "audio"},
            "generation_config": {"speech_config": [{"voice": voice}]},
        }, key)
        b64 = []
        _collect_b64(resp, b64)
        if b64:
            raw = base64.b64decode(b64[-1])
            return _decode_audio(raw)
        raise GeminiError("رد جيمناي مفيهوش صوت")
    except GeminiError as first:
        # (٢) الواجهة القديمة المستقرة
        for m in (model, FALLBACK_MODEL):
            try:
                resp = _request(f"{API_ROOT}/models/{m}:generateContent", {
                    "contents": [{"parts": [{"text": text}]}],
                    "generationConfig": {
                        "responseModalities": ["AUDIO"],
                        "speechConfig": {
                            "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}
                        },
                    },
                }, key)
                parts = (resp.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
                for part in parts:
                    inline = part.get("inlineData") or part.get("inline_data")
                    if inline and inline.get("data"):
                        return _decode_audio(base64.b64decode(inline["data"]))
            except GeminiError:
                continue
        raise first


if __name__ == "__main__":
    import sys
    if not available():
        print("مفيش مفتاح Gemini (GEMINI_API_KEY أو ~/.config/khaled-ocr/gemini.key)")
        sys.exit(2)
    pcm, sr = synthesize(sys.argv[1] if len(sys.argv) > 1 else "مرحبًا بكم", "Kore")
    print("ok", len(pcm), sr)
