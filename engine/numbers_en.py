#!/usr/bin/env python3
"""تحويل الأرقام لكلمات إنجليزية.

بيتستخدم لما المستخدم يختار إن الأرقام تتقرا بالإنجليزي (`numbers_lang = "en"`).
الكلمات اللاتينية بتخلّي محرك التقسيم يبعت الجزء ده للصوت الإنجليزي.
"""
from __future__ import annotations

import re

_DIGITS = {ord(c): str(i) for i, c in enumerate("٠١٢٣٤٥٦٧٨٩")}
_DIGITS.update({ord(c): str(i) for i, c in enumerate("۰۱۲۳۴۵۶۷۸۹")})
_DIGITS[ord("٫")] = "."
_DIGITS[ord("٬")] = ","

ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
        "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
        "seventeen", "eighteen", "nineteen"]
TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
SCALES = [(10 ** 9, "billion"), (10 ** 6, "million"), (1000, "thousand")]


def _under_1000(n: int) -> str:
    out = []
    h, rest = divmod(n, 100)
    if h:
        out.append(f"{ONES[h]} hundred")
    if rest:
        if rest < 20:
            out.append(ONES[rest])
        else:
            t, u = divmod(rest, 10)
            out.append(f"{TENS[t]}-{ONES[u]}" if u else TENS[t])
    return " ".join(out)


def int_to_words(n: int) -> str:
    if n == 0:
        return "zero"
    if n < 0:
        return "minus " + int_to_words(-n)
    parts = []
    for value, name in SCALES:
        if n >= value:
            count, n = divmod(n, value)
            parts.append(f"{_under_1000(count)} {name}")
    if n:
        parts.append(_under_1000(n))
    return " ".join(p for p in parts if p)


def _digit_words(digits: str) -> str:
    return " ".join(ONES[int(d)] for d in digits)


def _number_to_words(tok: str) -> str:
    neg = tok.startswith("-")
    if neg:
        tok = tok[1:]
    if not tok:
        return ""
    if len(tok) >= 7 or (len(tok) > 1 and tok.startswith("0")) or len(tok) > 12:
        words = _digit_words(tok)
    else:
        words = int_to_words(int(tok))
    return ("minus " + words) if neg else words


_TOKEN_RE = re.compile(r"(?P<num>-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?)(?P<pct>\s*[%٪])?")
_TIME_RE = re.compile(r"\b(\d{1,2}):(\d{2})\b")
_DATE_RE = re.compile(r"\b(\d{1,4})[/\-.](\d{1,2})[/\-.](\d{1,4})\b")


def to_words(text: str) -> str:
    if not text:
        return text
    t = text.translate(_DIGITS)
    t = _TIME_RE.sub(lambda m: f"{int_to_words(int(m.group(1)))} {int_to_words(int(m.group(2)))}", t)
    t = _DATE_RE.sub(lambda m: ", ".join(_number_to_words(g) for g in m.groups()), t)

    def repl(m: re.Match) -> str:
        raw = m.group("num").replace(",", "")
        if "." in raw:
            whole, _, frac = raw.partition(".")
            words = _number_to_words(whole or "0") + " point " + _digit_words(frac)
        else:
            words = _number_to_words(raw)
        if m.group("pct"):
            words += " percent"
        return words

    return _TOKEN_RE.sub(repl, t)


if __name__ == "__main__":
    for s in ["عندك 3 رسايل", "السعر ٢٥٪ من 1200", "الساعة 12:30", "التاريخ 31/12/2026", "-5"]:
        print(s, "->", to_words(s))
