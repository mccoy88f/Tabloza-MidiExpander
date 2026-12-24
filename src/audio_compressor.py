"""Tabloza — compressore/limiter sull'uscita di FluidSynth (LADSPA via ALSA).

FluidSynth non ha un limiter interno: nei brani con molte voci la somma satura. Con la
compressione attiva FluidSynth suona su un PCM ALSA `tabloza_comp_<preset>` che passa per
SC4 (compressore) + Fast Lookahead Limiter (tetto −1 dB) prima della scheda scelta.

Predefinito: spento (uscita diretta). Cambiare preset richiede di riaprire l'uscita di
FluidSynth (2–3 s di silenzio). Protocollo: docs/PROTOCOLLO-CONTROLLO-WSS.md.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

log = logging.getLogger("tabloza.compressor")

COMPRESSION_LEVELS = ("off", "min", "medium", "max")
DEFAULT_COMPRESSION = "off"

LADSPA_DIR = Path(os.environ.get("TABLOZA_LADSPA_DIR", "/usr/lib/ladspa"))
ALSA_CONF_FILE = Path(
    os.environ.get("TABLOZA_COMPRESSOR_ALSA_CONF", "/etc/alsa/conf.d/60-tabloza-compressor.conf")
)
_REQUIRED_PLUGINS = ("sc4_1882.so", "fast_lookahead_limiter_1913.so")

# SC4: RMS/peak, attacco ms, rilascio ms, soglia dB, rapporto 1:n, knee dB, makeup dB
PRESETS: dict[str, tuple[float, ...]] = {
    "min": (0.5, 15, 250, -6, 2, 3, 2),
    "medium": (0.5, 10, 200, -12, 3, 3, 4),
    "max": (0.5, 5, 150, -18, 5, 3, 7),
}
# Fast Lookahead Limiter: guadagno ingresso dB, tetto dB, rilascio s
LIMITER = (0, -1, 0.1)


def normalize_compression(value) -> str:
    level = str(value or "").strip().lower()
    return level if level in COMPRESSION_LEVELS else DEFAULT_COMPRESSION


def compression_available() -> bool:
    """Plugin LADSPA installati (pacchetto swh-plugins)."""
    return all((LADSPA_DIR / name).is_file() for name in _REQUIRED_PLUGINS)


def pcm_name(level: str) -> str:
    return f"tabloza_comp_{level}"


def _fmt(values) -> str:
    return " ".join(f"{v:g}" for v in values)


def render_alsa_config(slave_device: str) -> str:
    lines = [
        "# Generato da Tabloza MidiExpander (audio_compressor.py) — non modificare a mano.",
        f"# Uscita: {slave_device}",
    ]
    for level, sc4 in PRESETS.items():
        name = pcm_name(level)
        lines += [
            f"pcm.{name} {{",
            "    type plug",
            f'    slave.pcm "{name}_chain"',
            "}",
            f"pcm.{name}_chain {{",
            "    type ladspa",
            # LADSPA lavora in float: lo stadio plug converte verso il formato della scheda
            # (con hw:N,0 diretto ALSA risponde "Slave PCM not usable").
            "    slave.pcm {",
            "        type plug",
            f'        slave.pcm "{slave_device}"',
            "    }",
            f'    path "{LADSPA_DIR}"',
            "    playback_plugins [",
            f"        {{ label sc4 input {{ controls [ {_fmt(sc4)} ] }} }}",
            f"        {{ label fastLookaheadLimiter input {{ controls [ {_fmt(LIMITER)} ] }} }}",
            "    ]",
            "}",
        ]
    return "\n".join(lines) + "\n"


def write_alsa_config(slave_device: str) -> bool:
    """Scrive i PCM dei preset puntati sull'uscita reale. False se non possibile."""
    if '"' in slave_device or "\n" in slave_device:
        return False
    content = render_alsa_config(slave_device)
    try:
        if ALSA_CONF_FILE.is_file() and ALSA_CONF_FILE.read_text() == content:
            return True
        ALSA_CONF_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = ALSA_CONF_FILE.with_suffix(".tmp")
        tmp.write_text(content)
        os.replace(tmp, ALSA_CONF_FILE)
        return True
    except OSError as exc:
        log.warning("Configurazione compressore non scritta: %s", exc)
        return False


def output_device_for(level: str, resolved_device: str) -> str:
    """PCM su cui deve suonare FluidSynth: il preset se attivo e disponibile, altrimenti diretto."""
    level = normalize_compression(level)
    if level == "off":
        return resolved_device
    if not compression_available():
        log.warning("Compressione «%s» richiesta ma plugin LADSPA assenti: uscita diretta", level)
        return resolved_device
    if not write_alsa_config(resolved_device):
        return resolved_device
    return pcm_name(level)
