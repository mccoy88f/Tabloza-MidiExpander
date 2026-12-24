#!/usr/bin/env bash
# Tabloza MidiExpander — Installer
# https://github.com/mccoy88f/Tabloza-MidiExpander
set -euo pipefail

REPO_URL="https://github.com/mccoy88f/Tabloza-MidiExpander.git"
INSTALL_DIR="/opt/tabloza"
DATA_DIR="/var/lib/tabloza"
SOUNDFONTS_DIR="${DATA_DIR}/soundfonts"
CONFIG_FILE="${DATA_DIR}/config.json"
AUTH_FILE="${DATA_DIR}/auth.json"
DEFAULT_PASSWORD="tabloza"
HOSTNAME="tabloza-me"
HOTSPOT_SSID="Tabloza-MidiExpander"
HOTSPOT_IP="192.168.4.1"
HOTSPOT_PASSWORD="tabloza-hotspot"
SECRET_FILE="${DATA_DIR}/secret.key"

log()  { echo -e "\033[1;32m[Tabloza]\033[0m $*"; }
warn() { echo -e "\033[1;33m[Tabloza]\033[0m $*"; }
die()  { echo -e "\033[1;31m[Tabloza] ERRORE:\033[0m $*" >&2; exit 1; }

# Se l'installazione si interrompe dopo aver fermato i servizi (apt, pip, rete…),
# li riavvia comunque: prima il pannello restava spento fino a un intervento via SSH.
SERVICES_STOPPED=0
_restore_services_on_error() {
    local rc=$?
    if [[ $rc -ne 0 && "${SERVICES_STOPPED}" -eq 1 ]]; then
        warn "Installazione interrotta (exit ${rc}) — riavvio i servizi Tabloza con il codice presente"
        systemctl start tabloza-orchestrator tabloza-web tabloza-midi-ws 2>/dev/null || true
    fi
}
trap _restore_services_on_error EXIT

[[ $EUID -eq 0 ]] || die "Esegui come root: curl -fsSL ... | sudo bash"

# La cwd può essere invalida se l'utente ha lanciato l'installer dopo tabloza-uninstall
# da dentro /opt/tabloza (getcwd: cannot access parent directories).
cd / || cd /root || true

# --- Verifica piattaforma ---
[[ "$(uname -m)" == "aarch64" ]] || die "Richiesto Raspberry Pi OS 64-bit (aarch64)."

if [[ -f /etc/os-release ]]; then
    # shellcheck source=/dev/null
    source /etc/os-release
    [[ "${ID:-}" == "raspbian" || "${ID:-}" == "debian" ]] || warn "OS non verificato (${ID:-unknown}). Procedo comunque."
else
    die "Impossibile rilevare il sistema operativo."
fi

PI_MODEL=""
if [[ -f /proc/device-tree/model ]]; then
    PI_MODEL="$(tr -d '\0' < /proc/device-tree/model)"
    log "Rilevato: ${PI_MODEL}"
    if [[ "${PI_MODEL,,}" == *"raspberry pi 3"* ]]; then
        warn "Raspberry Pi 3: supporto limitato. Pi 4/5 consigliati per bassa latenza."
    fi
fi

# --- Bootstrap git (prima di tutto: sblocca /opt/tabloza) ---
log "Bootstrap git..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq git curl

mkdir -p "${INSTALL_DIR}"
if [[ -d "${INSTALL_DIR}/.git" ]]; then
    log "Aggiornamento sorgenti esistenti..."
    git -C "${INSTALL_DIR}" checkout -f main 2>/dev/null || true
    # Mai cancellare l'installazione se GitHub non risponde: senza rete anche il
    # clone fallirebbe e il Pi resterebbe senza software.
    git -C "${INSTALL_DIR}" fetch origin main \
        || die "Impossibile contattare GitHub — installazione esistente lasciata invariata. Riprova quando la rete funziona."
    git -C "${INSTALL_DIR}" reset --hard origin/main
    git -C "${INSTALL_DIR}" clean -fd
elif [[ -z "$(ls -A "${INSTALL_DIR}" 2>/dev/null)" ]]; then
    log "Download sorgenti da GitHub..."
    git clone --depth 1 -b main "${REPO_URL}" "${INSTALL_DIR}"
else
    # Installazione senza git (es. aggiornamento da ZIP): clone a parte e scambio solo a clone riuscito.
    log "Download sorgenti da GitHub (installazione senza git)..."
    rm -rf "${INSTALL_DIR}.new"
    git clone --depth 1 -b main "${REPO_URL}" "${INSTALL_DIR}.new" \
        || die "Impossibile scaricare da GitHub — installazione esistente lasciata invariata."
    rm -rf "${INSTALL_DIR}.old"
    mv "${INSTALL_DIR}" "${INSTALL_DIR}.old"
    mv "${INSTALL_DIR}.new" "${INSTALL_DIR}"
    rm -rf "${INSTALL_DIR}.old"
fi

# --- Dipendenze ---
# Ferma i servizi Python prima di apt: un upgrade di python3 a runtime
# provoca "Failed to import encodings module" e può lasciare il sistema a metà.
log "Arresto servizi Tabloza prima di apt..."
SERVICES_STOPPED=1
systemctl stop tabloza-web tabloza-orchestrator tabloza-midi-ws 2>/dev/null || true

log "Installazione dipendenze..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq || warn "apt-get update fallito — proseguo con la cache locale"
if ! apt-get install -y -qq \
    fluidsynth fluid-soundfont-gm \
    avahi-daemon avahi-utils \
    network-manager dnsmasq-base \
    python3 python3-flask python3-bcrypt python3-venv python3-pip \
    alsa-utils \
    libasound2-dev \
    openssl; then
    warn "apt-get install fallito — tentativo riparazione pacchetti..."
    apt-get -y -f install || true
    dpkg --configure -a || true
    apt-get install -y -qq \
        fluidsynth fluid-soundfont-gm \
        avahi-daemon avahi-utils \
        network-manager dnsmasq-base \
        python3 python3-flask python3-bcrypt python3-venv python3-pip \
        alsa-utils \
        libasound2-dev \
        openssl \
        || die "Dipendenze non installabili — ripara Python con: apt-get install --reinstall python3 python3-minimal"
fi

# Verifica runtime Python prima di continuare
if ! python3 -c "import encodings, flask, bcrypt" 2>/dev/null; then
    warn "Python incompleto dopo apt — reinstallazione minima..."
    apt-get install --reinstall -y -qq python3 python3-minimal python3-flask python3-bcrypt || true
    python3 -c "import encodings" || die "Python ancora rotto (encodings). Da console: apt-get install --reinstall python3 python3-minimal && reboot"
fi

# Compressione dell'uscita (opzionale): plugin LADSPA SC4 + limiter. Senza, il pannello mostra
# la compressione come non disponibile e FluidSynth suona diretto sulla scheda.
apt-get install -y -qq swh-plugins 2>/dev/null \
    || warn "swh-plugins non installato — compressione dell'uscita non disponibile"

# Bluetooth ascolto opzionale (A2DP via Pulse/PipeWire)
apt-get install -y -qq bluez pulseaudio-utils wireplumber 2>/dev/null \
    || warn "bluez/pulseaudio-utils non installati — uscita Bluetooth non disponibile"
apt-get install -y -qq libspa-0.2-bluetooth 2>/dev/null \
    || warn "libspa-0.2-bluetooth non installato — A2DP potrebbe non funzionare"
if ! apt-get install -y -qq pipewire-pulse pipewire 2>/dev/null; then
    apt-get install -y -qq pulseaudio 2>/dev/null \
        || warn "Pulse/PipeWire non installato — uscita Bluetooth non disponibile"
fi
systemctl enable bluetooth 2>/dev/null || true
systemctl start bluetooth 2>/dev/null || true
rfkill unblock bluetooth 2>/dev/null || true

# PipeWire per utente pi (Lite headless) + servizi root che parlano al suo Pulse
if id pi >/dev/null 2>&1; then
    loginctl enable-linger pi 2>/dev/null || true
    # Senza seat grafico logind riporta "online" (non "active"): WirePlumber non
    # avvia il monitor BlueZ → manca UUID Audio Source → br-connection-profile-unavailable.
    mkdir -p /etc/wireplumber/wireplumber.conf.d
    cat > /etc/wireplumber/wireplumber.conf.d/51-disable-bluez-seat-monitoring.conf <<'EOF'
# Headless / linger: avvia sempre il monitor BlueZ (A2DP Source).
wireplumber.profiles = {
  main = {
    monitor.bluez.seat-monitoring = disabled
  }
}
EOF
    sudo -u pi XDG_RUNTIME_DIR=/run/user/"$(id -u pi)" systemctl --user enable --now pipewire pipewire-pulse wireplumber 2>/dev/null || true
    sudo -u pi XDG_RUNTIME_DIR=/run/user/"$(id -u pi)" systemctl --user restart wireplumber 2>/dev/null || true
    PI_UID="$(id -u pi)"
    mkdir -p /etc/systemd/system/tabloza-web.service.d
    mkdir -p /etc/systemd/system/tabloza-orchestrator.service.d
    cat > /etc/systemd/system/tabloza-web.service.d/pulse.conf <<EOF
[Service]
Environment=PULSE_SERVER=unix:/run/user/${PI_UID}/pulse/native
Environment=XDG_RUNTIME_DIR=/run/user/${PI_UID}
EOF
    cat > /etc/systemd/system/tabloza-orchestrator.service.d/pulse.conf <<EOF
[Service]
Environment=PULSE_SERVER=unix:/run/user/${PI_UID}/pulse/native
Environment=XDG_RUNTIME_DIR=/run/user/${PI_UID}
EOF
    usermod -aG audio,bluetooth pi 2>/dev/null || true
fi

# pip solo se il modulo manca: senza rete un pip install inutile faceva fallire
# l'aggiornamento (set -e) a servizi già fermi.
python3 -c "import alsaaudio" 2>/dev/null \
    || python3 -m pip install --break-system-packages pyalsaaudio 2>/dev/null \
    || python3 -m pip install pyalsaaudio
python3 -c "import websockets, sys; sys.exit(int(websockets.__version__.split('.')[0]) < 12)" 2>/dev/null \
    || python3 -m pip install --break-system-packages 'websockets>=12.0' 2>/dev/null \
    || python3 -m pip install 'websockets>=12.0'
log "Installazione python-rtmidi (gateway Tabloza Buffer)..."
python3 -m pip uninstall -y rtmidi rtmidi-python 2>/dev/null || true
if apt-get install -y python3-rtmidi 2>/dev/null; then
    log "python-rtmidi da pacchetto apt"
else
    python3 -m pip install --break-system-packages 'python-rtmidi>=1.4.9' 2>/dev/null \
        || python3 -m pip install 'python-rtmidi>=1.4.9'
fi
python3 -c "
import sys
sys.path.insert(0, '${INSTALL_DIR}/src')
from rtmidi_compat import is_usable_python_rtmidi, rtmidi_diagnostic
if not is_usable_python_rtmidi():
    print('ERRORE python-rtmidi:', rtmidi_diagnostic(), file=sys.stderr)
    sys.exit(1)
print('python-rtmidi OK')
" || warn "python-rtmidi non verificato — gateway MIDI potrebbe non avviarsi"

# FluidSynth di sistema (pacchetto fluid-soundfont-gm) confligge con Tabloza.
log "Disabilito FluidSynth di sistema..."
for unit in fluidsynth fluidsynth.service; do
    systemctl stop "$unit" 2>/dev/null || true
    systemctl disable "$unit" 2>/dev/null || true
    systemctl mask "$unit" 2>/dev/null || true
done
# Su Debian/Raspberry Pi OS fluidsynth.service è un'unità *utente*
# (/usr/lib/systemd/user), abilitata per tutti: il mask di sistema sopra non la
# tocca e partiva a ogni login, occupando il jack e il sequencer ALSA.
systemctl --global mask fluidsynth.service 2>/dev/null || true
for uid in $(loginctl list-users --no-legend 2>/dev/null | awk '{print $1}'); do
    user="$(id -nu "$uid" 2>/dev/null)" || continue
    sudo -u "$user" XDG_RUNTIME_DIR="/run/user/${uid}" \
        systemctl --user stop fluidsynth.service 2>/dev/null || true
done
pkill -f '/usr/share/sounds/sf3/default-GM' 2>/dev/null || true
pkill -f '/usr/share/sounds/sf2/FluidR3_GM' 2>/dev/null || true
for unit in nginx apache2 lighttpd; do
    systemctl stop "$unit" 2>/dev/null || true
    systemctl disable "$unit" 2>/dev/null || true
    systemctl mask "$unit" 2>/dev/null || true
done

# NetworkManager (ipv4.method=shared, hotspot fallback) lancia da sé il binario
# dnsmasq per servire DHCP/DNS ai client dell'AP — richiede solo dnsmasq-base
# (installato sopra). Un dnsmasq.service di sistema già attivo occuperebbe le
# stesse porte (53/67) e farebbe fallire silenziosamente il DHCP dell'hotspot:
# il client si associa alla rete WiFi ma non riceve un IP valido, quindi non
# raggiunge né l'IP (192.168.4.1) né tabloza-me.local.
log "Disabilito eventuale dnsmasq di sistema (serve solo il binario per l'hotspot NetworkManager)..."
systemctl stop dnsmasq 2>/dev/null || true
systemctl disable dnsmasq 2>/dev/null || true
systemctl mask dnsmasq 2>/dev/null || true

# --- Directory dati persistenti ---
log "Configurazione directory dati in ${DATA_DIR}..."
mkdir -p "${SOUNDFONTS_DIR}"

# --- rtpmidid (da GitHub, non nei repo Pi OS) ---
log "Installazione rtpmidid..."
bash "${INSTALL_DIR}/scripts/install-rtpmidid.sh"

# --- Config persistente ---
if [[ ! -f "${CONFIG_FILE}" ]]; then
    log "Creazione configurazione predefinita..."
    cat > "${CONFIG_FILE}" <<'EOF'
{
  "active_soundfont": "",
  "default_soundfont": "",
  "volume": 100,
  "fluidsynth": {
    "audio_driver": "alsa",
    "audio_device": "plughw:0,0",
    "sample_rate": 44100,
    "period_size": 1024,
    "period_count": 8,
    "gain": 2.0,
    "alsa_card": 0,
    "alsa_mixer_control": "PCM",
    "audio_preset": "stable",
    "polyphony": 256,
    "reverb": true,
    "chorus": true,
    "dynamic_sample_loading": false,
    "reverb_effect": {
      "room_size": 0.7,
      "damp": 0.15,
      "width": 0.8,
      "level": 0.5
    },
    "chorus_effect": {
      "nr": 3,
      "level": 0.6,
      "speed": 0.2,
      "depth": 4.25
    }
  },
  "midi": {
    "jitter_buffer_ms": 25,
    "jitter_buffer_enabled": true,
    "rtp_midi_timestamps_enabled": true,
    "ws_jitter_buffer_ms": 25,
    "ws_jitter_buffer_enabled": true,
    "sysex_bank_auto": true,
    "bank_select": "gs"
  }
}
EOF
fi

python3 <<PY
import json
from pathlib import Path
p = Path("${CONFIG_FILE}")
if p.is_file():
    cfg = json.loads(p.read_text())
    midi = cfg.get("midi") if isinstance(cfg.get("midi"), dict) else {}
    changed = False
    if "jitter_buffer_ms" not in midi:
        midi["jitter_buffer_ms"] = 25
        changed = True
    if "jitter_buffer_enabled" not in midi:
        midi["jitter_buffer_enabled"] = True
        changed = True
    if "bank_select" not in midi:
        midi["bank_select"] = "gs"
        changed = True
    if "sysex_bank_auto" not in midi:
        midi["sysex_bank_auto"] = True
        changed = True
    if "rtp_midi_timestamps_enabled" not in midi:
        midi["rtp_midi_timestamps_enabled"] = True
        changed = True
    if "ws_jitter_buffer_ms" not in midi:
        midi["ws_jitter_buffer_ms"] = 25
        changed = True
    if "ws_jitter_buffer_enabled" not in midi:
        midi["ws_jitter_buffer_enabled"] = True
        changed = True
    if changed:
        cfg["midi"] = midi
        p.write_text(json.dumps(cfg, indent=2) + "\n")
PY

log "Configurazione rtpmidid da config Tabloza..."
bash "${INSTALL_DIR}/scripts/configure-rtpmidid.sh"

if [[ ! -f "${AUTH_FILE}" ]]; then
    log "Impostazione password predefinita: ${DEFAULT_PASSWORD}"
    HASH=$(python3 -c "import bcrypt; print(bcrypt.hashpw(b'${DEFAULT_PASSWORD}', bcrypt.gensalt()).decode())")
    echo "{\"password_hash\": \"${HASH}\"}" > "${AUTH_FILE}"
    chmod 600 "${AUTH_FILE}"
fi

if [[ ! -f "${SECRET_FILE}" ]]; then
    log "Generazione secret key Flask..."
    python3 -c "import secrets; print(secrets.token_hex(32))" > "${SECRET_FILE}"
    chmod 600 "${SECRET_FILE}"
fi

# --- Hostname e mDNS (tabloza-me.local) ---
log "Configurazione hostname ${HOSTNAME} (mDNS: ${HOSTNAME}.local)..."
hostnamectl set-hostname "${HOSTNAME}"
sed -i "s/127.0.1.1.*/127.0.1.1\t${HOSTNAME}/" /etc/hosts 2>/dev/null || \
    echo -e "127.0.1.1\t${HOSTNAME}" >> /etc/hosts
systemctl enable avahi-daemon
systemctl restart avahi-daemon
bash "${INSTALL_DIR}/scripts/configure-avahi.sh" "${INSTALL_DIR}"

# --- MIDI GPIO UART: funzione pianificata (non attiva) ---
warn "MIDI GPIO fisico: funzione pianificata, non ancora attiva."
warn "Vedi docs/TODO.md — per ora solo RTP-MIDI (rtpmidid)."

# --- NetworkManager hotspot fallback ---
log "Configurazione WiFi hotspot fallback..."
bash "${INSTALL_DIR}/scripts/configure-network.sh" "${HOTSPOT_SSID}" "${HOTSPOT_IP}" "${HOTSPOT_PASSWORD}"

# --- Permessi audio real-time ---
log "Configurazione priorità audio real-time..."
bash "${INSTALL_DIR}/scripts/configure-audio-rt.sh"
install -m 644 "${INSTALL_DIR}/config/modules-load/tabloza.conf" /etc/modules-load.d/tabloza.conf
modprobe snd-seq 2>/dev/null || true

# --- Volume ALSA iniziale (jack cuffie) ---
if command -v amixer >/dev/null; then
    log "Impostazione volume ALSA iniziale..."
    python3 -c "
import sys
sys.path.insert(0, '${INSTALL_DIR}/src')
from tabloza_common import load_config
from audio_utils import apply_output_volume
cfg = load_config()
ok, detail = apply_output_volume(cfg.get('volume', 100), cfg)
print('ALSA:', detail if ok else 'non disponibile — ' + detail)
" || warn "Volume ALSA non impostato (mixer assente o card diversa)"
fi

# --- Comandi di sistema ---
log "Installazione comandi tabloza-test e tabloza-uninstall..."
install -m 755 "${INSTALL_DIR}/scripts/tabloza-test.sh"      /usr/local/bin/tabloza-test
install -m 755 "${INSTALL_DIR}/scripts/tabloza-uninstall.sh"  /usr/local/bin/tabloza-uninstall
install -m 755 "${INSTALL_DIR}/scripts/tabloza-update.sh"    /usr/local/bin/tabloza-update
install -m 755 "${INSTALL_DIR}/scripts/tabloza-reset-password.sh" /usr/local/bin/tabloza-reset-password

# --- Servizi systemd ---
log "Certificato TLS locale (WSS MIDI :8765)..."
python3 -c "
import sys
sys.path.insert(0, '${INSTALL_DIR}/src')
from tls_utils import ensure_tls_certificate
ensure_tls_certificate()
print('TLS OK')
" || die "Generazione certificato TLS fallita"

log "Installazione servizi systemd..."
install -m 644 "${INSTALL_DIR}/systemd/rtpmidid.service"        /etc/systemd/system/rtpmidid.service
install -m 644 "${INSTALL_DIR}/systemd/tabloza-orchestrator.service" /etc/systemd/system/tabloza-orchestrator.service
install -m 644 "${INSTALL_DIR}/systemd/tabloza-web.service"     /etc/systemd/system/tabloza-web.service
install -m 644 "${INSTALL_DIR}/systemd/tabloza-wifi.service"    /etc/systemd/system/tabloza-wifi.service
install -m 644 "${INSTALL_DIR}/systemd/tabloza-lan.service"     /etc/systemd/system/tabloza-lan.service
install -m 644 "${INSTALL_DIR}/systemd/tabloza-midi-ws.service" /etc/systemd/system/tabloza-midi-ws.service

systemctl daemon-reload
systemctl enable rtpmidid tabloza-orchestrator tabloza-web tabloza-wifi tabloza-lan tabloza-midi-ws
systemctl restart rtpmidid tabloza-orchestrator tabloza-web tabloza-wifi tabloza-lan tabloza-midi-ws

# systemctl restart su più unit insieme a volte non fa ripartire tabloza-web
# se un'altra unit (es. tabloza-midi-ws, arresto più lento per via del server
# WebSocket) impiega più tempo a fermarsi: verifica esplicitamente e riprova.
for _i in $(seq 1 10); do
    systemctl is-active --quiet tabloza-web && break
    systemctl start tabloza-web 2>/dev/null || true
    sleep 2
done
systemctl is-active --quiet tabloza-web \
    || warn "tabloza-web non risulta attivo dopo il riavvio — controlla: journalctl -u tabloza-web"

# --- Permessi ---
chown -R root:root "${INSTALL_DIR}"
chmod -R 755 "${INSTALL_DIR}"
chown -R root:root "${DATA_DIR}"
chmod 755 "${DATA_DIR}"
chmod 755 "${SOUNDFONTS_DIR}"

log ""
log "============================================"
log "  Installazione completata!"
log "============================================"
log ""
log "  Web UI:    http://${HOSTNAME}.local"
log "  WSS MIDI:  wss://${HOSTNAME}.local:8765  (setup: https://${HOSTNAME}.local:8765/setup)"
log "  mDNS:      ${HOSTNAME}.local"
log "  Hotspot:   ${HOTSPOT_SSID} → http://${HOTSPOT_IP}"
log "  Hotspot PW: ${HOTSPOT_PASSWORD}"
log "  Web login: ${DEFAULT_PASSWORD} (predefinita; se l'hai cambiata resta la tua — reset: sudo tabloza-reset-password)"
log ""
log "  Riavvia con: sudo reboot"
log "  Test:       sudo tabloza-test"
log "============================================"
