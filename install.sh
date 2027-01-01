#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# محرك النطق العربي «خالد» — المُنزِّل (البديل الأسرع)
#
# الطريقة الكاملة (موصى بها) — من مجلد جديد:
#   mkdir -p ~/khaled-install && cd ~/khaled-install \
#     && curl -LO https://github.com/khaledalsharqaawy/khaled-tts/releases/download/v2.10.4/khaled-tts-2.10.4-full.tar.gz \
#     && tar xzf khaled-tts-2.10.4-full.tar.gz \
#     && bash khaled-tts-2.10.4/install.sh
#
# البديل الأسرع (هذا السكربت):
#   curl -fsSL https://raw.githubusercontent.com/khaledalsharqaawy/khaled-tts/main/install.sh | bash
#
# هذا السكربت مُنزِّل فقط: ينزّل الحزمة الكاملة من صفحة الإصدارات إلى مجلد مؤقت
# خاص به، ويتحقق من بصمتها، ويفك ضغطها، ثم يشغّل سكربت التسطيب الأصلي الذي بداخلها.
# لا يحتاج sudo، وكل شيء يُثبَّت داخل مجلد المستخدم.
# ---------------------------------------------------------------------------
set -euo pipefail

OWNER="khaledalsharqaawy"
REPO="khaled-tts"
VERSION="2.10.4"
TAG="v${VERSION}"
ASSET="khaled-tts-${VERSION}-full.tar.gz"
URL="https://github.com/${OWNER}/${REPO}/releases/download/${TAG}/${ASSET}"
SHA256="5ab04ad6a69486af3cfd5989eebe36a46a16f521b038a481361b57bbb97dbc67"

say()  { printf '\033[1m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[33mتنبيه: %s\033[0m\n' "$*"; }
die()  { printf '\033[31mخطأ: %s\033[0m\n' "$*" >&2; exit 1; }

for cmd in curl tar; do
  command -v "$cmd" >/dev/null 2>&1 || die "الأمر «$cmd» غير مثبت. ثبّته أولًا."
done
command -v python3 >/dev/null 2>&1 || die "الأمر «python3» غير مثبت. ثبّته أولًا."

WORKDIR="$(mktemp -d)"
trap 'rm -rf "$WORKDIR"' EXIT

say "١) تنزيل الحزمة الكاملة ${VERSION} (نحو ١٦٧ ميجابايت)"
curl -fL --retry 3 --retry-delay 2 --progress-bar \
     -o "${WORKDIR}/${ASSET}" "$URL" \
  || die "فشل التنزيل من: $URL"

say "٢) التحقق من بصمة الملف"
if command -v sha256sum >/dev/null 2>&1; then
  ACTUAL="$(sha256sum "${WORKDIR}/${ASSET}" | awk '{print $1}')"
  [ "$ACTUAL" = "$SHA256" ] || die "البصمة غير مطابقة. المتوقع: $SHA256 — والناتج: $ACTUAL"
  say "   البصمة مطابقة."
else
  warn "الأمر sha256sum غير متاح، تم تخطي التحقق من البصمة."
fi

say "٣) فك الضغط"
tar xzf "${WORKDIR}/${ASSET}" -C "$WORKDIR" || die "فشل فك الضغط."

SRC_DIR="$(find "$WORKDIR" -maxdepth 3 -type f -name install.sh -printf '%h\n' | head -n 1)"
[ -n "$SRC_DIR" ] || die "لم أجد سكربت التسطيب داخل الحزمة."

say "٤) تشغيل التسطيب من: ${SRC_DIR}"
cd "$SRC_DIR"
bash ./install.sh

say "تم التسطيب."
cat <<'MSG'

الخطوات التالية:
  • مهم: اقفل أوركا وافتحها من جديد لتأخذ الوحدة الجديدة.
  • تجربة سريعة:        spd-say -o khaled "أهلاً بك"
  • نافذة الإعدادات:     khaled-settings
  • سماع كل الأصوات:     khaled-demo-voices
  • في أوركا:           الإعدادات ← الكلام ← محرك النطق ← «khaled»
  • لو ظهرت مشكلة:      khaled-fix
MSG
