#!/bin/bash
# Tabloza MidiExpander — controllo UX delle pagine web (versione vanilla delle regole di
# tools/ux-lint di Tabloza.live). Esce con 1 se trova:
#   - dialoghi nativi: confirm( alert( prompt(
#   - colori esadecimali fuori da tokens.css (eccezione: <meta name="theme-color">)
#   - emoji o simboli pittografici in HTML, JS e traduzioni
#   - zoom bloccato (user-scalable=no) fuori dal kiosk del display 4.3"
#   - sfocature diverse da quelle dei token (--tz-blur-bar/veil/cover)
set -u
cd "$(dirname "$0")/../src/web/static" || exit 2
fail=0
report() { echo "ux-check: $1"; fail=1; }

hits=$(grep -nE '(^|[^A-Za-z_.])(window\.)?(confirm|alert|prompt)\(' ./*.js ./*.html | grep -vE 'function (confirm|alert|prompt)')
[ -n "$hits" ] && report "dialoghi nativi (usa confirmDialog/toast):"$'\n'"$hits"

hits=$(grep -nE '#[0-9a-fA-F]{3,8}\b' ./*.css ./*.html ./*.js | grep -v '^./tokens.css:' | grep -v 'name="theme-color"' | grep -vE '#i-[a-z-]+')
[ -n "$hits" ] && report "colori esadecimali fuori da tokens.css:"$'\n'"$hits"

hits=$(python3 - <<'PY'
import pathlib, unicodedata
for f in sorted(pathlib.Path(".").glob("*.[hj][ts]*")):
    if f.suffix not in (".html", ".js"):
        continue
    for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
        bad = sorted({c for c in line if ord(c) >= 0x1F000 or (ord(c) > 0x2100 and unicodedata.category(c) == "So")})
        if bad:
            print(f"./{f}:{i}: {''.join(bad)}")
PY
)
[ -n "$hits" ] && report "emoji/simboli (usa le icone Phosphor di icons.svg):"$'\n'"$hits"

hits=$(grep -n 'user-scalable=no' ./*.html | grep -v '^./kiosk.html:')
[ -n "$hits" ] && report "zoom bloccato:"$'\n'"$hits"

hits=$(grep -nE 'blur\([0-9]' ./*.css ./*.html | grep -v '^./tokens.css:')
[ -n "$hits" ] && report "sfocatura fuori dai token:"$'\n'"$hits"

[ "$fail" -eq 0 ] && echo "ux-check: ok"
exit "$fail"
