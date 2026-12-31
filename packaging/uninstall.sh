#!/usr/bin/env bash
# إزالة محرك خالد للنطق.
set -uo pipefail

DATA="${XDG_DATA_HOME:-$HOME/.local/share}/khaled"
CONF_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/speech-dispatcher"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"

echo "بنوقف الخادم لو شغال…"
pkill -f "khaled/engine/daemon.py" 2>/dev/null || true

echo "بنشيل الملفات…"
rm -rf "$DATA"
rm -f "$HOME/.local/bin/khaled" "$HOME/.local/bin/khaled-settings" "$HOME/.local/bin/khaled-demo-voices" "$HOME/.local/bin/khaled-fix"
rm -f "$APPS/khaled.desktop"
rm -f "$CONF_DIR/modules/khaled.conf"

# بنشيل سطر الوحدة بتاعنا بس. ممنوع نستخدم grep -v 'khaled' لأن الكلمة دي
# موجودة في مسارات بيت المستخدم (مثلاً /home/khaled) وهنمسح إعدادات تانية.
if [ -f "$CONF_DIR/speechd.conf" ]; then
    tmp="$(mktemp)"
    awk '
        /^[[:space:]]*AddModule[[:space:]]+"khaled"/ { next }
        /^[[:space:]]*LanguageDefaultModule[[:space:]]+"[^"]*"[[:space:]]+"khaled"/ { next }
        /^# خالد للنطق$/ { next }
        { lines[++n] = $0 }
        END {
            while (n > 0 && lines[n] ~ /^[[:space:]]*$/) n--
            for (i = 1; i <= n; i++) print lines[i]
        }
    ' "$CONF_DIR/speechd.conf" > "$tmp" && mv "$tmp" "$CONF_DIR/speechd.conf"
fi

echo "اتشال. إعداداتك المحفوظة في $HOME/.config/khaled سايبها زي ما هي."
echo "لو عايز تشيلها كمان:  rm -rf $HOME/.config/khaled"
echo "وأعد تشغيل speech-dispatcher:  pkill -u \$USER speech-dispatcher ; speech-dispatcher"
