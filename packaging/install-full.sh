#!/usr/bin/env bash
# تسطيب محرك خالد للنطق — بدون sudo.
#
# بيجهّز بيئة بايثون خاصة (venv) جوه مجلد التسطيب عشان يشتغل على التوزيعات
# اللي بترفض pip --user (PEP 668 / externally-managed-environment) زي
# أوبونتو ٢٤.٠٤ و٢٦.٠٤.
set -euo pipefail
exec 0</dev/null

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}/khaled"
BIN="$HOME/.local/bin"
CONF_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/speech-dispatcher"
PYTHON="$(command -v python3 || true)"
VENV="$DATA/venv"
WHEELS="$HERE/wheels"
# لو TMPDIR مضبوط على مجلد مش موجود، بنعمله بدل ما الاختبار يفشل
mkdir -p "${TMPDIR:-/tmp}" 2>/dev/null || export TMPDIR=/tmp

say() { printf '\033[1m%s\033[0m\n' "$*"; }
warn() { printf '\033[33m%s\033[0m\n' "$*"; }
die() { printf '\033[31m%s\033[0m\n' "$*" >&2; exit 1; }

# بنجرّب الوايلز اللي جوه الحزمة الأول (من غير نت)، وبعدها من النت.
pip_pkgs() {
    if [ -d "$WHEELS" ] && "$PYBIN" -m pip install --quiet --disable-pip-version-check \
            --no-index --find-links "$WHEELS" "$@" >/dev/null 2>&1; then
        return 0
    fi
    "$PYBIN" -m pip install --quiet --disable-pip-version-check "$@"
}

[ -n "$PYTHON" ] || die "محتاج python3. سطّبه: sudo apt install python3"

say "١) بنسخ الملفات إلى $DATA"
mkdir -p "$DATA" "$BIN"
# لو الأصوات الإضافية (كريم وميرو) مسطّبة من نسخة قديمة والحزمة دي مش فيها
# الموديلات، بنحافظ عليها بدل ما نمسحها.
KEEP_EXTRA=""
if [ -d "$DATA/engine/models/extra" ] && [ ! -d "$HERE/engine/models/extra" ]; then
    KEEP_EXTRA="$(mktemp -d)"
    mv "$DATA/engine/models/extra" "$KEEP_EXTRA/extra" && \
        say "   بنحافظ على الأصوات الإضافية المسطّبة (كريم وميرو)"
fi
rm -rf "$DATA/engine" "$DATA/gui" "$DATA/sd"
cp -r "$HERE/engine" "$HERE/gui" "$HERE/sd" "$DATA/"
if [ -n "$KEEP_EXTRA" ] && [ -d "$KEEP_EXTRA/extra" ]; then
    mkdir -p "$DATA/engine/models"
    mv "$KEEP_EXTRA/extra" "$DATA/engine/models/extra"
    rmdir "$KEEP_EXTRA" 2>/dev/null || true
fi
cp "$HERE/README.md" "$DATA/" 2>/dev/null || true
cp "$HERE/VERSION" "$DATA/" 2>/dev/null || true
chmod +x "$DATA/sd/sd_say.sh"

# ---------------------------------------------------------------------------
# ٢) بيئة بايثون
# ---------------------------------------------------------------------------
have_pkgs() {
    "$1" - >/dev/null 2>&1 <<'PY'
import importlib
for m in ("numpy", "onnxruntime"):
    importlib.import_module(m)
PY
}

say "٢) بنجهّز بيئة بايثون خاصة (venv)"
PYBIN=""
if "$PYTHON" -m venv --system-site-packages "$VENV" >/dev/null 2>&1 && [ -x "$VENV/bin/python" ]; then
    PYBIN="$VENV/bin/python"
    if ! have_pkgs "$PYBIN"; then
        say "   بنسطّب numpy وonnxruntime جوه البيئة"
        pip_pkgs numpy onnxruntime \
            || warn "   فشل التسطيب جوه البيئة"
    fi
else
    warn "   مش قادر أعمل venv (غالبًا محتاج: sudo apt install python3-venv)."
fi

if [ -z "$PYBIN" ] || ! have_pkgs "$PYBIN"; then
    warn "   بنجرّب pip --user --break-system-packages"
    "$PYTHON" -m pip install --user --break-system-packages --quiet --disable-pip-version-check \
        numpy onnxruntime \
        || die "فشل تسطيب numpy وonnxruntime. جرّب: sudo apt install python3-numpy python3-onnxruntime"
    PYBIN="$PYTHON"
fi
have_pkgs "$PYBIN" || die "numpy أو onnxruntime مش متاحين. جرّب: sudo apt install python3-venv python3-numpy python3-onnxruntime"

if ! "$PYBIN" -c "import gi" >/dev/null 2>&1; then
    warn "   PyGObject (gi) مش ظاهر للبيئة. نافذة الإعدادات محتاجاه: sudo apt install python3-gi gir1.2-gtk-3.0"
fi

if ! "$PYBIN" -c "import piper" >/dev/null 2>&1; then
    say "٢-ب) بنسطّب piper لتشغيل صوتي كريم وميرو"
    pip_pkgs piper-tts \
        || warn "   فشل تسطيب piper. كريم وميرو مش هيشتغلوا، والتمانيات هيفضلوا شغالين."
fi

if ! "$PYBIN" -c "import barq" >/dev/null 2>&1; then
    if [ "${KHALED_NO_BARQ:-0}" = "1" ]; then
        warn "   برق مش هيتسطّب (KHALED_NO_BARQ=1). التشكيل هيبقى براوي لوحده."
    else
        say "٣) بنسطّب مكتبة برق للتشكيل (GPL-3.0، بتتسطّب لوحدها)"
        pip_pkgs barq \
            || "$PYBIN" -m pip install --quiet --user --break-system-packages barq \
            || warn "   فشل تسطيب برق. التشكيل هيشتغل براوي لوحده، وتقدر تسطّبها بعدين: $PYBIN -m pip install barq"
    fi
fi

# ---------------------------------------------------------------------------
# ٣-ب) الأصوات الإنجليزية (RHVoice)
# ---------------------------------------------------------------------------
# بنسطّبها بـpkexec (نافذة كلمة السر الرسومية) بدل ما المستخدم يكتب أوامر.
# وبنختبر بعدها إنها بتولّد صوت فعلًا؛ ولو مش شغالة بنقول بوضوح — المحرك
# بيرجع لـespeak-ng أو للصوت العربي تلقائيًا، فالكلام مش هيقف.
have_rhvoice() { command -v RHVoice-test >/dev/null 2>&1 || command -v rhvoice-test >/dev/null 2>&1; }
rhvoice_works() {
    have_rhvoice || return 1
    _w="$(mktemp /tmp/rhvoice-check-XXXXXX.wav 2>/dev/null)" || return 1
    printf 'test' | RHVoice-test -p bdl -o "$_w" >/dev/null 2>&1 && [ -s "$_w" ]
    _rc=$?
    rm -f "$_w"
    return $_rc
}
EN_NOTE=""
if have_rhvoice; then
    say "٣-ب) أصوات RHVoice الإنجليزية مسطّبة"
else
    say "٣-ب) الأصوات الإنجليزية (RHVoice) — التسطيب مابيسألش، بنقول الأمر وخلاص"
    if [ "${KHALED_INSTALL_RHVOICE:-0}" = "1" ] && command -v pkexec >/dev/null 2>&1; then
        pkexec apt-get install -y rhvoice rhvoice-english >/dev/null 2>&1 || true
    fi
    if have_rhvoice; then
        say "   تم تسطيب RHVoice"
    else
        EN_NOTE="sudo apt install rhvoice rhvoice-english"
        warn "   الأصوات الإنجليزية محتاجة: $EN_NOTE"
        warn "   العربي شغال عادي، والإنجليزي هيشتغل بـespeak-ng لو موجود."
    fi
fi
if have_rhvoice && [ -z "$EN_NOTE" ]; then
    if rhvoice_works; then
        say "   RHVoice بيولّد صوت تمام"
    else
        warn "   RHVoice موجود بس مش بيولّد صوت (غالبًا ناقص rhvoice-english)."
        warn "   المحرك هيرجع لـespeak-ng تلقائي. للإصلاح: sudo apt install --reinstall rhvoice rhvoice-english"
        EN_NOTE="sudo apt install --reinstall rhvoice rhvoice-english"
    fi
fi

# ---------------------------------------------------------------------------
# ٤) speech-dispatcher
# ---------------------------------------------------------------------------
say "٤) بنكتب ملفات speech-dispatcher"
mkdir -p "$CONF_DIR/modules"
sed -e "s|@BASE@|$DATA|g" -e "s|@PYTHON@|$PYBIN|g" \
    "$HERE/sd/sd_say.sh" > "$DATA/sd/sd_say.sh.tmp" && mv "$DATA/sd/sd_say.sh.tmp" "$DATA/sd/sd_say.sh"
chmod +x "$DATA/sd/sd_say.sh"
sed -e "s|@BASE@|$DATA|g" -e "s|@PYTHON@|$PYBIN|g" \
    "$HERE/sd/khaled.conf" > "$CONF_DIR/modules/khaled.conf"

# أصوات جيمناي بتتضاف لو فيه مفتاح
# (لازم نوع قياسي برضه زي باقي الأصوات، والأصوات العربية التمانية واخدة كل
#  الأنواع المتاحة، فجيمناي بياخد الأنواع الفاضية في الإنجليزي)
KEYFILE="$HOME/.config/khaled-ocr/gemini.key"
if [ -n "${GEMINI_API_KEY:-}" ] || [ -f "$KEYFILE" ]; then
    if ! grep -q 'g:Kore' "$CONF_DIR/modules/khaled.conf"; then
        cat >> "$CONF_DIR/modules/khaled.conf" <<'GEM'

# ---- أصوات جيمناي (اتضافت لأن فيه مفتاح Gemini على الجهاز) ----
AddVoice "en" "MALE2"   "g:Kore"
AddVoice "en" "MALE3"   "g:Puck"
AddVoice "en" "FEMALE2" "g:Aoede"
AddVoice "en" "FEMALE3" "g:Charon"
GEM
    fi
fi

# فحص إن الوحدة هتتحمّل فعلًا: sd_generic بيرفض ملف مافيهوش DefaultVoice،
# وبيرفض أي صوت اسمه مش من الأنواع القياسية. لو الملف طلع بايظ بنكتبه من الأول.
CONF_OK=1
grep -qE '^[[:space:]]*DefaultVoice[[:space:]]' "$CONF_DIR/modules/khaled.conf" || CONF_OK=0
grep -qE '^[[:space:]]*AddVoice[[:space:]]+"(ar|en)"[[:space:]]+"(MALE[123]|FEMALE[123]|CHILD_MALE|CHILD_FEMALE)"' "$CONF_DIR/modules/khaled.conf" || CONF_OK=0
if [ "$CONF_OK" -eq 0 ]; then
    warn "   ملف khaled.conf كان ناقص أو بأسماء أصوات مش قياسية — بنعيد كتابته"
    cat > "$CONF_DIR/modules/khaled.conf" <<REPAIR
Debug 0
GenericExecuteSynth "sh $DATA/sd/sd_say.sh \$VOICE \$RATE \$PITCH \$VOLUME \"\$DATA\""
GenericCmdDependency "python3"
GenericLanguage "ar" "ar" "utf-8"
GenericLanguage "en" "en" "utf-8"
AddVoice "ar" "FEMALE1" "ar1"
AddVoice "ar" "MALE1" "ar2"
AddVoice "ar" "FEMALE2" "ar3"
AddVoice "ar" "MALE2" "ar4"
AddVoice "ar" "FEMALE3" "ar5"
AddVoice "ar" "MALE3" "ar6"
AddVoice "ar" "CHILD_FEMALE" "ar7"
AddVoice "ar" "CHILD_MALE" "ar8"
AddVoice "en" "MALE1" "en1"
AddVoice "en" "FEMALE1" "en2"
DefaultVoice "ar1"
REPAIR
fi

SPEECHD_CONF="$CONF_DIR/speechd.conf"

# مسار sd_generic مش ثابت: دبيان/أوبونتو بيحطوه في /usr/lib/speech-dispatcher-modules
# وتوزيعات تانية في /usr/libexec/speech-dispatcher-modules. فبندوّر عليه ونكتبه
# بمسار كامل، زي ما ڤوكسين بيعمل.
SD_DIRS="${KHALED_SD_MODULE_DIRS:-/usr/libexec/speech-dispatcher-modules /usr/lib/speech-dispatcher-modules /usr/local/libexec/speech-dispatcher-modules /usr/local/lib/speech-dispatcher-modules}"
SD_GENERIC=""
for d in $SD_DIRS; do
    if [ -x "$d/sd_generic" ]; then SD_GENERIC="$d/sd_generic"; break; fi
done
if [ -z "$SD_GENERIC" ] && command -v sd_generic >/dev/null 2>&1; then
    SD_GENERIC="$(command -v sd_generic)"
fi

if [ -n "$SD_GENERIC" ]; then
    say "   وحدة speech-dispatcher: $SD_GENERIC"
    ADD_LINE="AddModule \"khaled\" \"$SD_GENERIC\" \"$CONF_DIR/modules/khaled.conf\""
else
    warn "   مش لاقي sd_generic في أي مكان. ده معناه إن speech-dispatcher مش مسطّب."
    warn "   سطّبه: sudo apt install speech-dispatcher   (أو الحزمة المكافئة في توزيعتك)"
    warn "   التسطيب هيكمل والمحرك هيشتغل من الطرفية بـkhaled، بس مش هيظهر في speech-dispatcher."
    ADD_LINE="AddModule \"khaled\" \"sd_generic\" \"$CONF_DIR/modules/khaled.conf\""
fi

# لو المستخدم عنده ملف إعدادات بالفعل (فيه فصيح أو ڤوكسين أو أي حاجة) منلمسوش،
# بنضيف سطرنا بس. ولو مفيش، بنعمل ملف بنفس الشكل المعتاد.
if [ ! -f "$SPEECHD_CONF" ]; then
    {
        echo "# ملف إعدادات speech-dispatcher للمستخدم (اتعمل من خالد للنطق)"
        echo 'Include "/etc/speech-dispatcher/speechd.conf"'
    } > "$SPEECHD_CONF"
fi

# الفحص على سطر AddModule بتاعنا بالتحديد — مش على كلمة khaled، لأنها موجودة
# أصلاً في مسارات بيت المستخدم (مثلاً /home/khaled).
if grep -Eq '^[[:space:]]*AddModule[[:space:]]+"khaled"' "$SPEECHD_CONF"; then
    # كل تسطيب قديم كان بيسيب سطره، وسطرين AddModule معناهم instance للوحدة
    # في سبيتش-دسباتشر: الصوت بيتكرر مرتين أو الوحدة تتحمّل غلط. فبنسيب سطر واحد.
    n_before="$(grep -cE '^[[:space:]]*AddModule[[:space:]]+"khaled"' "$SPEECHD_CONF" || true)"
    cp "$SPEECHD_CONF" "$SPEECHD_CONF.bak-khaled-$(date +%Y%m%d-%H%M%S)" 2>/dev/null || true
    tmp="$(mktemp)"
    ADD_LINE="$ADD_LINE" awk '
        /^[[:space:]]*AddModule[[:space:]]+"khaled"/ {
            if (!done) { print ENVIRON["ADD_LINE"]; done = 1 }
            next
        }
        /^[[:space:]]*DefaultModule[[:space:]]/ { if (dseen++) next }
        { print }
    ' "$SPEECHD_CONF" > "$tmp" && mv "$tmp" "$SPEECHD_CONF"
    if [ "$n_before" -gt 1 ]; then
        say "   كان فيه $n_before سطر AddModule لخالد — سيبنا واحد (ده اللي كان بيخلي الصوت يتكرر)"
    else
        say "   حدّثنا سطر الوحدة في ملف speechd.conf الموجود"
    fi
else
    {
        echo ""
        echo "# خالد للنطق"
        echo "$ADD_LINE"
    } >> "$SPEECHD_CONF"
    say "   ضفنا سطر الوحدة على ملف speechd.conf بتاعك (من غير ما نلمس أي سطر تاني)"
fi

# ---------------------------------------------------------------------------
# ٤-ب) تنظيف: شيل أي سطر LanguageDefaultModule من ملف speechd.conf
# ---------------------------------------------------------------------------
# السطور دي بتربط اللغة بمحرك معيّن مهما كان المحرك المختار، فبتقفل اختيار
# المحرك في أوركا (١.٩.٦ كانت بتحطها لخالد، وفصيح بيحطها هو كمان لما يتسطّب).
# تعريف اللهجات جوه khaled.conf كفاية، فبنشيلها كلها — بعد نسخة احتياطية.
if [ -f "$SPEECHD_CONF" ] && grep -Eq '^[[:space:]]*LanguageDefaultModule[[:space:]]' "$SPEECHD_CONF"; then
    n="$(grep -Ec '^[[:space:]]*LanguageDefaultModule[[:space:]]' "$SPEECHD_CONF")"
    backup="$SPEECHD_CONF.bak-khaled-$(date +%Y%m%d-%H%M%S)"
    cp "$SPEECHD_CONF" "$backup" 2>/dev/null || backup="(تعذر عمل نسخة احتياطية)"
    tmp="$(mktemp)"
    awk '!/^[[:space:]]*LanguageDefaultModule[[:space:]]/' "$SPEECHD_CONF" > "$tmp" \
        && mv "$tmp" "$SPEECHD_CONF"
    say "   شيلنا $n سطر LanguageDefaultModule (كانت بتمنع اختيار محرك تاني)"
    say "   نسخة احتياطية من الملف القديم: $backup"
fi

# ---------------------------------------------------------------------------
# ٤-ج) إصلاح إعداد قديم: voice_lock كان بيفرض صوت واحد على كل الكلام
# ---------------------------------------------------------------------------
# ١.٩.٦ و١.٩.٧ كانوا بيكتبوا "voice_lock": true في إعدادات المحرك، ومعناه إن
# الصوت المختار في النافذة (ar1) يغلب أي صوت تطلبه أوركا — فالتمانينة أصوات
# كلهم بيطلعوا نفس الصوت. بنصلحه مع نسخة احتياطية.
USER_CFG="${XDG_CONFIG_HOME:-$HOME/.config}/khaled/config.json"
# ٢.٩.٢ شالت voice_lock خالص: الصوت المحفوظ من النافذة هو الحاكم، وأوركا مابقتش تأثر.
if [ -f "$USER_CFG" ] && grep -Eq '"voice_lock"' "$USER_CFG"; then
    cp "$USER_CFG" "$USER_CFG.bak-khaled-$(date +%Y%m%d-%H%M%S)" 2>/dev/null || true
    "$PYBIN" - "$USER_CFG" <<'PYCFG'
import json, sys
p = sys.argv[1]
cfg = json.load(open(p, encoding="utf-8"))
if cfg.pop("voice_lock", None) is not None:
    json.dump(cfg, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("   شيلنا voice_lock (بقى الصوت المحفوظ في النافذة هو اللي بيتكلم)")
PYCFG
fi

# ---------------------------------------------------------------------------
# ٤-ج-٢) تنظيف الإعدادات من أي أثر لنسخة ٢.x
# ---------------------------------------------------------------------------
# النسخ ٢.x كتبت voice_en=ryan (صوت Piper) و«بدون تشكيل» ومفاتيح مشغّل.
# ١.٩.٩ مابيعرفهمش، فبنرجّع القيم المسموحة بس.
if [ -f "$USER_CFG" ]; then
    "$PYBIN" - "$USER_CFG" <<'PY'
import json, sys
p = sys.argv[1]
try:
    cfg = json.load(open(p, encoding="utf-8"))
except Exception:
    sys.exit(0)
AR = {"ar1","ar2","ar3","ar4","ar5","ar6","ar7","ar8"}
# كريم وميرو (ar9/ar10) موديلات Piper وصوتهم صناعي — بيتختاروا من النافذة بس،
# ومش بيتحطوا في khaled.conf. لو الإعداد واقف عليهم بنرجّعه لـar1.
EXTRA_AR = {"ar9", "ar10", "kareem", "miro"}
EN = {"en1","en2"}
DI = {"hybrid","barq","rawi"}
ch = []
if cfg.get("voice_ar") in EXTRA_AR:
    ch.append("الصوت العربي %s (كريم/ميرو - صوت صناعي) -> ar1" % cfg.get("voice_ar"))
    cfg["voice_ar"] = "ar1"
if cfg.get("voice_ar") not in AR:
    ch.append("الصوت العربي %s -> ar1" % cfg.get("voice_ar")); cfg["voice_ar"] = "ar1"
if cfg.get("voice_en") not in EN:
    ch.append("الصوت الإنجليزي %s -> en1" % cfg.get("voice_en")); cfg["voice_en"] = "en1"
if str(cfg.get("diacritizer", "hybrid")) not in DI:
    ch.append("التشكيل %s -> hybrid" % cfg.get("diacritizer")); cfg["diacritizer"] = "hybrid"
if str(cfg.get("numbers_lang", "ar")) not in ("ar", "en"):
    ch.append("الأرقام -> ar"); cfg["numbers_lang"] = "ar"
lang = str(cfg.get("language", "auto"))
if lang == "en":
    ch.append("اللغة كانت en (بتودّي العربي لمحرك إنجليزي) -> auto"); lang = "auto"
elif lang not in ("ar", "en", "auto"):
    ch.append("اللغة %s -> auto" % lang); lang = "auto"
cfg["language"] = lang
for k in ("player", "coalesce", "post_gain", "merge_chunks", "voice_lock"):
    if k in cfg:
        cfg.pop(k); ch.append("شيلنا مفتاح %s" % k)
# الجهارة: ٢.٩.٣ بقت خطية بمقياس جديد (١٠٠%% = 2.0). القيم القديمة بتتحوّل:
#   قيمة قديمة 0.0..1.0  -> × ٢  (كانت ١.٠ = المستوى الخام، وبقت ٢.٠ = ١٠٠%%)
#   أي قيمة أكبر من ٤.٠  -> 2.0
vol = cfg.get("volume")
try:
    vol = float(vol)
except (TypeError, ValueError):
    vol = None
if vol is not None:
    if vol > 4.0:
        ch.append("الجهارة %s -> 2.0" % vol); vol = 2.0
    elif vol <= 1.0:
        nv = round(vol * 2.0, 3)
        if abs(nv - vol) > 0.001:
            ch.append("الجهارة %s -> %s (مقياس الجهارة الجديد)" % (vol, nv))
        vol = nv
    cfg["volume"] = vol
sp = cfg.get("speed")
try:
    sp = float(sp)
except (TypeError, ValueError):
    sp = None
if sp is not None and abs(sp - 1.0) > 0.001:
    ch.append("السرعة %s -> 1.0" % sp); cfg["speed"] = 1.0
if ch:
    json.dump(cfg, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    for c in ch:
        print("   " + c)
else:
    print("   مفيش حاجة محتاجة تنضيف.")
PY
fi

# ---------------------------------------------------------------------------
# ٤-د) خلي «khaled» هو المحرك الافتراضي لسبيتش-دسباتشر
# ---------------------------------------------------------------------------
# أوركا لما ميكونش عندها ملف إعدادات بستخدم المحرك الافتراضي (DefaultModule).
# لو ده فصيح، الإنجليزي بيطلع بصوت فصيح مهما عملنا في موديولنا. بنخلي
# الافتراضي khaled — واختيار فصيح من أوركا نفسه بيفضل شغال، لأن أوركا بتبعت
# set_output_module "fasih" صريح لما تختاره.
if grep -Eq '^[[:space:]]*DefaultModule[[:space:]]' "$SPEECHD_CONF"; then
    cur="$(grep -E '^[[:space:]]*DefaultModule[[:space:]]' "$SPEECHD_CONF" | head -1 | awk '{print $2}')"
    if [ "$cur" != "khaled" ]; then
        cp "$SPEECHD_CONF" "$SPEECHD_CONF.bak-khaled-$(date +%Y%m%d-%H%M%S)" 2>/dev/null || true
        tmp="$(mktemp)"
        awk '{ if ($1 == "DefaultModule") { if (!done) { print "DefaultModule khaled"; done = 1 } ; next } print }' \
            "$SPEECHD_CONF" > "$tmp" && mv "$tmp" "$SPEECHD_CONF"
        say "   خلّينا khaled هو المحرك الافتراضي (كان: $cur) — ده اللي بيصلّح الإنجليزي"
    fi
else
    printf '\nDefaultModule khaled\n' >> "$SPEECHD_CONF"
    say "   ضفنا DefaultModule khaled"
fi

# شيل أوامر ٢.x اللي ملفاتها مش موجودة في ١.٩.٩ (كانت هتفضل أوامر مكسورة)
for b in khaled-set khaled-log khaled-test-arabic khaled-test-voices; do rm -f "$BIN/$b"; done

# ---------------------------------------------------------------------------
# ٥) أوامر التشغيل والأيقونة
# ---------------------------------------------------------------------------
say "٥) بنعمل أوامر التشغيل"
cat > "$BIN/khaled" <<EOF
#!/bin/sh
exec "$PYBIN" "$DATA/engine/client.py" "\$@"
EOF
cat > "$BIN/khaled-demo-voices" <<EOF
#!/bin/sh
exec "$PYBIN" "$DATA/engine/voices_demo.py" "\$@"
EOF
cat > "$BIN/khaled-settings" <<EOF
#!/bin/sh
exec "$PYBIN" "$DATA/gui/khaled_settings.py" "\$@"
EOF
cat > "$BIN/khaled-fix" <<EOF
#!/bin/sh
# khaled-fix — بيصلّح إعدادات خالد للنطق كلها في مرة واحدة.
# استخدمه لو الأصوات بقت زي بعض، أو الإنجليزي بيطلع بمحرك تاني، أو الحفظ مش راضي يمشي.
exec "$PYBIN" "$DATA/engine/khaled_fix.py" "\$@"
EOF
chmod +x "$BIN/khaled" "$BIN/khaled-settings" "$BIN/khaled-demo-voices" "$BIN/khaled-fix"

say "٦) بنضيف أيقونة في القائمة"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$APPS"
sed -e "s|@GUI@|$BIN/khaled-settings|g" "$HERE/gui/khaled.desktop" > "$APPS/khaled.desktop"
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APPS" >/dev/null 2>&1 || true

say "٧) بنشغّل الخادم أول مرة وبنعمل اختبار سريع"
# لو فيه خادم قديم شغال من نسخة سابقة، لازم نقفله عشان النسخة الجديدة هي اللي تشتغل
pkill -f "$DATA/engine/daemon.py" 2>/dev/null || true
sleep 0.3
"$PYBIN" "$DATA/engine/client.py" --text "تم تسطيب خالد للنطق بنجاح." \
    --out "${TMPDIR:-/tmp}/khaled-install-test.wav" >/dev/null || \
    warn "الاختبار الأول ماشتغلش. جرّب: khaled --text \"تجربة\" --out /tmp/t.wav"

# ---------------------------------------------------------------------------
# ٨) تأكيد صوتي حقيقي: الموديل الأساسي هو اللي بيتكلم، والجهارة مظبوطة
# ---------------------------------------------------------------------------
say "٨) بنتأكد من الصوت العربي فعليًا"
FIXTXT="ده اختبار الصوت العربي بعد التسطيب."
"$PYBIN" "$DATA/engine/client.py" --voice ar1 --sd-rate 0 --sd-pitch 0 --sd-volume 0 \
    --text "$FIXTXT" --out "${TMPDIR:-/tmp}/khaled-sd-test.wav" 2>&1 | tail -1
"$PYBIN" "$DATA/engine/client.py" --voice ar1 --text "$FIXTXT" \
    --out "${TMPDIR:-/tmp}/khaled-ar1-test.wav" >/dev/null 2>&1
"$PYBIN" - "${TMPDIR:-/tmp}/khaled-sd-test.wav" "${TMPDIR:-/tmp}/khaled-ar1-test.wav" <<'PYCHK'
import sys, wave
import numpy as np
def info(p):
    try:
        with wave.open(p, "rb") as w:
            x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768.0
        rms = float(np.sqrt((x ** 2).mean())) if len(x) else 0.0
        return len(x) * 2, 20 * np.log10(max(rms, 1e-9)), float(np.max(np.abs(x))) if len(x) else 0.0, int(np.sum(np.abs(x) >= 0.999))
    except Exception:
        return None
sd, ref = info(sys.argv[1]), info(sys.argv[2])
if not sd:
    print("   \033[33mمفيش صوت اتولّد من مسار سبيتش-دسباتشر — راجع الرسالة فوق.\033[0m")
else:
    same = ref and abs(sd[0] - ref[0]) / float(ref[0]) <= 0.03
    print("   من مسار سبيتش-دسباتشر: %d بايت | الموديل الأساسي ar1: %d بايت  %s"
          % (sd[0], ref[0] if ref else 0, "✔ نفس الصوت" if same else "✘ مختلف"))
    print("   الجهارة: RMS %.2f dB | القمة %.3f | مقصوص %d" % (sd[1], sd[2], sd[3]))
PYCHK

# سبيتش-دسباتشر بيقرا الإعدادات مرة واحدة وقت ما يشتغل. لو كان شغال من قبل
# التسطيب (وده اللي بيحصل دايمًا لأن أوركا بتفتحه)، مابيعرفش حاجة عن خالد
# وأوركا بترجع تقرا بإسبيك. فبنعيد تشغيله هنا ونتأكد إن الوحدة ظهرت.
say "٩) بنعيد تشغيل سبيتش-دسباتشر ونتأكد إن الوحدة ظهرت"
pkill -u "$(id -u)" speech-dispatcher 2>/dev/null || true
sleep 0.6
(command -v speech-dispatcher >/dev/null 2>&1 && speech-dispatcher >/dev/null 2>&1) || true
sleep 0.8
if command -v spd-say >/dev/null 2>&1; then
    MODS="$(timeout 10 spd-say --list-output-modules 2>/dev/null | tr '\n' ' ' || true)"
    if [ -n "$MODS" ]; then
        say "   الموديولات المتاحة: $MODS"
        case "$MODS" in
            *khaled*) say "   ✔ khaled ظاهر" ;;
            *) warn "   ✘ khaled مش ظاهر. قفل أوركا وافتحها، ولو لسه: pkill -u \$USER speech-dispatcher && speech-dispatcher" ;;
        esac
    else
        warn "   ماقدرتش أقرا قائمة الموديولات (سبيتش-دسباتشر ممكن يكون لسه بيقوم)."
    fi
else
    warn "   spd-say مش موجود — التسطيب كمّل، والمحرك شغال من الطرفية بـkhaled."
fi

cat <<MSG

تم التسطيب — $(head -1 "$HERE/VERSION" 2>/dev/null || echo "khaled-tts 2.10.0"). الخطوات اللي بعده:

  • تجربة من الطرفية:      spd-say -o khaled "أهلاً بيك"
  • تجربة من غير speechd:  khaled --text "أهلاً بيك" --out /tmp/a.wav
  • نافذة الإعدادات:        khaled-settings
  • سماع كل الأصوات:        khaled-demo-voices
  • لو حصلت مشكلة:        khaled-fix   (بيصلّح كل الإعدادات ويعيد تشغيل الخادم)
  • في أوركا:  الإعدادات ← الكلام ← محرك النطق ← اختار «khaled»

  ⚠️ مهم: اقفل أوركا وافتحها من جديد (أو اخرج وادخل من الجلسة) عشان تاخد
     الموديول الجديد. لو قريت بإسبيك بعد التسطيب، ده سببه.

بايثون المستخدم: $PYBIN
${EN_NOTE:+
ملاحظة: الأصوات الإنجليزية محتاجة: $EN_NOTE}

لو spd-say قال إن الوحدة مش موجودة، شغّل: khaled-fix

MSG
