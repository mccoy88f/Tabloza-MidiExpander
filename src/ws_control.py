"""Tabloza — messaggi di controllo sul WebSocket MIDI (protocollo v1).

Contratto: docs/PROTOCOLLO-CONTROLLO-WSS.md. Solo impostazioni non distruttive:
volume uscita, gain SoundFont, compressione, stato.
"""

from __future__ import annotations

import logging
import time

log = logging.getLogger("tabloza.ws.control")

PROTOCOL_VERSION = 1
MIDI_PLAYING_WINDOW_SEC = 3.0
_MAX_REQ_LEN = 32


class ControlError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def capability() -> dict:
    """Blocco `info.tabloza` annunciato alla connessione."""
    from tabloza_common import get_version

    return {"control": PROTOCOL_VERSION, "version": get_version()}


def is_control_message(data) -> bool:
    return isinstance(data, dict) and isinstance(data.get("tabloza"), dict)


def _midi_active() -> bool:
    from activity_status import MIDI_ACTIVITY_FILE

    try:
        last = float(MIDI_ACTIVITY_FILE.read_text().strip())
    except (OSError, ValueError):
        return False
    return (time.time() - last) <= MIDI_PLAYING_WINDOW_SEC


def build_status() -> dict:
    from audio_compressor import compression_available
    from fluidsynth_client import read_soundfont_state
    from synth_config import MAX_SYNTH_GAIN, MIN_SYNTH_GAIN, merge_fluidsynth_config
    from tabloza_common import get_version, load_config

    config = load_config()
    fs = merge_fluidsynth_config(config.get("fluidsynth"))
    sf_state = read_soundfont_state()
    return {
        "version": get_version(),
        "engine_running": _engine_running(),
        "soundfont": sf_state.get("loaded") or "",
        "soundfont_loading": bool(sf_state.get("loading")),
        "output": fs.get("audio_device", ""),
        "volume": int(config.get("volume", 100)),
        "sf_gain": fs["gain"],
        "sf_gain_min": MIN_SYNTH_GAIN,
        "sf_gain_max": MAX_SYNTH_GAIN,
        "compression": fs["compression"],
        "compression_available": compression_available(),
        "midi_active": _midi_active(),
    }


def _engine_running() -> bool:
    try:
        from activity_status import get_audio_activity

        return bool(get_audio_activity().get("fluidsynth_running"))
    except Exception:  # noqa: BLE001 - lo stato non deve mai far cadere la connessione
        return False


def _apply_volume(value) -> None:
    from audio_utils import apply_output_volume
    from midi_utils import trigger_orchestrator_apply_volume
    from tabloza_common import load_config, save_config

    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100:
        raise ControlError("bad_request", "volume deve essere un numero 0-100")
    vol = int(round(value))
    config = load_config()
    config["volume"] = vol
    save_config(config)
    apply_output_volume(vol, config)
    if not trigger_orchestrator_apply_volume():
        raise ControlError("unavailable", "Orchestratore non attivo")


def _apply_sf_gain(value) -> None:
    from midi_utils import trigger_orchestrator_apply_volume
    from synth_config import merge_fluidsynth_config, normalize_synth_gain
    from tabloza_common import load_config, save_config

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ControlError("bad_request", "sf_gain deve essere un numero")
    fs = merge_fluidsynth_config(load_config().get("fluidsynth"))
    fs["gain"] = normalize_synth_gain(value)
    save_config({"fluidsynth": fs})
    if not trigger_orchestrator_apply_volume():
        raise ControlError("unavailable", "Orchestratore non attivo")


def _apply_compression(value) -> None:
    from audio_compressor import COMPRESSION_LEVELS, compression_available
    from midi_utils import trigger_orchestrator_reload_fluidsynth
    from synth_config import merge_fluidsynth_config
    from tabloza_common import load_config, save_config

    if value not in COMPRESSION_LEVELS:
        raise ControlError("bad_request", f"compression deve essere uno di {', '.join(COMPRESSION_LEVELS)}")
    fs = merge_fluidsynth_config(load_config().get("fluidsynth"))
    if fs["compression"] == value:
        return
    if value != "off" and not compression_available():
        raise ControlError("unavailable", "Plugin del compressore non installati sul MidiExpander")
    if _midi_active():
        raise ControlError("busy_playing", "Il cambio di compressione si applica tra un brano e l'altro")
    fs["compression"] = value
    save_config({"fluidsynth": fs})
    if not trigger_orchestrator_reload_fluidsynth():
        raise ControlError("unavailable", "Orchestratore non attivo")


_SETTERS = {
    "volume": _apply_volume,
    "sf_gain": _apply_sf_gain,
    "compression": _apply_compression,
}


def handle_control(data: dict) -> tuple[dict, bool]:
    """Gestisce un messaggio `{"tabloza": {...}}`.

    Ritorna (risposta, broadcast): broadcast=True se lo stato è cambiato e va inviato
    anche agli altri client collegati.
    """
    msg = data.get("tabloza") or {}
    req = msg.get("req")
    req = req[:_MAX_REQ_LEN] if isinstance(req, str) else None

    def reply(body: dict) -> dict:
        out = {"v": PROTOCOL_VERSION, **body}
        if req is not None:
            out["req"] = req
        return {"tabloza": out}

    try:
        if msg.get("v") != PROTOCOL_VERSION:
            raise ControlError("bad_request", f"Versione protocollo non supportata (attesa {PROTOCOL_VERSION})")
        op = msg.get("op")
        if op == "get":
            return reply({"op": "status", "status": build_status()}), False
        if op == "set":
            changes = msg.get("set")
            if not isinstance(changes, dict) or not changes:
                raise ControlError("bad_request", "set vuoto o non valido")
            unknown = sorted(set(changes) - set(_SETTERS))
            if unknown:
                raise ControlError("bad_request", f"Chiavi non supportate: {', '.join(unknown)}")
            for key, value in changes.items():
                _SETTERS[key](value)
            log.info("Controllo WSS applicato: %s", changes)
            return reply({"op": "status", "status": build_status()}), True
        raise ControlError("bad_request", "op sconosciuta")
    except ControlError as exc:
        return reply({"op": "error", "code": exc.code, "error": exc.message}), False
    except Exception as exc:  # noqa: BLE001
        log.exception("Errore controllo WSS: %s", exc)
        return reply({"op": "error", "code": "internal", "error": "Errore interno"}), False
