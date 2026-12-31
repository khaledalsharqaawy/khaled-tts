#!/usr/bin/env python3
"""عميل حاكي: بيبعت النص للخادم (وبيشغّله لو مش شغال) وبياخد ملف WAV.

الاستخدام المباشر:
    python3 client.py --text "نص" --out out.wav [--voice ar1] [--speed 1.0]

من speech-dispatcher بيتبعت بالشكل:
    python3 client.py --text "..." --out /tmp/x.wav --sd-rate 0 --sd-pitch 0 --sd-volume 0
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def sock_path() -> str:
    base = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
    d = Path(base) / "khaled"
    if not d.exists():
        try:
            d.mkdir(parents=True, exist_ok=True)
            os.chmod(d, 0o700)
        except OSError:
            d = Path("/tmp") / f"khaled-{os.getuid()}"
            d.mkdir(parents=True, exist_ok=True)
    return str(d / "sock")


def _send(req: dict, timeout: float = 120.0) -> dict:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    s.connect(sock_path())
    try:
        s.sendall((json.dumps(req, ensure_ascii=False) + "\n").encode("utf-8"))
        data = b""
        while not data.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            data += chunk
    finally:
        s.close()
    return json.loads(data.decode("utf-8") or "{}")


def ensure_daemon(timeout: float = 25.0) -> None:
    path = sock_path()
    if os.path.exists(path):
        try:
            _send({"cmd": "ping"}, timeout=3)
            return
        except OSError:
            pass
    log = Path(path).parent / "daemon.log"
    with open(log, "ab") as fh:
        subprocess.Popen(
            [sys.executable, str(HERE / "daemon.py"), "--daemon"],
            stdin=subprocess.DEVNULL, stdout=fh, stderr=fh,
            start_new_session=True, close_fds=True,
        )
    deadline = time.time() + timeout
    while time.time() < deadline:
        if os.path.exists(path):
            try:
                _send({"cmd": "ping"}, timeout=2)
                return
            except OSError:
                pass
        time.sleep(0.15)
    raise RuntimeError("الخادم ماشتغلش. شوف السجل: " + str(log))


# أنواع الأصوات اللي sd_generic بيبعتها في $VOICE -> معرّفاتنا
_SD_TYPE_TO_ID = {
    "FEMALE1": "ar1", "MALE1": "ar2", "FEMALE2": "ar3", "MALE2": "ar4",
    "FEMALE3": "ar5", "MALE3": "ar6", "CHILD_FEMALE": "ar7", "CHILD_MALE": "ar8",
}


def sd_num(value):
    """قيم speech-dispatcher (RATE/PITCH/VOLUME) ممكن تيجي رقم أو "default"
    أو فاضية. أي قيمة مش رقمية بتعتبر «مفيش قيمة» وترجع None، مش خطأ."""
    if value is None:
        return None
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def sd_rate_to_speed(rate: float) -> float:
    return max(0.5, min(2.5, 1.0 + rate / 125.0))


def sd_volume_to_gain(vol: float) -> float:
    return max(0.0, min(2.0, (100.0 + vol) / 100.0))


def sd_pitch_to_shift(pitch: float) -> float:
    return max(-0.3, min(0.3, pitch / 100.0 * 0.15))


CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "khaled" / "config.json"
def load_config() -> dict:
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except Exception:
        return {}


def say(text: str, out: str, voice: str | None = None, speed: float | None = None,
        pitch: float = 0.0, volume: float = 1.0, language: str = "auto",
        diacritizer: str | None = None, numbers_lang: str | None = None,
        voice_en: str | None = None) -> dict:
    cfg = load_config()
    if voice_en is None:
        voice_en = cfg.get("voice_en")
    if not voice:
        voice = cfg.get("voice_en" if language == "en" else "voice_ar")
    if speed is None:
        speed = float(cfg.get("speed", 1.0))
    if diacritizer is None:
        diacritizer = cfg.get("diacritizer", "hybrid")
    if numbers_lang is None:
        numbers_lang = cfg.get("numbers_lang", "ar")
    if numbers_lang not in ("ar", "en"):
        numbers_lang = "ar"
    ensure_daemon()
    return _send({"cmd": "say", "text": text, "out": out, "voice": voice,
                  "speed": speed, "pitch": pitch, "volume": volume,
                  "language": language, "diacritizer": diacritizer,
                  "numbers_lang": numbers_lang, "voice_en": voice_en})


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", default=None)
    ap.add_argument("--text-file", default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--voice", default=None)
    ap.add_argument("--speed", type=float, default=None)
    ap.add_argument("--pitch", type=float, default=None)
    ap.add_argument("--volume", type=float, default=None)
    ap.add_argument("--language", default="auto", choices=["auto", "ar", "en"])
    ap.add_argument("--sd-rate", type=sd_num, default=None)
    ap.add_argument("--sd-pitch", type=sd_num, default=None)
    ap.add_argument("--sd-volume", type=sd_num, default=None)
    ap.add_argument("--diacritizer", default=None, choices=["hybrid", "barq", "rawi"])
    ap.add_argument("--numbers-lang", default=None, choices=["ar", "en"])
    ap.add_argument("--voices", action="store_true")
    args = ap.parse_args()

    # $VOICE ممكن تيجي "default" أو فاضية من speech-dispatcher
    if isinstance(args.voice, str) and args.voice.strip().lower() in ("", "default", "none"):
        args.voice = None

    if args.voices:
        ensure_daemon()
        print(json.dumps(_send({"cmd": "voices"}), ensure_ascii=False, indent=2))
        return 0

    text = args.text
    if args.text_file:
        text = Path(args.text_file).read_text(encoding="utf-8")
    if not text:
        ap.error("محتاج --text أو --text-file")
    out = args.out or str(Path.cwd() / "khaled-out.wav")

    speed = args.speed if args.speed is not None else (
        sd_rate_to_speed(args.sd_rate) if args.sd_rate is not None else 1.0)
    volume = args.volume if args.volume is not None else (
        sd_volume_to_gain(args.sd_volume) if args.sd_volume is not None else 1.0)
    pitch = args.pitch if args.pitch is not None else (
        sd_pitch_to_shift(args.sd_pitch) if args.sd_pitch is not None else 0.0)

    # ---- إعدادات نافذة «إعدادات خالد للنطق» --------------
    cfg = load_config()
    speed = max(0.5, min(2.0, speed * float(cfg.get("speed", 1.0) or 1.0)))
    volume = max(0.001, min(4.0, volume * float(cfg.get("volume", 2.0))))
    language = args.language
    if language == "auto" and cfg.get("language") in ("ar", "en", "auto"):
        language = cfg["language"]

    # ---- مين اللي بيختار الصوت؟ ----------------------------------------
    # أي طلب جاي من speech-dispatcher (أوركا) بيتجاهل الصوت اللي جواه،
    # والصوت المحفوظ في النافذة هو اللي بيتكلم. النداء المباشر (khaled --voice ar5
    # أو زرار التجربة في النافذة) بيمشي بزي ما هو.
    from_sd = (args.sd_rate is not None or args.sd_pitch is not None
               or args.sd_volume is not None)
    voice = args.voice
    if from_sd:
        voice = cfg.get("voice_en") if language == "en" else cfg.get("voice_ar")
        if not voice:
            voice = args.voice
    elif voice and not str(voice).startswith("g:"):
        v = str(voice).strip()
        voice = _SD_TYPE_TO_ID.get(v.upper().replace(" ", ""), v)   # FEMALE1 -> ar1

    res = say(text, out, voice, speed, pitch, volume, language, args.diacritizer,
              args.numbers_lang)
    res["voice"] = voice
    if not res.get("ok"):
        print(res.get("error", "خطأ"), file=sys.stderr)
        return 1
    if res.get("notice"):
        _log_notice(res["notice"])
    print(json.dumps(res, ensure_ascii=False))
    return 0


def _log_notice(msg: str) -> None:
    """تنبيه مرة واحدة: على stderr وفي ملف سجل، من غير أي مفتاح."""
    print("تنبيه: " + msg, file=sys.stderr)
    try:
        log = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "khaled" / "notice.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(msg + "\n")
    except OSError:
        pass


if __name__ == "__main__":
    sys.exit(main())
