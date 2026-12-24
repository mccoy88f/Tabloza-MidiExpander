#!/bin/bash
# Tabloza MidiExpander — ripristina la password del pannello web.
# Uso (da SSH o dal terminale del Pi):  sudo tabloza-reset-password [nuova-password]
# Senza argomento torna alla password predefinita «tabloza».
set -euo pipefail

INSTALL_DIR="${TABLOZA_INSTALL_DIR:-/opt/tabloza}"
NEW_PASSWORD="${1:-tabloza}"

if [ "$(id -u)" -ne 0 ]; then
  echo "Serve sudo: sudo tabloza-reset-password [nuova-password]" >&2
  exit 1
fi
if [ "${#NEW_PASSWORD}" -lt 4 ]; then
  echo "La password deve avere almeno 4 caratteri." >&2
  exit 1
fi

PYTHON="${INSTALL_DIR}/venv/bin/python3"
[ -x "$PYTHON" ] || PYTHON="python3"

TABLOZA_NEW_PASSWORD="$NEW_PASSWORD" PYTHONPATH="${INSTALL_DIR}/src" "$PYTHON" - <<'PY'
import os
from tabloza_common import change_password
change_password(os.environ["TABLOZA_NEW_PASSWORD"])
PY

if [ "$#" -eq 0 ]; then
  echo "Password del pannello ripristinata a quella predefinita: tabloza"
else
  echo "Password del pannello aggiornata."
fi
echo "Cambiala dal pannello in Sistema → Sicurezza."
