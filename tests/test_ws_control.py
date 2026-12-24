#!/usr/bin/env python3
"""Test del compressore audio e del protocollo di controllo WSS (docs/PROTOCOLLO-CONTROLLO-WSS.md)."""

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
_TMP = tempfile.TemporaryDirectory(prefix="tabloza-wsctl-")
os.environ.setdefault("TABLOZA_DATA_DIR", str(Path(_TMP.name) / "data"))
Path(os.environ["TABLOZA_DATA_DIR"]).mkdir(parents=True, exist_ok=True)
os.environ.setdefault("TABLOZA_CONSOLE_LOG", str(Path(_TMP.name) / "console.log"))
sys.path.insert(0, str(ROOT / "src"))

if "alsaaudio" not in sys.modules:
    try:
        import alsaaudio  # noqa: F401
    except ImportError:
        _alsa = MagicMock()

        class _ALSAAudioError(Exception):
            pass

        _alsa.ALSAAudioError = _ALSAAudioError
        sys.modules["alsaaudio"] = _alsa

import audio_compressor as ac  # noqa: E402
import ws_control as wc  # noqa: E402


class TestCompressor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ladspa = Path(self.tmp.name) / "ladspa"
        self.ladspa.mkdir()
        self.conf = Path(self.tmp.name) / "conf.d" / "60-tabloza-compressor.conf"
        self.patches = [
            patch.object(ac, "LADSPA_DIR", self.ladspa),
            patch.object(ac, "ALSA_CONF_FILE", self.conf),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def _install_plugins(self):
        for name in ac._REQUIRED_PLUGINS:
            (self.ladspa / name).write_bytes(b"")

    def test_normalize(self):
        self.assertEqual(ac.normalize_compression("MEDIUM"), "medium")
        self.assertEqual(ac.normalize_compression(None), "off")
        self.assertEqual(ac.normalize_compression("ultra"), "off")

    def test_off_is_direct(self):
        self.assertEqual(ac.output_device_for("off", "plughw:1,0"), "plughw:1,0")
        self.assertFalse(self.conf.exists())

    def test_without_plugins_falls_back_to_direct(self):
        self.assertEqual(ac.output_device_for("min", "plughw:1,0"), "plughw:1,0")

    def test_preset_writes_conf_and_returns_pcm(self):
        self._install_plugins()
        self.assertEqual(ac.output_device_for("medium", "plughw:1,0"), "tabloza_comp_medium")
        text = self.conf.read_text()
        for level in ("min", "medium", "max"):
            self.assertIn(f"pcm.tabloza_comp_{level} {{", text)
        self.assertIn('slave.pcm "plughw:1,0"', text)
        self.assertIn("type plug\n        slave.pcm", text)  # conversione float → scheda
        self.assertIn("controls [ 0.5 15 250 -6 2 3 2 ]", text)  # min
        self.assertIn("controls [ 0 -1 0.1 ]", text)  # limiter

    def test_rejects_quote_in_device(self):
        self._install_plugins()
        self.assertEqual(ac.output_device_for("min", 'hw:1"x'), 'hw:1"x')
        self.assertFalse(self.conf.exists())


class TestControlProtocol(unittest.TestCase):
    STATUS = {"volume": 85, "compression": "off"}

    def _msg(self, **body):
        return {"tabloza": {"v": 1, **body}}

    def test_is_control(self):
        self.assertTrue(wc.is_control_message({"tabloza": {"op": "get"}}))
        self.assertFalse(wc.is_control_message({"id": "Tabloza Sing", "midi": {}}))
        self.assertFalse(wc.is_control_message({"tabloza": "x"}))

    @patch("ws_control.build_status", return_value=STATUS)
    def test_get_returns_status_with_req(self, _st):
        reply, broadcast = wc.handle_control(self._msg(op="get", req="a1"))
        self.assertEqual(reply["tabloza"]["op"], "status")
        self.assertEqual(reply["tabloza"]["req"], "a1")
        self.assertEqual(reply["tabloza"]["status"], self.STATUS)
        self.assertFalse(broadcast)

    def test_wrong_version(self):
        reply, _ = wc.handle_control({"tabloza": {"v": 2, "op": "get"}})
        self.assertEqual(reply["tabloza"]["code"], "bad_request")

    def test_unknown_key_rejected_before_applying(self):
        with patch.dict(wc._SETTERS, {"volume": MagicMock()}) as setters:
            reply, _ = wc.handle_control(self._msg(op="set", set={"volume": 50, "password": "x"}))
            setters["volume"].assert_not_called()
        self.assertEqual(reply["tabloza"]["code"], "bad_request")

    @patch("ws_control.build_status", return_value=STATUS)
    def test_set_volume_applies_and_broadcasts(self, _st):
        fake = MagicMock()
        with patch.dict(wc._SETTERS, {"volume": fake}):
            reply, broadcast = wc.handle_control(self._msg(op="set", set={"volume": 70}))
        fake.assert_called_once_with(70)
        self.assertEqual(reply["tabloza"]["op"], "status")
        self.assertTrue(broadcast)

    def test_volume_validation(self):
        for bad in (-1, 101, "70", True, None):
            with self.assertRaises(wc.ControlError):
                wc._apply_volume(bad)

    def test_compression_busy_while_playing(self):
        with patch("ws_control._midi_active", return_value=True), \
                patch("audio_compressor.compression_available", return_value=True), \
                patch("tabloza_common.load_config", return_value={"fluidsynth": {"compression": "off"}}):
            with self.assertRaises(wc.ControlError) as ctx:
                wc._apply_compression("min")
        self.assertEqual(ctx.exception.code, "busy_playing")

    def test_compression_unavailable_without_plugins(self):
        with patch("ws_control._midi_active", return_value=False), \
                patch("audio_compressor.compression_available", return_value=False), \
                patch("tabloza_common.load_config", return_value={"fluidsynth": {"compression": "off"}}):
            with self.assertRaises(wc.ControlError) as ctx:
                wc._apply_compression("max")
        self.assertEqual(ctx.exception.code, "unavailable")

    def test_compression_same_value_is_noop(self):
        with patch("tabloza_common.load_config", return_value={"fluidsynth": {"compression": "min"}}), \
                patch("midi_utils.trigger_orchestrator_reload_fluidsynth") as reload:
            wc._apply_compression("min")
        reload.assert_not_called()

    def test_compression_applies_and_reloads(self):
        saved = {}
        with patch("ws_control._midi_active", return_value=False), \
                patch("audio_compressor.compression_available", return_value=True), \
                patch("tabloza_common.load_config", return_value={"fluidsynth": {"compression": "off"}}), \
                patch("tabloza_common.save_config", side_effect=saved.update), \
                patch("midi_utils.trigger_orchestrator_reload_fluidsynth", return_value=True) as reload:
            wc._apply_compression("medium")
        self.assertEqual(saved["fluidsynth"]["compression"], "medium")
        reload.assert_called_once()

    def test_midi_active_window(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as fh:
            fh.write(str(time.time()))
        try:
            with patch("activity_status.MIDI_ACTIVITY_FILE", Path(fh.name)):
                self.assertTrue(wc._midi_active())
            Path(fh.name).write_text(str(time.time() - 60))
            with patch("activity_status.MIDI_ACTIVITY_FILE", Path(fh.name)):
                self.assertFalse(wc._midi_active())
        finally:
            os.unlink(fh.name)

    def test_info_payload_announces_control(self):
        import midi_ws_server as ws

        with patch("midi_ws_server._lyrics_latency_ms", return_value={"latency_ms": 10}):
            info = json.loads(ws._info_payload())["info"]
        self.assertEqual(info["tabloza"]["control"], 1)
        self.assertEqual(info["latency_ms"], 10)


class TestSynthConfigCompression(unittest.TestCase):
    def test_default_off_and_normalized(self):
        from synth_config import merge_fluidsynth_config

        self.assertEqual(merge_fluidsynth_config({})["compression"], "off")
        self.assertEqual(merge_fluidsynth_config({"compression": "MAX"})["compression"], "max")
        self.assertEqual(merge_fluidsynth_config({"compression": "boh"})["compression"], "off")


if __name__ == "__main__":
    unittest.main()
