#!/bin/sh
# وسيط speech-dispatcher لمحرك حاكي.
# الاستخدام من sd_generic: sd_say.sh VOICE RATE PITCH VOLUME "TEXT"
#
# مهم: sd_generic مابيديش متغير اسمه $OUTPUT، ومابيشغّلش الصوت بنفسه.
# الأوامر الرسمية بتاعته (mary وmimic3) بتولّد الصوت وبتشغّله بنفسها،
# وإحنا بنعمل نفس الحاجة: بنولّد wav في ملف مؤقت وبنشغّله بأول مشغّل متاح.
VOICE="$1"
RATE="$2"
PITCH="$3"
VOLUME="$4"
shift 4
TEXT="$*"

BASE="@BASE@"
PY=@PYTHON@

[ -z "$TEXT" ] && exit 0

# تنظيف ملفات قديمة (لو حصل قطع قبل كده)
find /tmp -maxdepth 1 -name 'khaled-sd-*' -mmin +120 -delete 2>/dev/null

OUT="$(mktemp /tmp/khaled-sd-XXXXXX.wav 2>/dev/null)" || OUT="/tmp/khaled-sd-$$.wav"
ERR="$(mktemp /tmp/khaled-sd-XXXXXX.err 2>/dev/null)" || ERR="/tmp/khaled-sd-$$.err"

"$PY" "$BASE/engine/client.py" \
    --voice "$VOICE" \
    --sd-rate "$RATE" \
    --sd-pitch "$PITCH" \
    --sd-volume "$VOLUME" \
    --out "$OUT" \
    --text "$TEXT" >/dev/null 2>"$ERR"
RC=$?

if [ "$RC" -ne 0 ] || [ ! -s "$OUT" ]; then
    {
        echo "--- $(date '+%Y-%m-%d %H:%M:%S')  voice=$VOICE  rc=$RC"
        cat "$ERR" 2>/dev/null
    } >> "$BASE/error.log" 2>/dev/null
    rm -f "$OUT" "$ERR"
    exit 1
fi
rm -f "$ERR"

PLAYED=0
for p in paplay pw-play aplay ffplay play; do
    command -v "$p" >/dev/null 2>&1 || continue
    case "$p" in
        ffplay) "$p" -nodisp -autoexit -loglevel quiet "$OUT" >/dev/null 2>&1 & ;;
        *)      "$p" "$OUT" >/dev/null 2>&1 & ;;
    esac
    PID=$!
    # لو speech-dispatcher قاطع الكلام، نقفل المشغّل فورًا
    trap 'kill "$PID" 2>/dev/null; rm -f "$OUT"; exit 1' TERM INT HUP
    wait "$PID"
    RC=$?
    trap - TERM INT HUP
    if [ "$RC" -eq 0 ]; then
        PLAYED=1
        break
    fi
done

rm -f "$OUT"

if [ "$PLAYED" -eq 0 ]; then
    echo "--- $(date '+%Y-%m-%d %H:%M:%S')  مفيش مشغّل صوت شغال (paplay/pw-play/aplay/ffplay/play)" \
        >> "$BASE/error.log" 2>/dev/null
    exit 1
fi
exit 0
