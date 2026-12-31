#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""يسمّع كل أصوات محرك خالد ورا بعض: التمانية العربية + كريم + ميرو.

كل صوت بيقول اسمه ورقمه، وبين كل صوت والتاني وقفة قصيرة.

الاستخدام:
    khaled-demo-voices              # يسمّعهم كلهم
    khaled-demo-voices --out /tmp/x.wav   # يحفظ الملف بدل ما يشغّله
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import numpy as np  # noqa: E402

import khaled_engine as eng  # noqa: E402

ORDINALS = ["واحد", "اثنان", "ثلاثة", "أربعة", "خمسة", "ستة", "سبعة", "ثمانية"]
EXTRA = {"kareem": "أنا كريم، صوت جديد من بايبر.",
         "miro": "أنا ميرو، صوت جديد من فونيكس."}


def build_text(vid: str) -> str:
    if vid.startswith("ar"):
        n = int(vid[2:]) if vid[2:].isdigit() else 1
        word = ORDINALS[n - 1] if 1 <= n <= len(ORDINALS) else str(n)
        return f"أنا الصوت رقم {word}. هذا اختبار لمحرك خالد."
    return EXTRA.get(vid, "هذا اختبار.")


def play(path: str) -> bool:
    for name in ("paplay", "pw-play", "aplay", "ffplay"):
        exe = shutil.which(name)
        if not exe:
            continue
        cmd = [exe, path]
        if name == "aplay":
            cmd = [exe, "-q", path]
        elif name == "ffplay":
            cmd = [exe, "-nodisp", "-autoexit", "-loglevel", "quiet", path]
        try:
            if subprocess.run(cmd).returncode == 0:
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None, help="مسار ملف wav بدل التشغيل المباشر")
    ap.add_argument("--pause", type=float, default=0.7, help="الوقفة بين الأصوات بالثواني")
    args = ap.parse_args()

    voices = [v["id"] for v in eng.voice_list()["ar"]]
    if not voices:
        print("مفيش أصوات متاحة.", file=sys.stderr)
        return 1
    print("هيتم سماع الأصوات دي: " + "، ".join(voices), flush=True)

    gap = np.zeros(int(eng.SR * args.pause), dtype=np.float32)
    parts = []
    for vid in voices:
        text = build_text(vid)
        try:
            audio = eng.synthesize(text, vid, 1.0, language="ar")
        except Exception as exc:  # noqa: BLE001
            print(f"  {vid}: فشل — {exc}", flush=True)
            continue
        if len(audio) == 0:
            print(f"  {vid}: مفيش صوت", flush=True)
            continue
        print(f"  {vid}: {len(audio)/eng.SR:.2f} ثانية — «{text}»", flush=True)
        parts.append(audio)
        parts.append(gap)

    if not parts:
        print("مفيش أي صوت اتولّد.", file=sys.stderr)
        return 1
    all_audio = np.concatenate(parts[:-1])
    out = args.out or str(Path(tempfile.gettempdir()) / "khaled-demo-voices.wav")
    eng.write_wav(out, all_audio)
    print(f"الملف: {out} — {len(all_audio)/eng.SR:.1f} ثانية", flush=True)

    if args.out:
        return 0
    if play(out):
        print("تم التشغيل.", flush=True)
        return 0
    print("مفيش مشغّل صوت. الملف محفوظ في: " + out, file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
