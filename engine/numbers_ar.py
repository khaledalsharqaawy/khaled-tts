#!/usr/bin/env python3
"""تحويل الأرقام في النص العربي لكلمات، عشان الموديل ينطقها.

موديل الأصوات بيشتغل على الفونيمات العربية بس، وأي رقم بيتحوّل لولا حاجة،
فكانت الأرقام بتتشال من الكلام وتطلع ساكتة. الدالة `to_words` بتحوّل:
  * الأرقام العربية ٠-٩ والفارسية ۰-۹ واللاتينية 0-9
  * الأعداد المركبة (٢٥، ١٢٣٤، ١٠٥٠٠٠٠)
  * الكسور العشرية (٣.٥ → ثلاثة فاصلة خمسة)
  * النسب المئوية (٢٥٪ → خمسة وعشرون بالمئة)
  * التواريخ (٣١/١٢/٢٠٢٦) والوقت (١٢:٣٠)
  * السالب (سالب خمسة) والأرقام الطويلة (رقم برقم)
"""
from __future__ import annotations

import re

_DIGITS = {ord(c): str(i) for i, c in enumerate("٠١٢٣٤٥٦٧٨٩")}
_DIGITS.update({ord(c): str(i) for i, c in enumerate("۰۱۲۳۴۵۶۷۸۹")})
_DIGITS[ord("٫")] = "."
_DIGITS[ord("٬")] = ","

ONES = ["", "واحد", "اثنان", "ثلاثة", "أربعة", "خمسة", "ستة", "سبعة", "ثمانية", "تسعة"]
TEENS = ["عشرة", "أحد عشر", "اثنا عشر", "ثلاثة عشر", "أربعة عشر", "خمسة عشر",
         "ستة عشر", "سبعة عشر", "ثمانية عشر", "تسعة عشر"]
TENS = ["", "", "عشرون", "ثلاثون", "أربعون", "خمسون", "ستون", "سبعون", "ثمانون", "تسعون"]
HUNDREDS = ["", "مئة", "مئتان", "ثلاثمئة", "أربعمئة", "خمسمئة", "ستمئة", "سبعمئة",
            "ثمانمئة", "تسعمئة"]

SCALES = [
    (10 ** 9, "مليار", "ملياران", "مليارات", "مليارًا"),
    (10 ** 6, "مليون", "مليونان", "ملايين", "مليونًا"),
    (1000, "ألف", "ألفان", "آلاف", "ألفًا"),
]


def _under_1000(n: int) -> str:
    out = []
    h, rest = divmod(n, 100)
    if h:
        out.append(HUNDREDS[h])
    if rest:
        if rest < 10:
            out.append(ONES[rest])
        elif rest < 20:
            out.append(TEENS[rest - 10])
        else:
            t, u = divmod(rest, 10)
            if u:
                out.append(f"{ONES[u]} و{TENS[t]}")
            else:
                out.append(TENS[t])
    return " و".join(out)


def _scale_words(count: int, single: str, dual: str, few: str, many: str) -> str:
    if count == 1:
        return single
    if count == 2:
        return dual
    if 3 <= count <= 10:
        return f"{_under_1000(count)} {few}"
    return f"{_under_1000(count)} {many}"


def int_to_words(n: int) -> str:
    if n == 0:
        return "صفر"
    if n < 0:
        return "سالب " + int_to_words(-n)
    parts = []
    for value, single, dual, few, many in SCALES:
        if n >= value:
            count, n = divmod(n, value)
            parts.append(_scale_words(count, single, dual, few, many))
    if n:
        parts.append(_under_1000(n))
    return " و".join(p for p in parts if p)


def _digit_words(digits: str) -> str:
    return " ".join(ONES[int(d)] if d != "0" else "صفر" for d in digits)


def _number_to_words(tok: str) -> str:
    """يحوّل رقم واحد (من غير فواصل نصية) لكلام."""
    neg = tok.startswith("-")
    if neg:
        tok = tok[1:]
    if not tok:
        return ""
    # رقم طويل أو فيه أصفار في الأول → رقم رقم (زي أرقام التليفون)
    if len(tok) >= 7 or (len(tok) > 1 and tok.startswith("0")):
        words = _digit_words(tok)
    elif len(tok) <= 9:
        words = int_to_words(int(tok))
    else:
        words = _digit_words(tok)
    return ("سالب " + words) if neg else words


_TOKEN_RE = re.compile(
    r"(?P<num>-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?)"  # 1,234 أو 3.5 أو -42
    r"(?P<pct>\s*[%٪])?"
)


def _split_number(text: str) -> str:
    def repl(m: re.Match) -> str:
        raw = m.group("num")
        pct = m.group("pct")
        if "," in raw:
            raw = raw.replace(",", "")
        if "." in raw:
            whole, _, frac = raw.partition(".")
            words = _number_to_words(whole or "0") + " فاصلة " + _digit_words(frac)
        else:
            words = _number_to_words(raw)
        if pct:
            words += " بالمئة"
        return words
    return _TOKEN_RE.sub(repl, text)


_TIME_RE = re.compile(r"\b(\d{1,2}):(\d{2})\b")
_DATE_RE = re.compile(r"\b(\d{1,4})[/\-.](\d{1,2})[/\-.](\d{1,4})\b")


def to_words(text: str) -> str:
    """يحوّل كل الأرقام في النص العربي لكلمات."""
    if not text:
        return text
    t = text.translate(_DIGITS)

    # وقت: 12:30 → اثنتا عشرة وثلاثون
    def time_repl(m: re.Match) -> str:
        h, mi = int(m.group(1)), int(m.group(2))
        hw = int_to_words(h)
        mw = int_to_words(mi) if mi else ""
        if mi == 0:
            return hw + " تمامًا"
        if mi == 30:
            return hw + " والنصف"
        if mi == 15:
            return hw + " والربع"
        if mi == 45:
            return hw + " إلا ربع"
        return f"{hw} و{mw} دقيقة"

    t = _TIME_RE.sub(time_repl, t)

    # تاريخ: 31/12/2026 → واحد وثلاثون، اثنا عشر، ألفان وستة وعشرون
    def date_repl(m: re.Match) -> str:
        a, b, c = m.group(1), m.group(2), m.group(3)
        return "، ".join(_number_to_words(x) for x in (a, b, c))

    t = _DATE_RE.sub(date_repl, t)

    return _split_number(t)


if __name__ == "__main__":
    samples = [
        "عندك 3 رسايل جديدة",
        "السعر ٢٥٪ من 1200 جنيه",
        "التاريخ 31/12/2026 الساعة 12:30",
        "الرقم 01012345678",
        "الوزن 3.5 كيلو",
        "-5 درجات",
        "١٢٣٤٥٦٧٨٩",
        "عندك 21 رسالة و105 رسايل و1000 مرة",
        "من ١ إلى ٩٩",
    ]
    for s in samples:
        print(s, "->", to_words(s))
