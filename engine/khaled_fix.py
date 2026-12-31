#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""khaled-fix — بيصلّح إعدادات «خالد للنطق» كلها في مرة واحدة.

بيعمل بالترتيب:
  ١) يشيل أي سطر LanguageDefaultModule من ملف speechd.conf (مع نسخة احتياطية).
  ٢) يخلي khaled هو المحرك الافتراضي (DefaultModule) — ده اللي بيصلّح الإنجليزي
     اللي كان بيطلع بصوت فصيح، مع إن اختيار فصيح من أوركا بيفضل شغال.
  ٣) يتأكد إن سطر AddModule "khaled" موجود مرة واحدة بس وبمسار صحيح.
  ٤) يصلّح voice_lock في إعدادات المحرك لو كان true (كان بيفرض صوت واحد).
  ٥) يعيد تشغيل سبيتش-دسباتشر.
  ٦) يختبر صوتين عربيين ويتأكد إنهم مختلفين فعلًا.

كل تعديل بياخد نسخة احتياطية قبل ما يحصل، والأمر بيشتغل كذا مرة من غير ضرر.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

DATA = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "khaled"
CONF_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "speech-dispatcher"
SPEECHD_CONF = CONF_DIR / "speechd.conf"
MODULE_CONF = CONF_DIR / "modules" / "khaled.conf"
USER_CFG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "khaled" / "config.json"

CHANGED = 0


def say(text: str = "") -> None:
    print(text, flush=True)


def backup(path: Path) -> None:
    try:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        shutil.copy2(path, path.with_name(path.name + ".bak-khaled-" + stamp))
    except OSError:
        pass


def sd_generic_path() -> str:
    for d in ("/usr/libexec/speech-dispatcher-modules",
              "/usr/lib/speech-dispatcher-modules",
              "/usr/local/libexec/speech-dispatcher-modules",
              "/usr/local/lib/speech-dispatcher-modules"):
        p = Path(d) / "sd_generic"
        if os.access(p, os.X_OK):
            return str(p)
    found = shutil.which("sd_generic")
    return found or ""


def fix_language_default_module() -> None:
    global CHANGED
    if not SPEECHD_CONF.is_file():
        return
    lines = SPEECHD_CONF.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    keep = [ln for ln in lines if not ln.lstrip().startswith("LanguageDefaultModule")]
    n = len(lines) - len(keep)
    if n:
        backup(SPEECHD_CONF)
        SPEECHD_CONF.write_text("".join(keep), encoding="utf-8")
        CHANGED += 1
        say(f"   ✓ شيلنا {n} سطر LanguageDefaultModule (كانوا بيربطوا اللغة بمحرك معيّن)")


def fix_default_module() -> None:
    global CHANGED
    if not SPEECHD_CONF.is_file():
        return
    lines = SPEECHD_CONF.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    out, old, seen = [], None, False
    for ln in lines:
        if ln.lstrip().startswith("DefaultModule"):
            if old is None:
                old = ln.split()[1] if len(ln.split()) > 1 else ""
            if not seen:
                out.append("DefaultModule khaled\n")
                seen = True
            continue
        out.append(ln)
    if not seen:
        out.append("\nDefaultModule khaled\n")
    text = "".join(out)
    if text != "".join(lines):
        backup(SPEECHD_CONF)
        SPEECHD_CONF.write_text(text, encoding="utf-8")
        CHANGED += 1
        if old and old != "khaled":
            say(f"   ✓ خليا khaled هو المحرك الافتراضي (كان: {old}) — ده اللي بيصلّح الإنجليزي")
        elif old:
            say("   ✓ شيلنا سطر DefaultModule مكرر (khaled هو الافتراضي)")
        else:
            say("   ✓ ضفنا DefaultModule khaled — ده اللي يصلّح الإنجليزي")


def fix_add_module() -> None:
    global CHANGED
    sd = sd_generic_path()
    if not sd:
        say("   ! مش لاقي sd_generic — سبيتش-دسباتشر مش مسطّب؟ (sudo apt install speech-dispatcher)")
        return
    want = f'AddModule "khaled" "{sd}" "{MODULE_CONF}"'
    if not SPEECHD_CONF.is_file():
        SPEECHD_CONF.parent.mkdir(parents=True, exist_ok=True)
        SPEECHD_CONF.write_text('Include "/etc/speech-dispatcher/speechd.conf"\n\n# خالد للنطق\n' + want + "\n",
                                encoding="utf-8")
        CHANGED += 1
        say("   ✓ عملنا ملف speechd.conf وضفنا سطر الوحدة")
        return
    lines = SPEECHD_CONF.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    out, seen = [], False
    for ln in lines:
        if ln.lstrip().startswith('AddModule "khaled"') or ln.lstrip().startswith('AddModule "khaled"'):
            if not seen:
                out.append(want + "\n")
                seen = True
            continue
        out.append(ln)
    if not seen:
        out.append("\n# خالد للنطق\n" + want + "\n")
    text = "".join(out)
    if text != "".join(lines):
        backup(SPEECHD_CONF)
        SPEECHD_CONF.write_text(text, encoding="utf-8")
        CHANGED += 1
        say("   ✓ ظبطنا سطر AddModule بتاع khaled (مرة واحدة، وبمسار sd_generic الصح)")


def fix_config() -> None:
    global CHANGED
    cfg = {}
    if USER_CFG.is_file():
        try:
            cfg = json.loads(USER_CFG.read_text(encoding="utf-8"))
        except Exception:
            cfg = {}
    touched = False
    if cfg.get("voice_lock") is True:
        cfg["voice_lock"] = False
        touched = True
    # قيم خارجة عن المعقول بترجّع الافتراضي
    try:
        sp = float(cfg.get("speed", 1.0))
        if not (0.5 <= sp <= 2.0):
            cfg["speed"], touched = 1.0, True
    except Exception:
        cfg["speed"], touched = 1.0, True
    try:
        vol = float(cfg.get("volume", 1.0))
        if not (0.0 <= vol <= 2.0):
            cfg["volume"], touched = 1.0, True
    except Exception:
        cfg["volume"], touched = 1.0, True
    if touched:
        USER_CFG.parent.mkdir(parents=True, exist_ok=True)
        if USER_CFG.is_file():
            backup(USER_CFG)
        tmp = USER_CFG.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(USER_CFG)
        CHANGED += 1
        say("   ✓ أوركا بقت تتحكم في الصوت (كان voice_lock مفعّل، فبيفرض صوت واحد)")


def restart_server() -> None:
    subprocess.run(["pkill", "-u", str(os.getuid()), "-x", "speech-dispatcher"],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.5)
    if shutil.which("systemctl"):
        r = subprocess.run(["systemctl", "--user", "restart", "speech-dispatcher"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if r.returncode == 0:
            say("   ✓ أعدنا تشغيل سبيتش-دسباتشر")
            return
    sd = shutil.which("speech-dispatcher")
    if sd:
        subprocess.Popen([sd], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
        say("   ✓ شغّلنا سبيتش-دسباتشر من جديد")
    else:
        say("   ! مش لاقي speech-dispatcher — سطّبه: sudo apt install speech-dispatcher")


def verify_voices() -> None:
    client = DATA / "engine" / "client.py"
    if not client.is_file():
        return
    out = Path(tempfile.gettempdir())
    res = {}
    for vid in ("ar1", "ar2"):
        wav = out / f"khaled-fix-{vid}.wav"
        r = subprocess.run([sys.executable, str(client), "--text", "اختبار الصوت",
                            "--voice", vid, "--out", str(wav)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if r.returncode == 0 and wav.is_file():
            res[vid] = wav.stat().st_size
    if len(res) == 2:
        if res["ar1"] != res["ar2"]:
            say("   ✓ الصوتين ar1 وar2 مختلفين فعلًا — اختيار الصوت في أوركا شغال")
        else:
            say("   ! الصوتين لسه زي بعض — شغّل khaled-fix تاني، ولو فضلت المشكلة ابعت الرسالة دي")
    else:
        say("   ! الاختبار ماشتغلش — جرّب: khaled --text \"تجربة\" --out /tmp/t.wav")


def main() -> int:
    say("خالد للنطق — إصلاح الإعدادات")
    if not DATA.is_dir():
        say("   ! المحرك مش مسطّب. سطّب الحزمة الأول: bash install.sh")
        return 1
    if not MODULE_CONF.is_file():
        say("   ! ملف موديول khaled.conf مش موجود — أعد تسطيب الحزمة")
    fix_language_default_module()
    fix_default_module()
    fix_add_module()
    fix_config()
    restart_server()
    verify_voices()
    if CHANGED:
        say("تم الإصلاح. جرّب دلوقتي من أوركا: غيّر الصوت، وجرّب جملة إنجليزي.")
    else:
        say("كل حاجة كانت مضبوطة أصلًا. لو المشكلة لسه، ابعت الرسالة اللي فوق.")
    say("لو عايز تظبط الصوت والسرعة: khaled-settings")
    return 0


if __name__ == "__main__":
    sys.exit(main())
