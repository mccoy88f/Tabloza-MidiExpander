#!/usr/bin/env python3
"""Test di sicurezza e robustezza: auth/kiosk, login, SoundFont, Wi-Fi, WSS Origin, script."""

import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent

# Ambiente isolato PRIMA di importare i moduli (leggono i percorsi all'import).
_TMP = tempfile.TemporaryDirectory(prefix="tabloza-test-")
_DATA = Path(_TMP.name) / "data"
_DATA.mkdir()
os.environ["TABLOZA_DATA_DIR"] = str(_DATA)
os.environ["TABLOZA_CONSOLE_LOG"] = str(Path(_TMP.name) / "console.log")
os.environ["TABLOZA_UPDATE_STATUS"] = str(Path(_TMP.name) / "update_status.json")
os.environ["TABLOZA_WIFI_CONNECT_LOCK"] = str(Path(_TMP.name) / "wifi-connecting")

sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "src" / "web"))

if "alsaaudio" not in sys.modules:
    try:
        import alsaaudio  # noqa: F401
    except ImportError:
        _alsa = MagicMock()

        class _ALSAAudioError(Exception):
            pass

        _alsa.ALSAAudioError = _ALSAAudioError
        sys.modules["alsaaudio"] = _alsa

try:
    import flask  # noqa: F401
    import bcrypt  # noqa: F401
    HAVE_FLASK = True
except ImportError:  # pragma: no cover - ambiente senza dipendenze web
    HAVE_FLASK = False

REMOTE = {"REMOTE_ADDR": "192.168.1.50"}
LOCAL = {"REMOTE_ADDR": "127.0.0.1"}


@unittest.skipUnless(HAVE_FLASK, "flask/bcrypt non installati")
class TestWebAuth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import app as web_app
        from tabloza_common import change_password

        cls.web = web_app
        change_password("segreta")
        web_app.app.config["TESTING"] = True

    def setUp(self):
        self.web._LOGIN_FAILURES.clear()
        self.client = self.web.app.test_client()

    def test_api_requires_login_from_remote(self):
        res = self.client.get("/api/soundfonts", environ_base=REMOTE)
        self.assertEqual(res.status_code, 401)

    def test_local_display_needs_no_login(self):
        res = self.client.get("/api/soundfonts", environ_base=LOCAL)
        self.assertEqual(res.status_code, 200)

    def test_error_responses_carry_translatable_code(self):
        res = self.client.get("/api/soundfonts", environ_base=REMOTE)
        self.assertEqual(res.get_json()["code"], "auth_required")
        res = self.client.post("/api/volume", json={"volume": 500}, environ_base=LOCAL)
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.get_json()["code"], "volume_range")

    def test_status_cache_and_invalidation(self):
        from unittest.mock import patch

        self.web.invalidate_status_cache()
        with patch.object(self.web, "_build_status", return_value={"ok": 1}) as build:
            self.client.get("/api/status", environ_base=LOCAL)
            self.client.get("/api/status", environ_base=LOCAL)
            self.assertEqual(build.call_count, 1)  # secondo giro dalla cache
            self.client.post("/api/volume", json={"volume": 500}, environ_base=LOCAL)
            self.client.get("/api/status", environ_base=LOCAL)
            self.assertEqual(build.call_count, 2)  # una modifica svuota la cache
        self.web.invalidate_status_cache()

    def test_pages_get_version_in_asset_urls(self):
        from tabloza_common import get_version

        for url, env in (("/", REMOTE), ("/setup/sing", REMOTE), ("/kiosk", LOCAL)):
            res = self.client.get(url, environ_base=env)
            self.assertEqual(res.status_code, 200, url)
            html = res.get_data(as_text=True)
            self.assertNotIn("__V__", html, url)
            self.assertIn(f"?v={get_version()}", html, url)
            self.assertIn("no-cache", res.headers.get("Cache-Control", ""), url)

    def test_kiosk_from_remote_redirects_to_login(self):
        res = self.client.get("/kiosk", environ_base=REMOTE)
        self.assertEqual(res.status_code, 302)
        self.assertIn("/?next=/kiosk", res.headers["Location"])
        # e soprattutto NON autentica la sessione
        self.assertEqual(self.client.get("/api/soundfonts", environ_base=REMOTE).status_code, 401)

    def test_old_kiosk_session_flag_no_longer_authenticates(self):
        with self.client.session_transaction() as sess:
            sess["kiosk"] = True
        self.assertEqual(self.client.get("/api/soundfonts", environ_base=REMOTE).status_code, 401)

    def test_kiosk_from_local_display_is_served(self):
        res = self.client.get("/kiosk", environ_base=LOCAL)
        self.assertEqual(res.status_code, 200)

    def test_every_api_route_requires_auth(self):
        public = {"/api/version", "/api/tls/certificate", "/api/auth/login",
                  "/api/auth/logout", "/api/auth/check"}
        for rule in self.web.app.url_map.iter_rules():
            path = rule.rule
            if not path.startswith("/api/") or path in public:
                continue
            view = self.web.app.view_functions[rule.endpoint]
            # require_auth usa functools.wraps: il wrapper ha __wrapped__
            self.assertTrue(hasattr(view, "__wrapped__"), f"{path} senza @require_auth")

    def test_login_wrong_password_is_400_not_401(self):
        res = self.client.post("/api/auth/login", json={"password": "no"}, environ_base=REMOTE)
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.get_json()["code"], "wrong_password")

    def test_login_non_string_password(self):
        res = self.client.post("/api/auth/login", json={"password": 123}, environ_base=REMOTE)
        self.assertEqual(res.status_code, 400)

    def test_login_rate_limited_after_failures(self):
        for _ in range(self.web.LOGIN_MAX_FAILURES):
            self.client.post("/api/auth/login", json={"password": "no"}, environ_base=REMOTE)
        res = self.client.post("/api/auth/login", json={"password": "segreta"}, environ_base=REMOTE)
        self.assertEqual(res.status_code, 429)
        self.assertGreater(res.get_json()["retry_after"], 0)

    def test_login_ok_then_logout_clears_session(self):
        res = self.client.post("/api/auth/login", json={"password": "segreta"}, environ_base=REMOTE)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.client.get("/api/soundfonts", environ_base=REMOTE).status_code, 200)
        self.client.post("/api/auth/logout", environ_base=REMOTE)
        self.assertEqual(self.client.get("/api/soundfonts", environ_base=REMOTE).status_code, 401)

    def test_change_password_wrong_current_is_400(self):
        res = self.client.post(
            "/api/auth/change-password",
            json={"current_password": "sbagliata", "new_password": "nuova1"},
            environ_base=LOCAL,
        )
        self.assertEqual(res.status_code, 400)


@unittest.skipUnless(HAVE_FLASK, "flask/bcrypt non installati")
class TestSoundfontValidation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import app as web_app

        cls.web = web_app
        cls.web.SOUNDFONTS_DIR.mkdir(parents=True, exist_ok=True)
        (cls.web.SOUNDFONTS_DIR / "Buono.sf2").write_bytes(b"x")
        (_DATA / "fuori.sf2").write_bytes(b"x")

    def setUp(self):
        self.client = self.web.app.test_client()

    def test_valid_name(self):
        self.assertIsNotNone(self.web._soundfont_path("Buono.sf2"))

    def test_traversal_rejected(self):
        for bad in ("../fuori.sf2", "/etc/passwd", "..", "", None, 5, ["Buono.sf2"], "a/../Buono.sf2"):
            self.assertIsNone(self.web._soundfont_path(bad), bad)

    @patch("app._reload_orchestrator")
    def test_select_rejects_traversal_with_404(self, _reload):
        res = self.client.post("/api/soundfonts/select", json={"name": "../fuori.sf2"}, environ_base=LOCAL)
        self.assertEqual(res.status_code, 404)

    def test_default_rejects_non_string(self):
        res = self.client.post("/api/soundfonts/default", json={"name": 12}, environ_base=LOCAL)
        self.assertEqual(res.status_code, 404)


class TestSavedWifi(unittest.TestCase):
    def _nmcli(self, profiles):
        """Finto nmcli: `profiles` = [(nome, tipo, ssid)]."""
        calls = []

        def run(cmd, timeout=15):
            calls.append(cmd)
            if cmd[:5] == ["nmcli", "-t", "-f", "NAME,TYPE", "connection"]:
                out = "\n".join(f"{n.replace(':', chr(92) + ':')}:{t}" for n, t, _ in profiles)
                return MagicMock(returncode=0, stdout=out, stderr="")
            if cmd[:3] == ["nmcli", "-g", "802-11-wireless.ssid"]:
                name = cmd[-1]
                ssid = next((s for n, _, s in profiles if n == name), "")
                return MagicMock(returncode=0, stdout=ssid + "\n", stderr="")
            return MagicMock(returncode=0, stdout="", stderr="")

        return run, calls

    def test_delete_only_wifi_profiles(self):
        import wifi_utils

        run, calls = self._nmcli([
            ("Wired connection 1", "802-3-ethernet", ""),
            ("tabloza-hotspot", "802-11-wireless", "Tabloza-MidiExpander"),
            ("Casa", "802-11-wireless", "CasaWiFi"),
        ])
        with patch("wifi_utils._run", side_effect=run):
            ok, err = wifi_utils.delete_saved_wifi_network("Wired connection 1")
            self.assertFalse(ok)
            self.assertEqual(err, wifi_utils.SAVED_WIFI_NOT_FOUND)
            ok, _ = wifi_utils.delete_saved_wifi_network("tabloza-hotspot")
            self.assertFalse(ok)
            ok, _ = wifi_utils.delete_saved_wifi_network("CasaWiFi")
            self.assertTrue(ok)
        deletes = [c for c in calls if c[:3] == ["nmcli", "connection", "delete"]]
        self.assertEqual(deletes, [["nmcli", "connection", "delete", "id", "Casa"]])

    def test_connect_saved_activates_profile_without_deleting(self):
        import wifi_utils

        run, calls = self._nmcli([("Casa", "802-11-wireless", "CasaWiFi")])
        with patch("wifi_utils._run", side_effect=run), \
                patch("wifi_utils._wlan_device_present", return_value=True), \
                patch("wifi_utils._ensure_wlan_client_ready"):
            ok, err = wifi_utils.connect_saved_wifi_network("Casa")
        self.assertTrue(ok, err)
        self.assertFalse(any(c[:3] == ["nmcli", "connection", "delete"] for c in calls))
        self.assertTrue(any(c[:2] == ["nmcli", "--wait"] and "up" in c and "Casa" in c for c in calls))

    def test_connect_saved_unknown(self):
        import wifi_utils

        run, _ = self._nmcli([])
        with patch("wifi_utils._run", side_effect=run):
            ok, err = wifi_utils.connect_saved_wifi_network("Nessuna")
        self.assertFalse(ok)
        self.assertEqual(err, wifi_utils.SAVED_WIFI_NOT_FOUND)


class TestWsOrigin(unittest.TestCase):
    def test_allowed_and_rejected_origins(self):
        import midi_ws_server as ws

        allowed = [None, "", "https://tabloza.live", "https://www.tabloza.live",
                   "https://sing.tabloza.live", "https://beta.tabloza.live",
                   "http://localhost:5173", "http://127.0.0.1:8080", "http://tabloza-me.local",
                   "http://192.168.178.81:5173", "http://10.0.0.2", "https://172.20.1.1:3000"]
        rejected = ["https://evil.example", "https://tabloza.live.evil.example",
                    "http://8.8.8.8", "https://nottabloza.live", "null", "http://172.32.0.1"]
        with patch.dict(os.environ, {"TABLOZA_WS_ALLOW_ANY_ORIGIN": ""}):
            for origin in allowed:
                self.assertTrue(ws.origin_allowed(origin), origin)
            for origin in rejected:
                self.assertFalse(ws.origin_allowed(origin), origin)

    def test_override_env(self):
        import midi_ws_server as ws

        with patch.dict(os.environ, {"TABLOZA_WS_ALLOW_ANY_ORIGIN": "1"}):
            self.assertTrue(ws.origin_allowed("https://evil.example"))


class TestUpdateScriptsNeverWipeInstall(unittest.TestCase):
    """Con GitHub irraggiungibile gli script non devono cancellare /opt/tabloza."""

    def test_no_rm_rf_of_install_dir_on_fetch_failure(self):
        for script in ("install.sh", "scripts/tabloza-update.sh"):
            text = (ROOT / script).read_text()
            self.assertNotRegex(text, r'rm -rf "\$\{INSTALL_DIR\}"\s*\n', script)

    def test_update_script_exits_without_touching_install_when_fetch_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            install = tmp / "opt-tabloza"
            (install / ".git").mkdir(parents=True)
            (install / "keep.txt").write_text("intatto")
            fakebin = tmp / "bin"
            fakebin.mkdir()
            # git finto: fetch fallisce, tutto il resto riesce
            (fakebin / "git").write_text(
                '#!/bin/sh\nfor a in "$@"; do [ "$a" = fetch ] && exit 128; done\nexit 0\n'
            )
            (fakebin / "git").chmod(0o755)
            script = (ROOT / "scripts/tabloza-update.sh").read_text()
            script = script.replace('INSTALL_DIR="/opt/tabloza"', f'INSTALL_DIR="{install}"')
            script = re.sub(r"\[\[ \$EUID -eq 0 \]\][^\n]*\n", "", script)
            patched = tmp / "update.sh"
            patched.write_text(script)
            res = subprocess.run(
                ["bash", str(patched)],
                env={**os.environ, "PATH": f"{fakebin}:{os.environ['PATH']}"},
                capture_output=True, text=True, timeout=30,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertEqual((install / "keep.txt").read_text(), "intatto")
            self.assertIn("installazione invariata", res.stdout + res.stderr)


class TestSystemdUnits(unittest.TestCase):
    def test_shared_runtime_dir_is_preserved(self):
        for unit in ("tabloza-web", "tabloza-orchestrator", "tabloza-midi-ws"):
            text = (ROOT / "systemd" / f"{unit}.service").read_text()
            self.assertIn("RuntimeDirectory=tabloza", text, unit)
            self.assertIn("RuntimeDirectoryPreserve=yes", text, unit)


if __name__ == "__main__":
    unittest.main()
