#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""أصوات إضافية عربية: كريم وميرو.

الموديلين من عائلة Piper (VITS على onnxruntime)، وبيتشغّلوا بنفس المكتبة.
الملفات بتتوزّع زي ما هي من المصدر الرسمي، وأي مطابقة لصيغة قديمة بتتعمل
في الذاكرة وقت التحميل — الملفات نفسها مش بتتعدّل (مهم لترخيص ميرو ND).

- كريم: ar_JO-kareem-medium من rhasspy/piper-voices — ترخيص Piper: MIT.
- ميرو: phoonnx_ar_miro_espeak من OpenVoiceOS — CC-BY-NC-ND-4.0
  (استخدام شخصي غير تجاري، من غير تعديل، مع ذكر المصدر).
"""
from __future__ import annotations

import json
import os
import tempfile
import wave
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
EXTRA_DIR = HERE / "models" / "extra"

SR_OUT = 24000

VOICES = {
    "ar9": {
        "label": "كريم (ذكر)",
        "onnx": "kareem/ar_JO-kareem-medium.onnx",
        "config": "kareem/ar_JO-kareem-medium.onnx.json",
        "license": "MIT (Piper, rhasspy/piper-voices)",
        "source": "https://huggingface.co/rhasspy/piper-voices",
        "needs_fix": False,
    },
    "ar10": {
        "label": "ميرو (ذكر)",
        "onnx": "miro/miro_ar.onnx",
        "config": "miro/miro_ar.json",
        "license": "CC-BY-NC-ND-4.0 (استخدام شخصي غير تجاري)",
        "source": "https://huggingface.co/OpenVoiceOS/phoonnx_ar_miro_espeak",
        "needs_fix": True,
    },
}

_cache: dict[str, object] = {}
_tmp_cfg: dict[str, str] = {}


def available(vid: str) -> bool:
    spec = VOICES.get(vid)
    if not spec:
        return False
    return (EXTRA_DIR / spec["onnx"]).exists() and (EXTRA_DIR / spec["config"]).exists()


def installed_ids() -> list[str]:
    return [v for v in VOICES if available(v)]


def _config_path(vid: str) -> str:
    """مسار الإعداد. لو الصيغة قديمة بنعمل نسخة مطبّعة في /tmp (الملف الأصلي مايتلمسش)."""
    spec = VOICES[vid]
    src = EXTRA_DIR / spec["config"]
    if not spec["needs_fix"]:
        return str(src)
    if vid in _tmp_cfg and os.path.exists(_tmp_cfg[vid]):
        return _tmp_cfg[vid]
    data = json.loads(src.read_text(encoding="utf-8"))
    # صيغة قديمة: phoneme_id_map بقيم مفردة + مفيش قسم espeak
    data.setdefault("espeak", {"voice": "ar"})
    data["phoneme_id_map"] = {
        k: ([v] if isinstance(v, int) else v) for k, v in data["phoneme_id_map"].items()
    }
    data["num_speakers"] = int(data.get("num_speakers") or 1)
    data["speaker_id_map"] = {}
    fd, path = tempfile.mkstemp(prefix=f"khaled-{vid}-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
    _tmp_cfg[vid] = path
    return path


def _voice(vid: str):
    if vid in _cache:
        return _cache[vid]
    from piper import PiperVoice  # استيراد متأخر: المكتبة تقيلة ومش لازم تكون موجودة

    onnx = EXTRA_DIR / VOICES[vid]["onnx"]
    if not onnx.exists():
        raise RuntimeError(f"موديل {vid} مش موجود في {onnx}")
    voice = PiperVoice.load(str(onnx), config_path=_config_path(vid))
    _cache[vid] = voice
    return voice


def _resample(x: np.ndarray, sr_in: int) -> np.ndarray:
    if sr_in == SR_OUT or len(x) == 0:
        return x.astype(np.float32)
    n_out = int(round(len(x) * SR_OUT / sr_in))
    xp = np.linspace(0, len(x) - 1, num=n_out, dtype=np.float64)
    return np.interp(xp, np.arange(len(x)), x).astype(np.float32)


def synthesize(text: str, vid: str, speed: float = 1.0) -> np.ndarray:
    """نص -> صوت ٢٤ كيلوهرتز بموديل كريم أو ميرو."""
    from piper import SynthesisConfig

    voice = _voice(vid)
    speed = max(0.5, min(2.0, float(speed or 1.0)))
    syn = SynthesisConfig(length_scale=1.0 / speed, normalize_audio=True)
    fd, path = tempfile.mkstemp(prefix="khaled-extra-", suffix=".wav")
    os.close(fd)
    try:
        with wave.open(path, "wb") as wf:
            voice.synthesize_wav(text, wf, syn_config=syn)
        with wave.open(path, "rb") as wf:
            sr = wf.getframerate()
            raw = wf.readframes(wf.getnframes())
        x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
        return _resample(x, sr)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


if __name__ == "__main__":
    import sys

    txt = sys.argv[1] if len(sys.argv) > 1 else "مرحبا بكم، هذا اختبار"
    for vid in VOICES:
        if not available(vid):
            print(vid, "مش موجود")
            continue
        a = synthesize(txt, vid)
        print(vid, f"{len(a)/SR_OUT:.2f}s", VOICES[vid]["license"])
