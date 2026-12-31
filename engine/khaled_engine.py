"""محرك حاكي على لينكس: موديل الأصوات العربي + التشكيل + تقسيم عربي/إنجليزي.

بيستخدم نفس model.onnx اللي جوه تطبيق «حاكي TTS» للأندرويد، مع واجهة
tiny-voca العربية (Apache-2.0) وonnxruntime. الإنجليزي بيتحول لـ RHVoice
أو espeak-ng حسب المتاح على الجهاز.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

import numpy as np
import onnxruntime as ort

HERE = Path(__file__).resolve().parent
MODELS = HERE / "models"
sys.path.insert(0, str(HERE))
import arabic_frontend as af  # noqa: E402
import gemini_tts  # noqa: E402
import numbers_ar  # noqa: E402
import numbers_en  # noqa: E402

SR = 24000
_PUNCT_MAP = {"،": ",", ",": ",", ".": ".", "؟": "?", "?": "?", "!": "!", "؛": ";", ";": ";", ":": ":", "…": "…"}

# ---------------------------------------------------------------------------
# الأصوات
# ---------------------------------------------------------------------------
# ترتيب الأصوات زي ما هي جوه الموديل. النوع (ذكر/أنثى) متقاس من طبقة الصوت
# الأساسية (F0) لكل صوت.
ARABIC_VOICES = [
    {"id": "ar1", "model": "a000", "index": 0, "name": "صوت ١", "gender": "أنثى"},
    {"id": "ar2", "model": "am6", "index": 1, "name": "صوت ٢", "gender": "ذكر"},
    {"id": "ar3", "model": "nf2", "index": 2, "name": "صوت ٣", "gender": "أنثى"},
    {"id": "ar4", "model": "nm2", "index": 3, "name": "صوت ٤", "gender": "ذكر"},
    {"id": "ar5", "model": "sf1", "index": 4, "name": "صوت ٥", "gender": "أنثى"},
    {"id": "ar6", "model": "sm3", "index": 5, "name": "صوت ٦", "gender": "ذكر"},
    {"id": "ar7", "model": "pf4", "index": 6, "name": "صوت ٧", "gender": "أنثى"},
    {"id": "ar8", "model": "pm2", "index": 7, "name": "صوت ٨", "gender": "ذكر"},
]

ENGLISH_VOICES = [
    {"id": "en1", "name": "أمير", "gender": "ذكر", "rhvoice": "bdl", "espeak": "en-us+m3"},
    {"id": "en2", "name": "ليلى", "gender": "أنثى", "rhvoice": "slt", "espeak": "en-us+f3"},
]

DEFAULT_VOICE = {"ar": "ar1", "en": "en1"}

# كريم وميرو: أصوات عربية إضافية (موديلات Piper جوه الحزمة) — ar9 وar10
EXTRA_AR_IDS = ("ar9", "ar10")
EXTRA_AR_ALIASES = {"kareem": "ar9", "miro": "ar10"}

# sd_generic ممكن يبعت لنا نوع الصوت (FEMALE1/MALE1/...) بدل الاسم (ar1).
# الخريطة دي بتخلي المحرك يفهم الاتنين، وإلا كل الأصوات كانت هتقع على ar1
# وتبقى كلها نفس الصوت.
VOICE_TYPE_MAP = {
    "FEMALE1": "ar1", "MALE1": "ar2",
    "FEMALE2": "ar3", "MALE2": "ar4",
    "FEMALE3": "ar5", "MALE3": "ar6",
    "CHILD_FEMALE": "ar7", "CHILD_MALE": "ar8",
    "FEMALE": "ar1", "MALE": "ar2", "CHILD": "ar7",
}


def _log_voice(raw, resolved: str) -> None:
    """يسجّل آخر أسماء أصوات وصلت من speech-dispatcher (للتشخيص)."""
    try:
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
        path = os.path.join(base, "khaled", "voices.log")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        lines = []
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                lines = fh.readlines()[-49:]
        lines.append(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  $VOICE={raw!r} -> {resolved}\n")
        with open(path, "w", encoding="utf-8") as fh:
            fh.writelines(lines)
    except OSError:
        pass


def resolve_voice_id(voice_id):
    """يحوّل نوع الصوت أو اسمه لمعرّف معروف عندنا (ar1..ar8 / en1..en2)."""
    if not voice_id:
        return None
    v = str(voice_id).strip()
    if v in VOICES_BY_ID or v in EXTRA_AR_IDS:
        return v
    if v.lower() in EXTRA_AR_ALIASES:
        return EXTRA_AR_ALIASES[v.lower()]
    up = v.upper().replace(" ", "").replace("-", "_")
    if up in VOICE_TYPE_MAP:
        return VOICE_TYPE_MAP[up]
    if up in VOICES_BY_ID:
        return up
    return None
_AR_IDS = {v["id"] for v in ARABIC_VOICES}
_EN_IDS = {v["id"] for v in ENGLISH_VOICES}

# تنبيه لمرة واحدة لما نرجع من السحابي للمحلي
LAST_NOTICE = None

# آخر صوتين اتكلموا فعلًا (عربي/إنجليزي) — الخادم بيرجّعهم في الرد للّوج
LAST_VOICES = {"ar": None, "en": None}


def take_notice():
    global LAST_NOTICE
    n = LAST_NOTICE
    LAST_NOTICE = None
    return n


def gemini_available() -> bool:
    try:
        return gemini_tts.available()
    except Exception:
        return False


def gemini_voice_list():
    try:
        return gemini_tts.voices()
    except Exception:
        return []


VOICES_BY_ID = {v["id"]: ("ar", v) for v in ARABIC_VOICES}
VOICES_BY_ID.update({v["id"]: ("en", v) for v in ENGLISH_VOICES})


def voice_label(lang: str, v: dict) -> str:
    return f"{v['name']} ({v['gender']})"


# ---------------------------------------------------------------------------
# الجلسات (تتحمّل مرة واحدة)
# ---------------------------------------------------------------------------
class Sessions:
    _tts = None
    _rawi = None
    _cfg = None
    _rawi_vocab = None

    @classmethod
    def cfg(cls):
        if cls._cfg is None:
            cls._cfg = json.loads((MODELS / "model.json").read_text(encoding="utf-8"))
            cls._cfg["symbol_to_id"] = {s: i for i, s in enumerate(cls._cfg["symbols"])}
        return cls._cfg

    @classmethod
    def tts(cls):
        if cls._tts is None:
            opts = ort.SessionOptions()
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            opts.intra_op_num_threads = max(1, min(4, os.cpu_count() or 1))
            cls._tts = ort.InferenceSession(str(MODELS / "model.onnx"), opts, providers=["CPUExecutionProvider"])
        return cls._tts

    @classmethod
    def rawi(cls):
        if cls._rawi is None:
            cls._rawi = ort.InferenceSession(str(MODELS / "rawi_haki.int8.onnx"), providers=["CPUExecutionProvider"])
            cls._rawi_vocab = json.loads((MODELS / "rawi_vocab.json").read_text(encoding="utf-8"))
        return cls._rawi

    @classmethod
    def rawi_vocab(cls):
        cls.rawi()
        return cls._rawi_vocab


# ---------------------------------------------------------------------------
# التشكيل
# ---------------------------------------------------------------------------
_AR_LETTERS = re.compile(r"[\u0621-\u064A]")
_HAS_TASHKEEL = re.compile(r"[\u064B-\u0652\u0670\u0640]")


def needs_diacritics(text: str) -> bool:
    """نص عربي من غير حركات كفاية؟"""
    letters = _AR_LETTERS.findall(text)
    if len(letters) < 4:
        return False
    marks = _HAS_TASHKEEL.findall(text)
    return len(marks) < max(2, len(letters) // 6)


def diacritize_rawi(text: str) -> str:
    """بيشكّل النص العربي بنموذج RAWI (نفس اللي جوه التطبيق)."""
    vocab = Sessions.rawi_vocab()
    char_to_idx = vocab["char_to_idx"]
    diac_to_str = {int(idx): dia for dia, idx in vocab["diac_to_idx"].items()}
    sess = Sessions.rawi()
    out_parts = []
    for line in text.split("\n"):
        if not line.strip():
            out_parts.append(line)
            continue
        ids = [char_to_idx.get(ch, char_to_idx["<UNK>"]) for ch in line]
        if not ids:
            out_parts.append(line)
            continue
        res = sess.run(None, {"input": np.array([ids], dtype=np.int64)})[0][0]
        out_parts.append("".join(ch + diac_to_str.get(int(k), "") for ch, k in zip(line, res)))
    return "\n".join(out_parts)


_BARQ = None
_BARQ_TRIED = False


def _barq():
    """مكتبة برق (اختيارية، GPL-3.0، بتتسطّب لوحدها). لو مش موجودة نرجّع None."""
    global _BARQ, _BARQ_TRIED
    if not _BARQ_TRIED:
        _BARQ_TRIED = True
        try:
            import barq as _b
            _BARQ = _b
        except Exception:
            _BARQ = None
    return _BARQ


def barq_available() -> bool:
    return _barq() is not None


def diacritize_barq(text: str) -> str:
    b = _barq()
    if b is None:
        return diacritize_rawi(text)
    out = []
    for line in text.split("\n"):
        out.append(b.diacritize(line) if line.strip() else line)
    return "\n".join(out)


_MARKS = set("\u064B\u064C\u064D\u064E\u064F\u0650\u0651\u0652\u0653\u0654\u0655\u0670")
_NO_VOWEL = set("\u0627\u0648\u0649\u064A\u0629\u0621")


def _word_uncertain(dia_word: str) -> bool:
    """كلمة راوي مش متأكد منها: حروف من غير حركات كفاية."""
    letters = [c for c in dia_word if "\u0621" <= c <= "\u064A"]
    marks = [c for c in dia_word if c in _MARKS]
    if len(letters) < 3:
        return False
    need = [c for c in letters[:-1] if c not in _NO_VOWEL]
    if not need:
        return False
    if not marks:
        return True
    return len(marks) < max(1, len(need) - 1)


DEFAULT_STRATEGY = os.environ.get("KHALED_DIACRITIZER", "hybrid")


def set_strategy(name: str) -> None:
    global DEFAULT_STRATEGY
    if name in ("hybrid", "barq", "rawi"):
        DEFAULT_STRATEGY = name


def diacritize(text: str, strategy: str | None = None) -> str:
    """تشكيل بسياسة قابلة للاختيار.

    hybrid (الافتراضي): برق + راوي مع بعض. برق بيشكّل الأساس لأنه أدق في
    الحركات الإعرابية، وراوي بيكمّل أي كلمة برق سايبها من غير حركات.
    rawi: راوي بس.  barq: برق بس (لو مش مسطبة بيرجع لراوي).
    """
    strategy = (strategy or DEFAULT_STRATEGY or "hybrid").lower()
    if strategy == "barq":
        return diacritize_barq(text)
    rawi_out = diacritize_rawi(text)
    if strategy == "rawi" or _barq() is None:
        return rawi_out

    barq_out = diacritize_barq(text)
    r_lines, b_lines = rawi_out.split("\n"), barq_out.split("\n")
    if len(r_lines) != len(b_lines):
        return barq_out
    out_lines = []
    for r_line, b_line in zip(r_lines, b_lines):
        r_words, b_words = r_line.split(" "), b_line.split(" ")
        if len(r_words) != len(b_words):
            out_lines.append(b_line)
            continue
        merged = []
        for rw, bw in zip(r_words, b_words):
            # برق هو الأساس (أدق في الحركات الإعرابية)، وراوي بيكمّل أي كلمة
            # برق سايبها من غير حركات.
            merged.append(rw if _word_uncertain(bw) else bw)
        out_lines.append(" ".join(merged))
    return "\n".join(out_lines)


# ---------------------------------------------------------------------------
# التقسيم عربي/إنجليزي
# ---------------------------------------------------------------------------
_LATIN_RE = re.compile(r"[A-Za-z]")
# إيموجي ورموز تنسيق (ماركداون وعلامات) — بتتشال قبل كشف اللغة عشان ماتلخبطهاش
_EMOJI_RE = re.compile(
    "["
    "\U0001F000-\U0001FAFF"   # إيموجي
    "\U00002600-\U000027BF"   # رموز وإشارات
    "\U0001F1E6-\U0001F1FF"   # أعلام
    "\U00002B00-\U00002BFF"
    "\U00002190-\U000021FF"
    "\U0000FE00-\U0000FE0F"   # variation selectors
    "\U0000200D\U000020E3"    # ZWJ / combining
    "]+"
)
_MARKUP_RE = re.compile(r"[#*_`>|~\[\]{}<>^=]+")


def strip_symbols(text: str) -> str:
    """يشيل الإيموجي ورموز الماركداون، وبيسيب الحروف والأرقام والترقيم العادي."""
    t = _EMOJI_RE.sub(" ", text or "")
    t = _MARKUP_RE.sub(" ", t)
    return re.sub(r"\s+", " ", t).strip()


# ---------------------------------------------------------------------------
# نطق الحرف لوحده
# ---------------------------------------------------------------------------
# الموديل (حاكي) مش بيعرف ينطق حرف عربي مفرد: بيطلع همسة أو صمت خالص.
# قارئ الشاشة بيبعت حرف واحد مع كل ضغطة سهم، فالمستخدم بيضغط ومابيسمعش حاجة.
# الحل: بننطق *اسم* الحرف (زي ما أي قارئ شاشة بيعمل)، والاسم ده الموديل بينطقه
# واضح. وده بيحصل في المحرك نفسه، فالطرفية وسبيتش-دسباتشر كله بيستفيد.
AR_LETTER_NAMES = {
    "ا": "ألف", "أ": "ألف بهمزة", "إ": "ألف بهمزة تحت", "آ": "ألف ممدودة",
    "ب": "باء", "ت": "تاء", "ث": "ثاء", "ج": "جيم", "ح": "حاء", "خ": "خاء",
    "د": "دال", "ذ": "ذال", "ر": "راء", "ز": "زاي", "س": "سين", "ش": "شين",
    "ص": "صاد", "ض": "ضاد", "ط": "طاء", "ظ": "ظاء", "ع": "عين", "غ": "غين",
    "ف": "فاء", "ق": "قاف", "ك": "كاف", "ل": "لام", "م": "ميم", "ن": "نون",
    "ه": "هاء", "و": "واو", "ي": "ياء", "ى": "ألف مقصورة", "ة": "تاء مربوطة",
    "ء": "همزة", "ؤ": "واو بهمزة", "ئ": "ياء بهمزة", "لا": "لام ألف",
    # التشكيل لوحده
    "\u064e": "فتحة", "\u064f": "ضمة", "\u0650": "كسرة", "\u0651": "شدة",
    "\u0652": "سكون", "\u064b": "تنوين فتح", "\u064c": "تنوين ضم",
    "\u064d": "تنوين كسر", "\u0640": "تطويل",
}

# نفس أسماء الحروف بالعربي — بتستخدم بس لو مفيش أي محرك إنجليزي مسطّب،
# عشان الحرف الإنجليزي مايطلعش صمت (الموديل العربي بينطق الاسم ده واضح).
EN_LETTER_NAMES_AR = {
    "a": "إيه", "b": "بي", "c": "سي", "d": "دي", "e": "إي", "f": "إف",
    "g": "جي", "h": "إتش", "i": "آي", "j": "جيه", "k": "كيه", "l": "إل",
    "m": "إم", "n": "إن", "o": "أو", "p": "بي", "q": "كيو", "r": "آر",
    "s": "إس", "t": "تي", "u": "يو", "v": "في", "w": "دبليو", "x": "إكس",
    "y": "واي", "z": "زد",
}

EN_LETTER_NAMES = {
    "a": "ay", "b": "bee", "c": "see", "d": "dee", "e": "ee", "f": "eff",
    "g": "jee", "h": "aitch", "i": "eye", "j": "jay", "k": "kay", "l": "ell",
    "m": "em", "n": "en", "o": "oh", "p": "pee", "q": "cue", "r": "ar",
    "s": "ess", "t": "tee", "u": "you", "v": "vee", "w": "double you",
    "x": "ex", "y": "why", "z": "zee",
}

# علامات التشكيل اللي بتتشال عشان نوصل للحرف نفسه
_TASHKEEL_RE = re.compile("[\u064b-\u0652\u0653-\u0655\u0670]")


def _letter_name(tok: str) -> str:
    """اسم الحرف لو التوكن حرف واحد (أو «لا»)، وإلا فاضي."""
    t = tok.strip()
    if not t:
        return ""
    bare = _TASHKEEL_RE.sub("", t)
    # حرف لاتيني واحد: لو فيه محرك إنجليزي بننطق الاسم الإنجليزي،
    # ولو مفيش بننطقه بالعربي (أحسن من الصمت).
    if len(bare) == 1 and bare.isascii() and bare.isalpha():
        if english_backend() is None:
            return EN_LETTER_NAMES_AR[bare.lower()]
        return EN_LETTER_NAMES[bare.lower()]
    if t in AR_LETTER_NAMES:
        return AR_LETTER_NAMES[t]
    if t in EN_LETTER_NAMES:
        return EN_LETTER_NAMES[t]
    if bare in AR_LETTER_NAMES:
        return AR_LETTER_NAMES[bare]
    return ""


# ---------------------------------------------------------------------------
# العملات والعلامات
# ---------------------------------------------------------------------------
# الموديل بيمسح رموز العملة من الكلام (كان بيقرا «السعر $5» = «السعر خمسة»
# وبيسقط «دولار»). والقوسين وعلامات التنصيص بيتخطّاهم زي أي قارئ شاشة، وده صح.
# فبنحوّل رموز العملة لكلمات، والاختصارات المصري/الخليجي زي «ج.م» لكلمة كاملة.
_CURRENCY = {
    "$": "دولار", "€": "يورو", "£": "جنيه إسترليني",
    "﷼": "ريال", "₹": "روبية", "₺": "ليرة", "₪": "شيكل", "¥": "ين",
}
_ABBREV = {
    "ج.م.": " جنيه ", "ج.م": " جنيه ",
    "ر.س.": " ريال ", "ر.س": " ريال ",
    "د.إ.": " درهم ", "د.إ": " درهم ",
    "د.ك.": " دينار ", "د.ك": " دينار ",
}


def normalize_symbols_ar(text: str) -> str:
    """رموز العملة والعلامات -> كلام ينطق (للنص العربي)."""
    t = text or ""
    # الاختصارات الأول (فيها نقط، فلازم تسبق أي تعامل مع النقط)
    for k, v in _ABBREV.items():
        t = t.replace(k, v)
    # "$5" / "5$" -> "5 دولار"
    t = t.replace("US$", " دولار ")
    for sym, word in _CURRENCY.items():
        esc = re.escape(sym)
        # "$5" -> "5 دولار"   (الرمز اللي قبل الرقم بيتشال والكلمة بتتحط بعده)
        t = re.sub(esc + r"\s*(\d[\d.,]*)", r"\1 " + word, t)
        # "5$" -> "5 دولار"
        t = re.sub(r"(\d[\d.,]*)\s*" + esc, r"\1 " + word, t)
        # رمز لوحده
        t = t.replace(sym, " " + word + " ")
    # شرطة بين رقمين: 3-4 -> 3 إلى 4  (سالب خمسة تفضل زي ما هي)
    t = re.sub(r"(\d)\s*[-–—]\s*(\d)", r"\1 إلى \2", t)
    # نسبة مئوية لوحدهة (اللي بعد رقم بتتعامل في numbers_ar)
    t = re.sub(r"(?<!\d)\s*[%٪]", " بالمئة ", t)
    # علامات بتتنطق
    t = t.replace("&", " و ").replace("@", " آت ").replace("+", " زائد ")
    # مسافات نضيفة
    return re.sub(r"[ \t]{2,}", " ", t).strip()


def spell_letters(text: str, max_tokens: int = 3) -> str:
    """لو النص كله حروف مفردة (زي ما قارئ الشاشة بيبعت)، بيرجّع أسماءها.

    «ا» -> «ألف»   |   «ا ب» -> «ألف باء»   |   «b» -> «bee»
    أي نص فيه كلمة عادية بيرجع فاضي (مابنلمسش الكلام العادي).
    """
    toks = [t for t in re.split(r"\s+", (text or "").strip()) if t]
    if not toks or len(toks) > max_tokens:
        return ""
    names = []
    for t in toks:
        n = _letter_name(t)
        if not n:
            return ""
        names.append(n)
    return " ".join(names)
_ARABIC_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F]")


def has_latin(text: str) -> bool:
    """فيه ولا حرف لاتيني واحد؟"""
    return bool(_LATIN_RE.search(text or ""))


def has_arabic(text: str) -> bool:
    return bool(_ARABIC_RE.search(text or ""))


def _char_lang(ch: str):
    if "\u0600" <= ch <= "\u06FF" or "\u0750" <= ch <= "\u077F":
        return "ar"
    if ch.isascii() and ch.isalpha():
        return "en"
    return None


def split_bilingual(text: str):
    """يرجّع [(لغة, جزء)] مع الحفاظ على النص زي ما هو (مسافات وترقيم)."""
    segments = []
    cur_lang = None
    buf = []
    for ch in text:
        lang = _char_lang(ch)
        if lang is None:
            buf.append(ch)
            continue
        if cur_lang is None:
            cur_lang = lang
        elif lang != cur_lang:
            chunk = "".join(buf)
            if chunk.strip():
                segments.append((cur_lang, chunk))
            buf = []
            cur_lang = lang
        buf.append(ch)
    if buf:
        chunk = "".join(buf)
        if chunk.strip():
            segments.append((cur_lang or "ar", chunk))
    # أي جزء مفيهوش ولا حرف لاتيني بيتكلم عربي، مهما كان اللي قبله.
    # (أرقام وعلامات وترقيم مش إنجليزي.)
    segments = [(lang if has_latin(chunk) else "ar", chunk) for lang, chunk in segments]
    return segments or [("ar", text)]


# ---------------------------------------------------------------------------
# تحويل النص لفونيمات + تشغيل الموديل
# ---------------------------------------------------------------------------
def _phonemize(diacritized: str):
    cfg = Sessions.cfg()
    sym = cfg["symbol_to_id"]
    parts = af.split_phrases(diacritized)
    res = af.phonemize(diacritized, [p for p, _ in parts])
    syms, stress = [], []
    for x in res.phones:
        if x.p == "^":
            s = "<bos>"
        elif x.p == "$":
            s = "<eos>"
        elif x.p == " ":
            s = "<sp>"
        elif x.word < 0:
            s = _PUNCT_MAP.get(x.p, ",")
        else:
            s = x.p
        syms.append(s)
        stress.append(x.stress)
    return [sym.get(s, sym["<unk>"]) for s in syms], stress


# حد القطعة الواحدة. الموديل بيستهلك ذاكرة بتزيد مع مربع طول القطعة
# (قياس: ٦٠ حرف = ١٥٣ ميجا، ١٥٠ حرف = ٢٩٩، ٢٦٠ حرف = ٦١٩). النص الطويل
# كان بيوصل ٧٠٠+ ميجا والجهاز بيقتل العملية (OOM) — وده اللي كان بيوقّع
# الموديول لما يقرا بوست طويل، وأوركا تحوّل لإسبيك.
MAX_CHUNK_CHARS = 120
MAX_CHUNK_TOKENS = 200


def _chunks(text: str, limit: int = MAX_CHUNK_CHARS):
    """يقسّم النص الطويل لكُتَيبات صغيرة عند حدود الكلمات."""
    if len(text) <= limit:
        return [text]
    out, buf = [], ""
    for w in text.split():
        while len(w) > limit:                 # كلمة أطول من الحد نفسه
            if buf:
                out.append(buf); buf = ""
            out.append(w[:limit]); w = w[limit:]
        if len(buf) + len(w) + 1 > limit and buf:
            out.append(buf); buf = w
        else:
            buf = (buf + " " + w).strip()
    if buf:
        out.append(buf)
    return out or [text]


def synth_arabic(text: str, voice_id: str = "ar1", speed: float = 1.0,
                 pitch_shift: float = 0.0, pitch_range: float = 1.0,
                 strategy: str | None = None) -> np.ndarray:
    lang, v = VOICES_BY_ID.get(voice_id, ("ar", ARABIC_VOICES[0]))
    if lang != "ar":
        v = ARABIC_VOICES[0]
    # الأرقام بتتحول لكلمات قبل الفونيمات، وإلا بتتشال من الكلام خالص
    text = normalize_symbols_ar(text)
    text = numbers_ar.to_words(text)
    cfg = Sessions.cfg()
    sess = Sessions.tts()
    pieces = []
    for chunk in _chunks(text):
        if not chunk.strip():
            continue
        # سطر رموز بس («---» مثلًا) مالوش فونيمات: بيتخطّى بدل ما ياخد وقت ومذاكرة
        if not re.search(r"[0-9A-Za-z\u0600-\u06FF]", chunk):
            continue
        dia = diacritize(chunk, strategy) if needs_diacritics(chunk) else chunk
        ids, stress = _phonemize(dia)
        if not ids:
            continue
        _cap = min(cfg.get("max_tokens", 512) - 4, MAX_CHUNK_TOKENS)
        if len(ids) > _cap:
            ids, stress = ids[:_cap], stress[:_cap]
        feed = {
            "tokens": np.array([ids], dtype=np.int64),
            "stress": np.array([stress], dtype=np.int64),
            "voice": np.array([v["index"]], dtype=np.int64),
            "speed": np.array([speed], dtype=np.float32),
            "pitch_shift": np.array([pitch_shift], dtype=np.float32),
            "pitch_range": np.array([pitch_range], dtype=np.float32),
        }
        audio, _ = sess.run(None, feed)
        pieces.append(audio.reshape(-1).astype(np.float32))
        pieces.append(np.zeros(int(SR * 0.12), dtype=np.float32))
    if not pieces:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(pieces[:-1])


# ---------------------------------------------------------------------------
# الإنجليزي: RHVoice ثم espeak-ng
# ---------------------------------------------------------------------------
def _find(cmd: str):
    return shutil.which(cmd)


def english_backends():
    """كل محركات الإنجليزي المتاحة على الجهاز، بالترتيب: RHVoice ثم espeak."""
    out = []
    if _find("RHVoice-test"):
        out.append("rhvoice")
    for b in ("espeak-ng", "espeak"):
        if _find(b):
            out.append(b)
    return out


def english_backend():
    backends = english_backends()
    return backends[0] if backends else None


def _read_wav(path: str):
    with wave.open(path, "rb") as w:
        sr = w.getframerate()
        ch = w.getnchannels()
        sw = w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if sw == 2:
        x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif sw == 1:
        x = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128) / 128.0
    elif sw == 4:
        x = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"unsupported sample width {sw}")
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    return x, sr


def _resample(x: np.ndarray, sr_in: int, sr_out: int = SR) -> np.ndarray:
    if sr_in == sr_out or len(x) == 0:
        return x
    n_out = int(round(len(x) * sr_out / sr_in))
    xp = np.linspace(0, len(x) - 1, num=n_out, dtype=np.float64)
    return np.interp(xp, np.arange(len(x)), x).astype(np.float32)


def _log_fallback(backend: str, err: str) -> None:
    """يسجّل إن محرك إنجليزي فشل وانتقلنا لغيره (عشان نعرف بنسمع مين فعلًا)."""
    try:
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
        path = os.path.join(base, "khaled", "error.log")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')}  إنجليزي: {backend} فشل، بنجرّب اللي بعده: {err}\n")
    except OSError:
        pass


def synth_english(text: str, voice_id: str = "en1", speed: float = 1.0) -> np.ndarray:
    """نص إنجليزي -> صوت. بيجرّب كل محرك إنجليزي متاح بالترتيب.

    مهم: `RHVoice-test` ما بيقبلش النص كوسيط في الأمر (بيرجع
    "PARSE ERROR: Argument: ...")، بيقراه من stdin أو من `-i`. فبنبعته على stdin.
    ولو محرك فشل بنجرّب اللي بعده بدل ما نرمي استثناء.
    """
    lang, v = VOICES_BY_ID.get(voice_id, ("en", ENGLISH_VOICES[0]))
    if lang != "en":
        v = ENGLISH_VOICES[0]
    if has_arabic(text):
        # نص عربي بحت وصل هنا بالغلط: نرفضه، واللي ندّه بيرجع للموديل العربي.
        raise RuntimeError("نص عربي بحت — مش بيتقرا بمحرك إنجليزي")

    backends = english_backends()
    if not backends:
        raise RuntimeError(
            "مفيش محرك إنجليزي على الجهاز. سطّب RHVoice أو espeak-ng:\n"
            "  sudo apt install espeak-ng    (أو rhvoice من rhvoice.org)"
        )
    errors = []
    for backend in backends:
        tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
        tmp.close()
        try:
            if backend == "rhvoice":
                wpm = max(80, min(450, int(180 * speed)))
                cmd = ["RHVoice-test", "-p", v["rhvoice"], "-r", str(wpm), "-o", tmp.name]
                proc = subprocess.run(cmd, input=text, capture_output=True, text=True, timeout=60)
            else:
                wpm = max(80, min(450, int(175 * speed)))
                cmd = [backend, "-w", tmp.name, "-v", v["espeak"], "-s", str(wpm), text]
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            if proc.returncode == 0 and os.path.getsize(tmp.name):
                x, sr = _read_wav(tmp.name)
                return _resample(x, sr)
            errors.append(f"{backend}: {(proc.stderr or '').strip()[:200]}")
            _log_fallback(backend, errors[-1])
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{backend}: {str(exc)[:200]}")
            _log_fallback(backend, errors[-1])
        finally:
            try:
                os.unlink(tmp.name)
            except OSError:
                pass
    raise RuntimeError("كل محركات الإنجليزي فشلت: " + " | ".join(errors)[:300])


# ---------------------------------------------------------------------------
# الواجهة العامة
# ---------------------------------------------------------------------------
def synthesize(text: str, voice_id: str | None = None, speed: float = 1.0,
               pitch: float = 0.0, volume: float = 1.0, language: str = "auto",
               diacritizer: str | None = None, numbers_lang: str = "ar",
               voice_en: str | None = None) -> np.ndarray:
    """نص -> مصفوفة صوت 24 كيلوهرتز، بتقسيم عربي/إنجليزي تلقائي.

    numbers_lang: "ar" (افتراضي) الأرقام بتتقرا كلام عربي، أو "en" بتتقرا كلام
    إنجليزي بالصوت الإنجليزي.
    """
    text = (text or "").strip()
    if not text:
        return np.zeros(0, dtype=np.float32)

    # حارس اللغة: بنشيل الإيموجي ورموز الماركداون الأول، وبعدين أي نص مفيهوش
    # ولا حرف لاتيني بيتكلم عربي، مهما كانت اللغة المطلوبة.
    # (رقم، فاصلة، علامة، «###»، إيموجي، سطر ترقيم — كله عربي.)
    # والنص اللي فيه لاتيني فعلاً بيمشي زي ما هو.
    clean = strip_symbols(text)
    if not has_latin(clean):
        language = "ar"
    # تنظيف الماركداون والإيموجي بيحصل دايمًا — حتى لو في النص كلمة إنجليزية —
    # لأن «###» و«**» و«---» بتوصل للموديل كأصوات غريبة أو بتاكل ذاكرة.
    if clean and clean != text:
        text = clean

    # حرف لوحده (أو حروف مفردة): الموديل مابينطقهاش، فبننطق اسم الحرف.
    _spelled = spell_letters(text)
    if _spelled:
        text = _spelled

    # لو مفيش أي محرك إنجليزي مسطّب، الإنجليزي كان بيطلع صمت. الأفضل يتقرا
    # بالصوت العربي (مسموع وغالبًا مفهوم) بدل ما المستخدم يضغط وميسمعش حاجة.
    if language == "en" and english_backend() is None:
        language = "ar"

    if diacritizer:
        set_strategy(diacritizer)

    global LAST_NOTICE
    if voice_id and str(voice_id).startswith("g:"):
        name = str(voice_id)[2:] or "Kore"
        try:
            pcm, sr = gemini_tts.synthesize(text, name)
            x = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
            x = _resample(x, sr)
            if volume and volume != 1.0:
                x = x * float(volume)
            peak = float(np.max(np.abs(x))) if len(x) else 0.0
            if peak > 0.95:
                x = x * (0.95 / peak)
            return x.astype(np.float32)
        except Exception as exc:  # noqa: BLE001
            LAST_NOTICE = ("صوت جيمناي مش متاح دلوقتي، رجعت للصوت المحلي. السبب: "
                           + str(exc)[:200])
            voice_id = None

    # الصوت المختار بيتحترم في الحالتين: العربي للإنجليزي والعكس بيرجع للافتراضي
    raw_voice = voice_id
    voice_id = resolve_voice_id(voice_id)
    if raw_voice and voice_id and str(raw_voice).strip() != voice_id:
        _log_voice(raw_voice, voice_id)
    # الصوتان اللي بيتكلموا فعلًا (بيترجّعوا في الرد للّوج)
    ar_id = voice_id if (voice_id in _AR_IDS) else DEFAULT_VOICE["ar"]
    # الصوت الإنجليزي: اللي محفوظ في النافذة (voice_en) هو الحاكم،
    # ولو الصوت المطلوب نفسه إنجليزي بنستخدمه، وإلا الافتراضي.
    _en_req = resolve_voice_id(voice_en) if voice_en else None
    if voice_id in _EN_IDS:
        en_id = voice_id
    elif _en_req in _EN_IDS:
        en_id = _en_req
    else:
        en_id = DEFAULT_VOICE["en"]
    global LAST_VOICES
    LAST_VOICES = {"ar": voice_id if voice_id in EXTRA_AR_IDS else ar_id, "en": en_id}

    # كريم وميرو (موديلات Piper) ليهم مسار مختلف
    if voice_id in EXTRA_AR_IDS:
        try:
            import extra_voices
            if extra_voices.available(voice_id):
                x = extra_voices.synthesize(text, voice_id, speed)
                if volume and volume != 1.0:
                    x = x * float(volume)
                peak = float(np.max(np.abs(x))) if len(x) else 0.0
                if peak > 0.95:
                    x = x * (0.95 / peak)
                return x.astype(np.float32)
        except Exception:  # noqa: BLE001
            pass
        voice_id = None  # لو حصلت مشكلة نرجع للصوت العربي الافتراضي



    # الأرقام: "en" معناها نحوّلها كلام إنجليزي، فيتقسّم النص ويقراها الصوت الإنجليزي
    # لو مفيش محرك إنجليزي، بنرجع للأرقام العربية بدل ما الكلام كله يضيع
    numbers_en_mode = (numbers_lang == "en") and (english_backend() is not None)
    if numbers_en_mode:
        text = numbers_en.to_words(text)

    if language == "ar" and not numbers_en_mode:
        try:
            audio = synth_arabic(text, ar_id, speed, pitch)
        except Exception:  # noqa: BLE001
            audio = np.zeros(0, dtype=np.float32)
    elif language == "en":
        try:
            audio = synth_english(text, en_id, speed)
        except Exception:  # noqa: BLE001
            # آخر حل: نقراها بالصوت العربي بدل ما الجملة كلها تضيع
            try:
                audio = synth_arabic(text, ar_id, speed, pitch)
            except Exception:  # noqa: BLE001
                audio = np.zeros(0, dtype=np.float32)
    else:
        parts = []
        for lang, chunk in split_bilingual(text):
            if not chunk.strip():
                continue
            try:
                if lang == "ar":
                    piece = synth_arabic(chunk, ar_id, speed, pitch)
                else:
                    piece = synth_english(chunk, en_id, speed)
            except Exception:  # noqa: BLE001
                # الجزء الإنجليزي فشل -> نقراه بالعربي، ولو ده كمان فشل نعدّيه
                try:
                    piece = synth_arabic(chunk, ar_id, speed, pitch)
                except Exception:  # noqa: BLE001
                    piece = np.zeros(0, dtype=np.float32)
            parts.append(_match_level(piece))
            parts.append(np.zeros(int(SR * 0.10), dtype=np.float32))
        audio = np.concatenate(parts[:-1]) if parts else np.zeros(0, dtype=np.float32)

    # شبكة أمان: نص قصير طلع صمت خالص -> بنعيده بأسماء حروفه بدل السكوت
    if len(audio) and float(np.max(np.abs(audio))) < 0.02 and len(text.split()) <= 3:
        _alt = " ".join(n for n in (_letter_name(t) for t in text.split()) if n)
        if _alt and _alt != text:
            try:
                if has_latin(_alt) and not has_arabic(_alt):
                    audio = synth_english(_alt, en_id, speed)
                else:
                    audio = synth_arabic(_alt, ar_id, speed, pitch)
            except Exception:  # noqa: BLE001
                pass

    if volume and volume != 1.0:
        audio = audio * float(volume)
    peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
    if peak > 0.95:
        audio = audio * (0.95 / peak)
    return audio.astype(np.float32)


def _match_level(audio: np.ndarray, target_rms: float = 0.07) -> np.ndarray:
    """يوحّد مستوى الأجزاء العربية والإنجليزية عشان مفيش جزء أعلى من التاني."""
    if len(audio) == 0:
        return audio
    rms = float(np.sqrt((audio.astype(np.float64) ** 2).mean()))
    if rms < 1e-5:
        return audio
    gain = max(0.5, min(3.0, target_rms / rms))
    return (audio * gain).astype(np.float32)


def write_wav(path: str, audio: np.ndarray, sr: int = SR) -> str:
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return path


def voice_list():
    out = {
        "ar": [{"id": v["id"], "label": voice_label("ar", v), "online": False} for v in ARABIC_VOICES],
        "en": [{"id": v["id"], "label": voice_label("en", v), "online": False} for v in ENGLISH_VOICES],
    }
    try:
        import extra_voices
        for vid in extra_voices.installed_ids():
            out["ar"].append({"id": vid, "label": extra_voices.VOICES[vid]["label"], "online": False})
    except Exception:  # noqa: BLE001
        pass
    out["gemini"] = ([{"id": "g:" + name, "label": name + " (جيمناي، محتاج نت)", "online": True}
                      for name in gemini_voice_list()] if gemini_available() else [])
    return out


if __name__ == "__main__":
    # اختبار سريع: python3 khaled_engine.py "نص" out.wav [voice] [speed]
    txt = sys.argv[1] if len(sys.argv) > 1 else "مرحبا بكم. This is a test."
    out = sys.argv[2] if len(sys.argv) > 2 else "out.wav"
    vid = sys.argv[3] if len(sys.argv) > 3 else None
    spd = float(sys.argv[4]) if len(sys.argv) > 4 else 1.0
    a = synthesize(txt, vid, spd)
    write_wav(out, a)
    print(f"{out}: {len(a)/SR:.2f}s")
