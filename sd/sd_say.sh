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

# لغة الطلب: بنحددها من النص نفسه (مش من إعدادات سبيتش-دسباتشر).
# فيه حرف عربي -> عربي. حروف لاتينية بس -> إنجليزي. غير كده -> عربي.
LANGARG="ar"
if printf '%s' "$TEXT" | grep -qP '[\x{0600}-\x{06FF}]' 2>/dev/null; then
    LANGARG="ar"
elif printf '%s' "$TEXT" | grep -q '[A-Za-z]' 2>/dev/null; then
    LANGARG="en"
fi

OUT="$(mktemp /tmp/khaled-sd-XXXXXX.wav 2>/dev/null)" || OUT="/tmp/khaled-sd-$$.wav"
ERR="$(mktemp /tmp/khaled-sd-XXXXXX.err 2>/dev/null)" || ERR="/tmp/khaled-sd-$$.err"

# مهم: كل القيم بعلامة "=" (--text="$TEXT") عشان argparse ياخدها زي ما هي
# حتى لو النص بيبدأ بـ--- أو ### أو - (ماركداون). من غير "=" النص بيتفسّر
# كخيار، والأمر يفشل بـrc=2، وسبيتش-دسباتشر بيرجع لمحرك تاني (espeak).
run_client() {
    # المتغير اللي جوه الدالة بس (مش $1 بتاع السكربت اللي هو VOICE)
    _text="$1"
    "$PY" "$BASE/engine/client.py" \
        --voice="$VOICE" \
        --language="$LANGARG" \
        --sd-rate="$RATE" \
        --sd-pitch="$PITCH" \
        --sd-volume="$VOLUME" \
        --out="$OUT" \
        --text="$_text" >/dev/null 2>"$ERR"
}

logline() {
    _snippet="$("$PY" -c 'import sys; t=sys.argv[1] if len(sys.argv)>1 else ""; print(" ".join(t[:100].split()))' "$TEXT" 2>/dev/null)"
    {
        echo "--- $(date '+%Y-%m-%d %H:%M:%S')  $*"
        echo "    النص (أول ١٠٠ حرف): $_snippet"
        sed 's/^/    /' "$ERR" 2>/dev/null | head -6
    } >> "$BASE/error.log" 2>/dev/null
}

run_client "$TEXT"
RC=$?

# محاولة ٢: نص منظّف من رموز الماركداون اللي في أوله
if [ "$RC" -ne 0 ] || [ ! -s "$OUT" ]; then
    logline "محاولة ٢ (نص منظّف)  voice=$VOICE  rc=$RC"
    CLEAN="$(printf '%s' "$TEXT" | sed -e 's/^[[:space:]]*[-#*>_`|~=+[:space:]]*//' -e 's/[[:space:]]*$//')"
    if [ -n "$CLEAN" ]; then
        run_client "$CLEAN"
        RC=$?
    fi
fi

# محاولة ٣: أول ٢٠٠ حرف بس (لو المشكلة في طول النص أو رمز معيّن جواه)
if [ "$RC" -ne 0 ] || [ ! -s "$OUT" ]; then
    logline "محاولة ٣ (أول ٢٠٠ حرف)  voice=$VOICE  rc=$RC"
    SHORT="$("$PY" -c 'import sys; print(sys.argv[1][:200])' "$TEXT" 2>/dev/null)"
    if [ -n "$SHORT" ] && [ "$SHORT" != "$TEXT" ]; then
        run_client "$SHORT"
        RC=$?
    fi
fi

if [ "$RC" -ne 0 ] || [ ! -s "$OUT" ]; then
    logline "فشل نهائي  voice=$VOICE  rc=$RC"
    rm -f "$OUT" "$ERR"
    # مهم: بنخرج بـ٠ مهما حصل. الفشل هنا معناه إن سبيتش-دسباتشر بيعتبر
    # الموديول واقع ويحوّل كل القراية لمحرك تاني (espeak) لحد ما يعيد التشغيل.
    # حتة ساكتة أهون بكتير من إن كل الكلام يتحول لمحرك تاني.
    exit 0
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
    {
        echo "--- $(date '+%Y-%m-%d %H:%M:%S')  مفيش مشغّل صوت شغال (paplay/pw-play/aplay/ffplay/play)"
        echo "    النص (أول ١٠٠ حرف): $("$PY" -c 'import sys; t=sys.argv[1] if len(sys.argv)>1 else ""; print(" ".join(t[:100].split()))' "$TEXT" 2>/dev/null)"
    } >> "$BASE/error.log" 2>/dev/null
    exit 0
fi
exit 0
