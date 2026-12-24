#!/usr/bin/env python3
"""Tabloza MidiExpander — WebSocket MIDI server (protocollo JZZ-midi-WS).

Espone la porta output «Tabloza Sing» verso browser Tabloza Sing; i byte MIDI
arrivano su una porta ALSA virtuale instradata dal orchestrator verso Tabloza Sing WS.
"""

from __future__ import annotations

import asyncio
import http
import json
import logging
import os
import re
import signal
import sys
import threading
import time
from pathlib import Path

log = logging.getLogger("tabloza.midi.ws")

# Nome vista dal client JZZ.WS (deve coincidere con Tabloza Sing frontend).
JZZ_OUTPUT_NAME = "Tabloza Sing"
# Porta ALSA virtuale (sorgente verso il gateway WS).
WS_ALSA_SOURCE_NAME = "Tabloza Sing"
DEFAULT_WS_PORT = 8765
WS_MIDI_CLIENTS_FILE = Path("/run/tabloza/ws_midi_clients.json")

_midi_out = None
_midi_lock = threading.Lock()
_clients: set[object] = set()
_stop = threading.Event()


def _persist_ws_clients() -> None:
    try:
        WS_MIDI_CLIENTS_FILE.parent.mkdir(parents=True, exist_ok=True)
        WS_MIDI_CLIENTS_FILE.write_text(
            json.dumps({"clients": len(_clients), "ts": time.time()}),
        )
    except OSError:
        pass


def _ws_port() -> int:
    raw = os.environ.get("TABLOZA_MIDI_WS_PORT", str(DEFAULT_WS_PORT))
    try:
        port = int(raw)
    except ValueError:
        port = DEFAULT_WS_PORT
    return max(1, min(65535, port))


def _lyrics_latency_ms() -> dict:
    """Stima latenza end-to-end consigliata per sincronizzare i testi (non il MIDI).

    Include:
    - buffer anti-jitter WS (se attivo)
    - buffer audio (period_size * period_count / sample_rate)
    """
    try:
        from tabloza_common import load_config
        from midi_config import get_ws_jitter_buffer_ms, is_ws_jitter_buffer_enabled
        from synth_config import merge_fluidsynth_config

        cfg = load_config()
        ws_ms = get_ws_jitter_buffer_ms(cfg) if is_ws_jitter_buffer_enabled(cfg) else 0
        fs = merge_fluidsynth_config(cfg.get("fluidsynth") if isinstance(cfg.get("fluidsynth"), dict) else None)
        rate = int(fs.get("sample_rate", 44100)) or 44100
        period_size = int(fs.get("period_size", 1024)) or 1024
        period_count = int(fs.get("period_count", 8)) or 8
        audio_ms = round((period_size * period_count) / rate * 1000)
        total = max(0, int(ws_ms) + int(audio_ms))
        return {
            "latency_ms": total,
            "ws_jitter_ms": int(ws_ms),
            "audio_buffer_ms": int(audio_ms),
        }
    except Exception:
        return {"latency_ms": 0, "ws_jitter_ms": 0, "audio_buffer_ms": 0}


def _info_payload() -> str:
    latency = _lyrics_latency_ms()
    info = {
        "inputs": [],
        "outputs": [JZZ_OUTPUT_NAME],
        **latency,
    }
    try:
        from ws_control import capability

        # Annuncia il protocollo di controllo (docs/PROTOCOLLO-CONTROLLO-WSS.md): senza
        # questa chiave il sito nasconde i controlli.
        info["tabloza"] = capability()
    except Exception as exc:  # noqa: BLE001
        log.warning("Capacità di controllo non annunciata: %s", exc)
    return json.dumps({"info": info})


def _init_midi_out() -> bool:
    global _midi_out
    from rtmidi_compat import is_usable_python_rtmidi, make_midi_out, rtmidi_diagnostic

    if not is_usable_python_rtmidi():
        log.error("python-rtmidi non disponibile — %s", rtmidi_diagnostic())
        return False
    with _midi_lock:
        if _midi_out is not None:
            return True
        try:
            out = make_midi_out()
            out.open_virtual_port(WS_ALSA_SOURCE_NAME)
            _midi_out = out
            log.info("Porta ALSA virtuale «%s» aperta per WebSocket MIDI", WS_ALSA_SOURCE_NAME)
            return True
        except Exception as exc:
            log.error("Impossibile aprire porta MIDI WS: %s", exc)
            return False


def _close_midi_out() -> None:
    global _midi_out
    with _midi_lock:
        if _midi_out is None:
            return
        try:
            _midi_out.close_port()
        except Exception:
            pass
        _midi_out = None


def _send_midi_bytes(payload: list[int]) -> None:
    if not payload:
        return
    data = [int(b) & 0xFF for b in payload]
    with _midi_lock:
        if _midi_out is None:
            return
        try:
            _midi_out.send_message(data)
            from activity_status import touch_midi_activity

            touch_midi_activity()
        except Exception as exc:
            log.warning("Invio MIDI WS → ALSA fallito: %s", exc)


def _handle_message(raw: str) -> None:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return
    _handle_midi_data(data)


def _handle_midi_data(data) -> None:
    if not isinstance(data, dict):
        return
    if data.get("id") != JZZ_OUTPUT_NAME:
        return
    midi = data.get("midi")
    if not isinstance(midi, dict):
        return
    payload = midi.get("midi")
    if isinstance(payload, list):
        _send_midi_bytes(payload)


def _is_control(data) -> bool:
    from ws_control import is_control_message

    return is_control_message(data)


async def _handle_control_message(websocket, data: dict) -> None:
    """Controllo (volume, gain, compressione): comandi bloccanti fuori dal loop asyncio."""
    from ws_control import handle_control

    loop = asyncio.get_running_loop()
    reply, broadcast = await loop.run_in_executor(None, handle_control, data)
    payload = json.dumps(reply)
    await websocket.send(payload)
    if broadcast:
        status_only = dict(reply["tabloza"])
        status_only.pop("req", None)
        others = json.dumps({"tabloza": status_only})
        for client in list(_clients):
            if client is websocket:
                continue
            try:
                await client.send(others)
            except Exception:  # noqa: BLE001 - client già chiuso
                pass


async def _client_handler(websocket) -> None:
    peer = getattr(websocket, "remote_address", None)
    log.info("Client WSS connesso da %s", peer)
    _clients.add(websocket)
    _persist_ws_clients()
    try:
        await websocket.send(_info_payload())
        async for message in websocket:
            if isinstance(message, bytes):
                try:
                    message = message.decode("utf-8")
                except UnicodeDecodeError:
                    continue
            try:
                data = json.loads(message)
            except json.JSONDecodeError:
                continue
            if _is_control(data):
                await _handle_control_message(websocket, data)
            else:
                _handle_midi_data(data)
    except Exception as exc:
        log.debug("Client WSS disconnesso: %s", exc)
    finally:
        _clients.discard(websocket)
        _persist_ws_clients()


_SETUP_HTML = """<!DOCTYPE html>
<html lang="it">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Tabloza MidiExpander — Setup WSS</title>
  <style>
    body {{ font-family: "DM Sans", system-ui, sans-serif; margin: 0; padding: 2rem 1rem; line-height: 1.5; color: #fafafa; background: radial-gradient(36rem 26rem at 8% -8%, rgb(45 212 191 / 0.14), transparent 70%), #07070b; min-height: 100vh; box-sizing: border-box; }}
    main {{ max-width: 40rem; margin: 0 auto; }}
    main::before {{ content: ""; display: block; height: 3px; border-radius: 2px; margin-bottom: 1.5rem; background: linear-gradient(90deg, #ff3d8b, #ffc233, #22d3ee, #7c5cff, #34d399); }}
    .brand {{ font-family: "Outfit", system-ui, sans-serif; font-weight: 800; font-size: 1.5rem; letter-spacing: -0.01em; margin: 0 0 1rem; }}
    .brand span {{ color: #2dd4bf; }}
    h1 {{ font-size: 1.25rem; }}
    p {{ color: rgb(228 228 231 / 0.72); }}
    .ok {{ color: #2dd4bf; font-weight: 700; }}
    code {{ color: #fafafa; }}
    a {{ color: #2dd4bf; }}
    .buttons {{ display: flex; gap: 0.75rem; margin-top: 1.5rem; flex-wrap: wrap; }}
    .btn {{ display: inline-block; padding: 0.7rem 1.25rem; border-radius: 10px; font-weight: 700; font-size: 1rem; font-family: inherit; text-decoration: none; cursor: pointer; }}
    .btn-primary {{ background: #2dd4bf; color: #07070b; border: none; }}
    .btn-secondary {{ background: transparent; color: #2dd4bf; border: 1px solid rgb(45 212 191 / 0.5); }}
  </style>
</head>
<body>
<main>
  <p class="brand">tabloza <span>midiexpander</span></p>
  <h1>Certificato WSS accettato</h1>
  <p class="ok">Porta {port} pronta per Tabloza Sing (<code>wss://{host}:{port}</code>).</p>
  <p>Chiudi questa scheda e torna al Display su tabloza.live. Se il browser lo chiede, consenti anche <strong>Rete locale</strong> per tabloza.live.</p>
  <div class="buttons">
    <button type="button" class="btn btn-primary" onclick="closeTab()">Chiudi e torna a Tabloza</button>
    <a class="btn btn-secondary" href="http://{host}/">Impostazioni MidiExpander</a>
  </div>
  <script>
    function closeTab() {{
      window.close();
      setTimeout(function () {{ location.href = "https://tabloza.live"; }}, 300);
    }}
  </script>
</main>
</body>
</html>"""


def _setup_page_body() -> bytes:
    port = _ws_port()
    try:
        from tabloza_common import MDNS_NAME

        host = MDNS_NAME
    except Exception:
        host = "tabloza-me.local"
    return _SETUP_HTML.format(port=port, host=host).encode("utf-8")


# Origini ammesse per il WebSocket MIDI: le pagine Tabloza (anche attraverso il ponte di
# Companion/onScreen, che inoltra i byte senza toccarli), sviluppo locale/LAN e client
# nativi senza header Origin. Una pagina qualsiasi aperta da un browser in LAN non può
# più suonare sull'expander. TABLOZA_WS_ALLOW_ANY_ORIGIN=1 disattiva il controllo.
_ORIGIN_ALLOWED = re.compile(
    r"^(?:"
    r"https://(?:[a-z0-9-]+\.)*tabloza\.live"
    r"|https?://(?:localhost|127\.0\.0\.1|\[::1\]|[a-z0-9-]+\.local"
    r"|10\.\d{1,3}\.\d{1,3}\.\d{1,3}"
    r"|192\.168\.\d{1,3}\.\d{1,3}"
    r"|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})"
    r"|file://"
    r")(?::\d{1,5})?/?$",
    re.IGNORECASE,
)


def origin_allowed(origin: str | None) -> bool:
    if os.environ.get("TABLOZA_WS_ALLOW_ANY_ORIGIN") == "1":
        return True
    if origin is None or origin == "":
        return True
    return bool(_ORIGIN_ALLOWED.match(origin.strip()))


def _rejected_origin(headers) -> str | None:
    """Origin della richiesta di upgrade se NON ammessa, altrimenti None."""
    origin = headers.get("Origin") if headers is not None else None
    if origin_allowed(origin):
        return None
    log.warning("Connessione WSS rifiutata: Origin non ammessa %r", origin)
    return origin


def _is_websocket_upgrade(headers) -> bool:
    if headers is None:
        return False
    upgrade = (headers.get("Upgrade") or "").lower()
    return upgrade == "websocket"


def _make_process_request():
    """Compat websockets 12 (path, headers) e 13+ (connection, request → Response)."""
    import websockets

    ver = tuple(int(x) for x in websockets.__version__.split(".")[:2])

    if ver >= (13, 0):
        from websockets.datastructures import Headers
        from websockets.http11 import Response

        async def process_request(connection, request):
            path = (getattr(request, "path", None) or "/").split("?", 1)[0]
            req_headers = getattr(request, "headers", None)
            if _is_websocket_upgrade(req_headers) and _rejected_origin(req_headers) is not None:
                return Response(403, "Forbidden", Headers(), b"Origin non ammessa\n")
            if path not in ("/", "/setup"):
                return None
            if _is_websocket_upgrade(req_headers):
                return None
            body = _setup_page_body()
            headers = Headers()
            headers["Content-Type"] = "text/html; charset=utf-8"
            headers["Cache-Control"] = "no-store"
            return Response(200, "OK", headers, body)

        return process_request

    async def process_request(path, request_headers):
        path = (path or "/").split("?", 1)[0]
        if _is_websocket_upgrade(request_headers) and _rejected_origin(request_headers) is not None:
            return (http.HTTPStatus.FORBIDDEN, [], b"Origin non ammessa\n")
        if path not in ("/", "/setup"):
            return None
        if _is_websocket_upgrade(request_headers):
            return None
        body = _setup_page_body()
        return (
            http.HTTPStatus.OK,
            [
                ("Content-Type", "text/html; charset=utf-8"),
                ("Cache-Control", "no-store"),
            ],
            body,
        )

    return process_request


async def _run_server(port: int) -> None:
    import websockets

    from tls_utils import load_ssl_context

    ssl_context = load_ssl_context()
    process_request = _make_process_request()
    async with websockets.serve(
        _client_handler,
        "0.0.0.0",
        port,
        ssl=ssl_context,
        process_request=process_request,
        ping_interval=20,
        ping_timeout=20,
        max_size=2**20,
    ):
        log.info(
            "WebSocket MIDI (WSS) in ascolto su 0.0.0.0:%d (JZZ output «%s»)",
            port,
            JZZ_OUTPUT_NAME,
        )
        # Non `await asyncio.Future()`: il SIGTERM imposta solo _stop e il
        # server non terminava mai (systemd attendeva 90 s e poi SIGKILL,
        # rallentando aggiornamenti e riavvii).
        while not _stop.is_set():
            await asyncio.sleep(0.5)


def _run_loop(port: int) -> None:
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(_run_server(port))
    finally:
        loop.close()


def ws_server_status() -> dict:
    port = _ws_port()
    return {
        "active": _midi_out is not None and not _stop.is_set(),
        "port": port,
        "tls": True,
        "scheme": "wss",
        "setup_path": "/setup",
        "output_name": JZZ_OUTPUT_NAME,
        "alsa_source": WS_ALSA_SOURCE_NAME,
        "clients": len(_clients),
    }


def _midi_init_loop() -> None:
    """Apre la porta ALSA virtuale in background (non blocca l'avvio WSS)."""
    while not _stop.is_set():
        if _init_midi_out():
            return
        time.sleep(2)


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    )
    sys.path.insert(0, str(Path(__file__).resolve().parent))

    port = _ws_port()
    try:
        from tls_utils import ensure_tls_certificate

        ensure_tls_certificate()
    except Exception as exc:
        log.error("Certificato TLS non disponibile: %s", exc)
        return 1

    threading.Thread(target=_midi_init_loop, daemon=True, name="tabloza-midi-ws-init").start()

    def _shutdown(*_args):
        log.info("Arresto server WebSocket MIDI…")
        _stop.set()
        _close_midi_out()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    try:
        _run_loop(port)
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        log.error("Server WSS terminato: %s", exc)
        return 1
    finally:
        _shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
