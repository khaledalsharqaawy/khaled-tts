#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""إعدادات خالد للنطق — نافذة GTK3 على شكل أقسام رأسية (من غير تبويبات).

الفكرة: المستخدم بيمشي على الأقسام بـTab وShift+Tab، والأسهم فوق/تحت
بتغيّر قيمة القسم اللي عليه التركيز. أوركا بتقرا اسم القسم وقيمته الحالية
مع كل تغيير، لأن كل عنصر اسمه الوصولي فيه القيمة الحالية.

الأقسام بالترتيب:
  ١) اللغة           عربي / إنجليزي / تلقائي
  ٢) الصوت العربي    ar1..ar8 + كريم (ar9) وميرو (ar10) + زرار تجربة
  ٣) الصوت الإنجليزي أمير / ليلى + زرار تجربة
  ٤) السرعة          ٥٠٪ .. ٢٠٠٪
  ٥) مستوى الصوت     ٠٪ .. ٢٠٠٪
  ٦) مين يتحكم في الصوت: أوركا / إعدادات النافذة
  ٧) حفظ الإعدادات
  ٨) تجربة الإعدادات الحالية

الإعدادات بتتحفظ في ~/.config/khaled/config.json — نفس الملف اللي المحرك
(engine/client.py) بيقرأ منه.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Atk", "1.0")
from gi.repository import Atk, Gdk, GLib, Gtk  # noqa: E402

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE / "engine"))

ENGINE_ERROR = ""
try:
    import khaled_engine as eng  # noqa: E402
    import client as cli  # noqa: E402
except Exception as exc:  # noqa: BLE001
    eng = None
    cli = None
    ENGINE_ERROR = str(exc)

VOICE_SAMPLES = {
    "ar": ("أهلا بيك. أنا خالد، صوتك العربي الجديد. "
           "عندك 3 رسايل جديدة، والساعة 9 وربع الصبح. "
           "جرّب تغيّر الصوت واسمع الفرق."),
    "en": ("Hello. This is Khaled, your new English voice. "
           "You have 3 new messages, and it is 9:15 in the morning. "
           "Change the voice and listen to the difference."),
}

CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "khaled" / "config.json"
SAVE_LOG = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "khaled" / "save.log"

DEFAULTS = {
    "language": "auto",
    "voice_ar": "ar1",
    "voice_en": "en1",
    "speed": 1.0,
    "volume": 2.0,
    "numbers_lang": "ar",
    "diacritizer": "hybrid",   # تلقائي: برق + راوي (زي ١.٩.٩)
}

# ---------------------------------------------------------------------------
# النسبة المئوية <-> القيمة اللي المحرك بيفهمها
# ١٠٠ في السرعة = ١.٠   و   ١٠٠ في الجهارة = ٢.٠ (المستوى العادي، وسقف صلب ٠.٩٥)
# ---------------------------------------------------------------------------
SPEED_MIN, SPEED_MAX = 0.5, 2.0
VOLUME_MIN, VOLUME_MAX = 0.0, 4.0     # القيمة اللي المحرك بيفهمها
VOLUME_BASE = 2.0                     # ١٠٠% = ٢.٠ (المستوى العادي)


def _num(x, default):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def percent_from_speed(speed) -> int:
    v = max(SPEED_MIN, min(SPEED_MAX, _num(speed, 1.0)))
    return int(round(v * 100))


def speed_from_percent(pct) -> float:
    v = max(SPEED_MIN, min(SPEED_MAX, _num(pct, 100.0) / 100.0))
    return round(v, 2)


def percent_from_volume(vol) -> int:
    v = max(VOLUME_MIN, min(VOLUME_MAX, _num(vol, VOLUME_BASE)))
    return int(round(v / VOLUME_BASE * 100))


def volume_from_percent(pct) -> float:
    p = max(0.0, min(200.0, _num(pct, 100.0)))
    return round(p / 100.0 * VOLUME_BASE, 3)


def config_from_choices(base: dict, language: str, voice_ar: str, voice_en: str,
                        speed_pct, volume_pct, diacritizer: str,
                        numbers_lang: str) -> dict:
    """بيبني الإعدادات اللي بتتكتب على القرص. نفس الدالة اللي «حفظ» بيستخدمها."""
    cfg = dict(base or {})
    cfg["language"] = language
    cfg["voice_ar"] = voice_ar or "ar1"
    cfg["voice_en"] = voice_en or "en1"
    cfg["speed"] = speed_from_percent(speed_pct)
    cfg["volume"] = volume_from_percent(volume_pct)
    cfg["diacritizer"] = diacritizer
    cfg["numbers_lang"] = numbers_lang
    cfg.pop("voice_lock", None)      # مفيش قفل صوت خلاص
    cfg.pop("player", None)
    return cfg


LANGUAGES = [
    ("ar", "عربي"),
    ("en", "إنجليزي"),
    ("auto", "تلقائي (عربي وإنجليزي مع بعض)"),
]

DIACRITIZERS = [
    ("hybrid", "تلقائي (برق + راوي)"),
    ("rawi", "راوي"),
    ("barq", "برق"),
]

NUMBER_LANGS = [
    ("ar", "عربي"),
    ("en", "إنجليزي"),
]

SAMPLES = {
    "ar": "هذا اختبار لصوت خالد للنطق. عندك ٣ رسائل جديدة، والساعة ١٢:٣٠.",
    "en": "This is a test of the Khaled speech engine. You have 3 new messages at 12:30.",
    "auto": "هذا اختبار لصوت خالد للنطق. This is an English sentence in the same test.",
}

VOICE_DIACRITIZERS = [
    ("hybrid", "تلقائي (برق + راوي)"),
    ("rawi", "راوي"),
    ("barq", "برق"),
]

NUMBER_LANGS = [
    ("ar", "عربي"),
    ("en", "إنجليزي"),
]

SAMPLES = {
    "ar": "أهلاً بيك، أنا الصوت المختار من خالد للنطق.",
    "en": "Hello, this is the selected Khaled voice.",
}

STATUS_IDLE = "جاهز. Tab بين الأقسام، والأسهم تغيّر القيمة."


# ---------------------------------------------------------------------------
# الإعدادات
# ---------------------------------------------------------------------------
def load_config() -> dict:
    cfg = dict(DEFAULTS)
    try:
        data = json.loads(CONFIG.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            cfg.update(data)
    except Exception:
        pass
    return cfg


def log_save(msg: str) -> None:
    """كل محاولة حفظ بتتسجل — عشان لو فشلت نعرف السبب بالحرف."""
    try:
        SAVE_LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(SAVE_LOG, "a", encoding="utf-8") as fh:
            fh.write(time.strftime("%Y-%m-%d %H:%M:%S") + "  " + msg + "\n")
    except Exception:
        pass


def save_config(cfg: dict) -> tuple[bool, str]:
    """حفظ ذري: ملف مؤقت في نفس المجلد ثم os.replace. يرجّع (نجح؟، رسالة الخطأ)."""
    tmp = None
    try:
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        tmp = CONFIG.with_name(CONFIG.name + ".tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, CONFIG)
        log_save("OK   path=" + str(CONFIG))
        return True, ""
    except Exception as exc:  # noqa: BLE001
        msg = f"{type(exc).__name__}: {exc}"
        log_save("FAIL path=" + str(CONFIG) + "  " + msg)
        try:
            if tmp is not None and tmp.exists():
                tmp.unlink()
        except Exception:
            pass
        return False, msg


def voice_choices(lang: str):
    """[(id, نص العرض)] لأصوات لغة معيّنة، مع الاحتياط لو المحرك مش متاح."""
    fallback = {
        "ar": [(f"ar{i}", f"ar{i} — صوت {i}") for i in range(1, 9)]
              + [("ar9", "ar9 — كريم (ذكر)"), ("ar10", "ar10 — ميرو (ذكر)")],
        "en": [("en1", "en1 — أمير (ذكر)"), ("en2", "en2 — ليلى (أنثى)")],
    }
    if eng is None:
        return fallback.get(lang, [])
    try:
        items = eng.voice_list()[lang]
        out = [(it["id"], f"{it['id']} — {it['label']}") for it in items]
    except Exception:
        out = []
    # قسم مينفعش يفضل فاضي: لو مفيش صوت متاح نعرض الاحتياطي
    return out or fallback.get(lang, [])


def play(path: str) -> str | None:
    """يشغّل ملف صوت. يرجّع رسالة خطأ أو None لو اشتغل."""
    last = None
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
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return None
        except Exception as exc:  # noqa: BLE001
            last = f"تعذر التشغيل بـ {name}: {exc}"
    return last or "مفيش مشغّل صوت متاح (paplay أو pw-play أو aplay أو ffplay)."


class Cycler(Gtk.Button):
    """عنصر قسم بيلف على قيم. زرار عادي عشان ماياكلش الأسهم زي الكومبو."""

    def __init__(self, values, current=None):
        super().__init__()
        self.values = list(values)
        self.index = 0
        self.set_relief(Gtk.ReliefStyle.NORMAL)
        self.set_can_focus(True)
        self.connect("clicked", lambda *_: self.step(1))
        if current is not None:
            self.set_value(current)
        else:
            self._sync()

    def _sync(self) -> None:
        if self.values:
            self.set_label(self.values[self.index][1])

    def value(self) -> str:
        return self.values[self.index][0] if self.values else ""

    def text(self) -> str:
        return self.values[self.index][1] if self.values else ""

    def set_value(self, vid: str) -> bool:
        for i, (v, _t) in enumerate(self.values):
            if v == vid:
                self.index = i
                self._sync()
                return True
        self.index = 0
        self._sync()
        return False

    def step(self, n: int) -> None:
        if self.values:
            self.index = (self.index + n) % len(self.values)
            self._sync()


# ---------------------------------------------------------------------------
# النافذة
# ---------------------------------------------------------------------------
class SettingsWindow(Gtk.Window):
    def __init__(self):
        super().__init__(title="إعدادات خالد للنطق")
        self.set_default_size(660, 880)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_icon_name("audio-x-generic")
        self.cfg = load_config()
        self._busy = False

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        outer.set_border_width(10)
        # تمرير: لو الشاشة أصغر من المحتوى، كل حاجة تفضل متاحة بالكيبورد
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.add(outer)
        self.add(sw)

        head = Gtk.Label(xalign=0)
        head.set_markup("<b>إعدادات خالد للنطق</b>")
        head.set_can_focus(True)
        head.get_accessible().set_name("إعدادات خالد للنطق")
        outer.pack_start(head, False, False, 0)

        hint = Gtk.Label(label="الأرقام ١..٩ بتنقلك على الأقسام على طول، وفوق وتحت "
                               "بيغيّروا القيمة، والمسافة بتجرّب الصوت من أي مكان. "
                               "Enter بيحفظ ويقفل، وEsc بيقفل من غير حفظ.",
                         xalign=0)
        hint.set_line_wrap(True)
        hint.set_max_width_chars(60)
        outer.pack_start(hint, False, False, 0)

        outer.pack_start(Gtk.Separator(), False, False, 4)

        # ---- الترتيب النهائي المتفق عليه: ١..٩ ----
        # ١ اللغة، ٢ العربي، ٣ الإنجليزي، ٤ السرعة، ٥ مستوى الصوت،
        # ٦ تجربة العربي، ٧ تجربة الإنجليزي، ٨ التشكيل، ٩ لغة الأرقام.

        # ١) اللغة
        self.cyc_lang = Cycler(LANGUAGES)
        self._section(outer, "اللغة", self.cyc_lang,
                      "لغة النطق", "الأسهم تغيّر اللغة: عربي، إنجليزي، أو تلقائي.")

        # ٢) الصوت العربي
        self.cyc_ar = Cycler(voice_choices("ar"))
        self._section(outer, "الصوت العربي", self.cyc_ar,
                      "الصوت العربي", "الأصوات العربية المتاحة كلها.")

        # ٣) الصوت الإنجليزي
        self.cyc_en = Cycler(voice_choices("en"))
        self._section(outer, "الصوت الإنجليزي", self.cyc_en,
                      "الصوت الإنجليزي", "الصوتين الإنجليزي: أمير (ذكر) وليلى (أنثى).")

        # ٤) السرعة
        self.scale_speed = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 50, 200, 5)
        self.scale_speed.set_draw_value(True)
        self.scale_speed.set_value_pos(Gtk.PositionType.RIGHT)
        self.scale_speed.set_hexpand(True)
        self.scale_speed.connect("value-changed", self._on_any_change)
        self._section(outer, "السرعة", self.scale_speed,
                      "السرعة", "من ٥٠ لـ٢٠٠ بالمئة. ١٠٠ هي السرعة العادية.")

        # ٥) مستوى الصوت
        self.scale_volume = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 200, 5)
        self.scale_volume.set_draw_value(True)
        self.scale_volume.set_value_pos(Gtk.PositionType.RIGHT)
        self.scale_volume.set_hexpand(True)
        self.scale_volume.connect("value-changed", self._on_any_change)
        self._section(outer, "مستوى الصوت", self.scale_volume,
                      "مستوى الصوت", "من ٠ لـ٢٠٠ بالمئة. ١٠٠ هو المستوى العادي.")

        # ٦) تجربة الصوت العربي
        self.btn_test_ar = Gtk.Button(label="تجربة الصوت العربي")
        self.btn_test_ar.connect("clicked", lambda *_: self.on_test_voice("ar"))
        self._section(outer, "تجربة الصوت العربي", self.btn_test_ar,
                      "تجربة الصوت العربي", "بيسمّعك الصوت العربي المختار دلوقتي.")

        # ٧) تجربة الصوت الإنجليزي
        self.btn_test_en = Gtk.Button(label="تجربة الصوت الإنجليزي")
        self.btn_test_en.connect("clicked", lambda *_: self.on_test_voice("en"))
        self._section(outer, "تجربة الصوت الإنجليزي", self.btn_test_en,
                      "تجربة الصوت الإنجليزي", "بيسمّعك الصوت الإنجليزي المختار دلوقتي.")

        # ٨) التشكيل
        self.cyc_diac = Cycler(DIACRITIZERS)
        self._section(outer, "التشكيل", self.cyc_diac, "التشكيل",
                      "شكل النص قبل النطق: راوي، برق، أو بدون تشكيل.")

        # ٩) لغة الأرقام
        self.cyc_num = Cycler(NUMBER_LANGS)
        self._section(outer, "لغة الأرقام", self.cyc_num, "لغة الأرقام",
                      "الأرقام تتقرا عربي (خمسة عشر) أو إنجليزي (fifteen).")

        outer.pack_start(Gtk.Separator(), False, False, 6)

        # ---- الأزرار: حفظ وإغلاق (مش من الأقسام المرقّمة) ----
        self.btn_save = self._button(outer, "حفظ الإعدادات", "حفظ الإعدادات",
                                     self.on_save)
        self.btn_save.set_can_default(True)
        self.btn_save.get_style_context().add_class("suggested-action")
        self.set_default(self.btn_save)

        self.btn_close = self._button(outer, "إغلاق", "إغلاق", lambda *_: self.destroy())

        self.alert = Gtk.Label(label="", xalign=0)
        try:
            self.alert.get_accessible().set_role(Atk.Role.ALERT)
        except Exception:
            pass
        outer.pack_start(self.alert, False, False, 0)

        self.status = Gtk.Label(label=STATUS_IDLE, xalign=0, wrap=True)
        self.status.set_can_focus(True)
        self.status.get_accessible().set_description("آخر رسالة من نافذة الإعدادات")
        outer.pack_start(self.status, False, False, 0)

        # اختصارات
        accel = Gtk.AccelGroup()
        self.add_accel_group(accel)
        accel.connect(Gdk.KEY_s, Gdk.ModifierType.CONTROL_MASK, Gtk.AccelFlags.VISIBLE,
                      lambda *_: self.on_save())

        # ---- الأقسام بالترتيب النهائي (رقم القسم = ترتيبه) ----
        self.sections = [
            ("اللغة", [self.cyc_lang]),
            ("الصوت العربي", [self.cyc_ar]),
            ("الصوت الإنجليزي", [self.cyc_en]),
            ("السرعة", [self.scale_speed]),
            ("مستوى الصوت", [self.scale_volume]),
            ("تجربة الصوت العربي", [self.btn_test_ar]),
            ("تجربة الصوت الإنجليزي", [self.btn_test_en]),
            ("التشكيل", [self.cyc_diac]),
            ("لغة الأرقام", [self.cyc_num]),
        ]
        self.buttons = [self.btn_save, self.btn_close]

        self.connect("destroy", Gtk.main_quit)
        self.connect("key-press-event", self.on_key)

        self._load_into_widgets()
        GLib.idle_add(self._start_focus)
        if ENGINE_ERROR:
            self.set_status("تحذير: المحرك مش متاح للحظة (" + ENGINE_ERROR[:100]
                            + "). الحفظ شغال، والتجربة لأ.")

    # -- عناصر -----------------------------------------------------------
    def _section(self, box: Gtk.Box, title: str, widget: Gtk.Widget,
                 acc_name: str, description: str = "") -> Gtk.Widget:
        """قسم: عنوان ظاهر + العنصر بتاعه، والاتنين مربوطين بالاسم الوصولي."""
        lbl = Gtk.Label(label=title, xalign=0)
        lbl.set_use_markup(True)
        lbl.set_markup(f"<b>{title}</b>")
        lbl.set_mnemonic_widget(widget)
        widget.get_accessible().set_name(acc_name)
        if description:
            widget.get_accessible().set_description(description)
        box.pack_start(lbl, False, False, 4)
        box.pack_start(widget, False, False, 0)
        return widget

    def _button(self, box: Gtk.Box, label: str, acc_name: str, cb) -> Gtk.Button:
        btn = Gtk.Button(label=label)
        btn.get_accessible().set_name(acc_name)
        btn.connect("clicked", cb)
        box.pack_start(btn, False, False, 2)
        return btn

    # -- تحميل / قراءة القيم ----------------------------------------------
    def _load_into_widgets(self) -> None:
        lang = str(self.cfg.get("language", "auto"))
        if not self.cyc_lang.set_value(lang):
            self.cyc_lang.set_value("auto")

        for combo, key, lang_key in ((self.cyc_ar, "voice_ar", "ar"),
                                     (self.cyc_en, "voice_en", "en")):
            wanted = str(self.cfg.get(key, DEFAULTS[key]))
            combo.set_value(wanted)

        self.cyc_diac.set_value(str(self.cfg.get("diacritizer", "hybrid")))
        self.cyc_num.set_value(str(self.cfg.get("numbers_lang", "ar")))
        try:
            self.scale_speed.set_value(percent_from_speed(self.cfg.get("speed", 1.0)))
        except Exception:
            self.scale_speed.set_value(100)
        try:
            self.scale_volume.set_value(percent_from_volume(self.cfg.get("volume", VOLUME_BASE)))
        except Exception:
            self.scale_volume.set_value(100)
        self._refresh_accessible()

    def _refresh_accessible(self) -> None:
        """يخلي اسم كل قسم فيه قيمته الحالية، فأوركا تقراها مع كل تغيير."""
        try:
            self.cyc_lang.get_accessible().set_name(
                "لغة النطق: " + (self.cyc_lang.text() or ""))
            self.cyc_ar.get_accessible().set_name(
                "الصوت العربي: " + (self.cyc_ar.text() or ""))
            self.cyc_en.get_accessible().set_name(
                "الصوت الإنجليزي: " + (self.cyc_en.text() or ""))
            self.cyc_diac.get_accessible().set_name(
                "التشكيل: " + (self.cyc_diac.text() or ""))
            self.cyc_num.get_accessible().set_name(
                "لغة الأرقام: " + (self.cyc_num.text() or ""))
            self.scale_speed.get_accessible().set_name(
                "السرعة: " + str(int(self.scale_speed.get_value())) + " بالمئة")
            self.scale_volume.get_accessible().set_name(
                "مستوى الصوت: " + str(int(self.scale_volume.get_value())) + " بالمئة")
        except Exception:
            pass

    def _on_any_change(self, *_):
        self._refresh_accessible()

    # -- القيم ------------------------------------------------------------
    def current_language(self) -> str:
        return self.cyc_lang.value() or "auto"

    def current_voice(self, lang: str | None = None) -> str:
        lang = lang or self.current_language()
        if lang == "en":
            return self.cyc_en.value() or "en1"
        return self.cyc_ar.value() or "ar1"

    def current_speed(self) -> float:
        return speed_from_percent(self.scale_speed.get_value())

    def current_volume(self) -> float:
        return volume_from_percent(self.scale_volume.get_value())

    # -- الحالة -----------------------------------------------------------
    def set_status(self, text: str) -> None:
        self.status.set_text(text)

    def say_now(self, text: str) -> None:
        """إعلان فوري لأوركا (عنصر ALERT) — بيتنطق أول ما القيمة تتغير."""
        self.set_status(text)
        try:
            self.alert.get_accessible().set_name(text)
        except Exception:
            pass

    def announce(self, text: str) -> None:
        """إعلان من غير ما نلمس التركيز (عشان الأسهم تفضل شغالة على القسم)."""
        self.set_status(text)
        try:
            self.alert.get_accessible().set_name(text)
        except Exception:  # noqa: BLE001
            pass

    # -- الأفعال ----------------------------------------------------------
    def _speak_after_close(self, text: str) -> bool:
        """يعلن الحفظ بعد ما النافذة تقفل — الكلام مايتقطعش مع الإغلاق."""
        exe = shutil.which("spd-say")
        if not exe:
            return False
        try:
            subprocess.Popen([exe, text], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
            return True
        except Exception:  # noqa: BLE001
            return False

    def _close_after_save(self) -> bool:
        self.destroy()
        return False

    def on_save(self, *_args, close_after: bool = False):
        cfg = config_from_choices(
            load_config(), self.current_language(),
            self.cyc_ar.value(), self.cyc_en.value(),
            self.scale_speed.get_value(), self.scale_volume.get_value(),
            self.cyc_diac.value(), self.cyc_num.value())
        ok, err = save_config(cfg)
        if not ok:
            self.announce("الحفظ فشل. " + err + " — الملف: " + str(CONFIG)
                          + ". التفاصيل في " + str(SAVE_LOG))
            return
        back = load_config()          # نقرا من القرص، مش من الذاكرة
        diffs = []
        if str(back.get("voice_ar")) != cfg["voice_ar"]:
            diffs.append("الصوت العربي")
        if str(back.get("voice_en")) != cfg["voice_en"]:
            diffs.append("الصوت الإنجليزي")
        if str(back.get("language")) != cfg["language"]:
            diffs.append("اللغة")
        if str(back.get("diacritizer")) != cfg["diacritizer"]:
            diffs.append("التشكيل")
        if str(back.get("numbers_lang")) != cfg["numbers_lang"]:
            diffs.append("لغة الأرقام")
        if diffs:
            log_save("MISMATCH " + ", ".join(diffs))
            self.cfg = back
            self._load_into_widgets()     # نعرض اللي على القرص فعلًا
            self.announce("الملف اتكتب بس القيم مش مطابقة في: " + "، ".join(diffs)
                          + ". عرضت اللي على القرص. لو تكرر شغّل khaled-fix.")
            return
        self.cfg = back
        self._load_into_widgets()         # النافذة تعرض اللي على القرص
        msg = ("تم الحفظ. الصوت العربي " + self.cyc_ar.text()
               + "، والإنجليزي " + self.cyc_en.text()
               + "، والسرعة " + str(round(cfg["speed"] * 100))
               + " بالمئة، والتشكيل " + self.cyc_diac.text() + ".")
        if self._speak_after_close(msg):
            # التأكيد بيتنطق بره النافذة، فمش بيتقطع لو قفلنا
            if close_after:
                self.destroy()
            return
        if close_after:
            GLib.timeout_add(1800, self._close_after_save)   # بديل لو مفيش spd-say
        self.announce(msg)

    def _speak(self, text: str, voice: str, lang: str, done_msg: str) -> None:
        if self._busy:
            return
        if cli is None:
            self.announce("التجربة مش متاحة: المحرك مش متحمّل. " + ENGINE_ERROR[:100])
            return
        speed = self.current_speed()
        volume = self.current_volume()
        self._focus_before_test = self.get_focus()
        self._busy = True
        for b in (self.btn_test_ar, self.btn_test_en):
            b.set_sensitive(False)
        self.set_status("بجهّز الصوت " + voice + "…")

        def work():
            try:
                out = Path(tempfile.gettempdir()) / ("khaled-voice-" + voice + ".wav")
                res = cli.say(text, str(out), voice=voice, speed=speed,
                              volume=volume, language=lang)
                if not res.get("ok"):
                    GLib.idle_add(self._done, "فشل توليد الصوت: " + str(res.get("error"))[:160])
                    return
                err = play(str(out))
                GLib.idle_add(self._done, ("اتولّد الصوت بس " + err) if err else done_msg)
            except Exception as exc:  # noqa: BLE001
                GLib.idle_add(self._done, "خطأ في التجربة: " + str(exc)[:160])

        threading.Thread(target=work, daemon=True).start()

    def on_test_voice(self, lang: str):
        voice = self.current_voice(lang)
        label = (self.cyc_en.text() if lang == "en" else self.cyc_ar.text()) or voice
        label = label.split("—")[-1].strip() or label
        self._speak(VOICE_SAMPLES.get(lang, VOICE_SAMPLES["ar"]), voice, lang,
                    "ده " + label + ". لو مش عاجبك غيّر القسم اللي فوق وجرّب تاني.")

    def _done(self, msg: str) -> bool:
        self._busy = False
        for b in (self.btn_test_ar, self.btn_test_en):
            b.set_sensitive(True)
        self.say_now(msg)
        back = getattr(self, "_focus_before_test", None)
        if back is not None:
            try:
                back.grab_focus()
            except Exception:  # noqa: BLE001
                pass
        return False

    def _apply_focus(self, widget, name: str = "") -> bool:
        try:
            self.alert.get_accessible().set_name("")   # منمسحش نص قديم يتقرا غلط
        except Exception:
            pass
        self.set_focus(widget)
        widget.grab_focus()
        return False

    def _start_focus(self) -> bool:
        self._focus_section(0)
        return False

    # -- التنقّل: الأسهم فوق/تحت بين الأقسام، والتاب جوه القسم -------------
    def _popup_open(self) -> bool:
        return False        # مفيش قوايم منسدلة، فمفيش حاجة بتاكل الأسهم

    def _section_of(self, widget):
        for i, (_name, widgets) in enumerate(self.sections):
            if widget in widgets:
                return i
        return None

    def _resolve(self, widget):
        """بيرجع (رقم القسم، عنصر القسم) — بيدوّر في الآباء كمان، لأن
        التركيز جوه GtkComboBox بيروح على زراره الداخلي مش على الكومبو نفسه."""
        w = widget
        while w is not None:
            idx = self._section_of(w)
            if idx is not None:
                return idx, w
            w = w.get_parent()
        return None, None

    def _focus_section(self, index: int) -> None:
        index = max(0, min(len(self.sections) - 1, index))
        _name, widgets = self.sections[index]
        # تركيز بس — مفيش أي شغل تقيل هنا (ده اللي كان بيهنّج مع التاب)
        GLib.idle_add(self._apply_focus, widgets[0], _name)

    def _move_section(self, step: int) -> None:
        cur, _w = self._resolve(self.get_focus())
        if cur is None:
            self._focus_section(0)
        else:
            self._focus_section(cur + step)

    def _move_in_section(self, step: int) -> None:
        cur, curw = self._resolve(self.get_focus())
        if cur is None:
            self._focus_section(0)
            return
        _name, widgets = self.sections[cur]
        if len(widgets) < 2:
            return                      # القسم فيه عنصر واحد بس
        try:
            i = widgets.index(curw)
        except ValueError:
            i = 0
        target = widgets[(i + step) % len(widgets)]
        GLib.idle_add(self._apply_focus, target, _name)

    def _nudge(self, step: int) -> None:
        """فوق/تحت أو مسافة: تغيير قيمة القسم الحالي."""
        idx, f = self._resolve(self.get_focus())
        if idx is not None and not isinstance(f, (Gtk.Range, Cycler)):
            f = self.sections[idx][1][0]      # زرار؟ نغيّر قيمة القسم نفسه
            self._apply_focus(f)
        if isinstance(f, Cycler):
            f.step(step)
            self._refresh_accessible()
            n_all = len(f.values)
            pos = f.index + 1 if n_all else 0
            if idx in (1, 2):        # أقسام الأصوات
                short = (f.text().split("—")[-1].strip() or f.text())
                self.say_now(short + ("، " + str(pos) + " من " + str(n_all)
                                      if n_all else ""))
            else:
                self.say_now(f.text() + ("، " + str(pos) + " من " + str(n_all)
                                         if n_all else ""))
        elif isinstance(f, Gtk.Range):
            inc = f.get_adjustment().get_step_increment() or 1
            f.set_value(f.get_value() + step * inc)
            self._refresh_accessible()
            self.say_now(str(int(f.get_value())) + " بالمئة")

    def on_key(self, _widget, event):
        key = event.keyval
        if key == Gdk.KEY_Escape:
            self.destroy()
            return True
        # إنتر = يحفظ ويقفل النافذة، من أي مكان
        if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self.on_save(close_after=True)
            return True
        if self._popup_open():
            return False                # القايمة المفتوحة بتتصرف لوحدها
        if key in (Gdk.KEY_Up, Gdk.KEY_Down):
            # جوه القسم: فوق/تحت بيغيّروا القيمة
            self._nudge(-1 if key == Gdk.KEY_Up else 1)
            return True
        # الأرقام ١..٩ = أقسام بالترتيب، على طول من غير تنقّل
        digits = {}
        for i in range(1, 10):
            digits[getattr(Gdk, f"KEY_{i}")] = i
            digits[getattr(Gdk, f"KEY_KP_{i}")] = i
        if key in digits:
            self._focus_section(digits[key] - 1)
            return True
        if key in (Gdk.KEY_Left, Gdk.KEY_Right):
            # في RTL: شمال = القسم اللي بعده، يمين = اللي قبله
            self._move_section(1 if key == Gdk.KEY_Left else -1)
            return True
        if key in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
            back = (key == Gdk.KEY_ISO_Left_Tab
                    or bool(event.state & Gdk.ModifierType.SHIFT_MASK))
            self._move_in_section(-1 if back else 1)
            return True
        if key == Gdk.KEY_space:
            # المسافة = تجربة الصوت من أي مكان (مش بتغيّر أي قيمة)
            idx, _f = self._resolve(self.get_focus())
            if idx in (2, 6):        # قسم الإنجليزي أو تجربة الإنجليزي
                self.on_test_voice("en")
            else:
                self.on_test_voice("ar")
            return True
        return False


def main() -> int:
    GLib.set_prgname("khaled-settings")
    GLib.set_application_name("إعدادات خالد للنطق")
    Gtk.Widget.set_default_direction(Gtk.TextDirection.RTL)
    win = SettingsWindow()
    win.show_all()
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
