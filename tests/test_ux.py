#!/usr/bin/env python3
"""Pannello web v3.4: regole UX (tools/ux-check.sh), traduzioni complete, contratto HTML↔JS."""

import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "src" / "web" / "static"


def _lang_keys(lang: str) -> set[str]:
    text = (STATIC / "i18n.js").read_text(encoding="utf-8")
    start = text.index(f"\n  {lang}: {{")
    end = text.index("\n  },", start)
    return set(re.findall(r"^    ([A-Za-z0-9_]+):", text[start:end], re.M))


class TestUxCheck(unittest.TestCase):
    def test_ux_check_passes(self):
        res = subprocess.run(["bash", str(ROOT / "tools" / "ux-check.sh")], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


class TestI18n(unittest.TestCase):
    def test_same_keys_it_en_es(self):
        it = _lang_keys("it")
        self.assertGreater(len(it), 300)
        for lang in ("en", "es"):
            other = _lang_keys(lang)
            self.assertEqual(sorted(it - other), [], f"chiavi mancanti in {lang}")
            self.assertEqual(sorted(other - it), [], f"chiavi in più in {lang}")

    def test_html_keys_exist(self):
        it = _lang_keys("it")
        for page in ("index.html", "kiosk.html"):
            html = (STATIC / page).read_text(encoding="utf-8")
            used = set(re.findall(r'data-i18n(?:-aria|-placeholder)?="([^"]+)"', html))
            self.assertEqual(sorted(used - it), [], f"{page}: chiavi senza traduzione")

    def test_js_keys_exist(self):
        it = _lang_keys("it")
        js = (STATIC / "app.js").read_text(encoding="utf-8")
        used = set(re.findall(r'\bt\("([A-Za-z0-9_]+)"', js))
        self.assertEqual(sorted(used - it), [], "app.js: chiavi senza traduzione")


class TestPanelContract(unittest.TestCase):
    def test_app_js_ids_exist_in_index(self):
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        js = (STATIC / "app.js").read_text(encoding="utf-8")
        ids = set(re.findall(r'\bid="([^"]+)"', html))
        used = set(re.findall(r'getElementById\("([^"]+)"\)', js))
        # creati dinamicamente da app.js
        dynamic = {"wifi-password", "wifi-connect-btn"}
        self.assertEqual(sorted(used - ids - dynamic), [], "id usati da app.js ma assenti da index.html")

    def test_icons_exist_in_sprite(self):
        sprite = (STATIC / "icons.svg").read_text(encoding="utf-8")
        have = set(re.findall(r'<symbol id="i-([a-z-]+)"', sprite))
        used = set()
        for name in ("index.html", "kiosk.html", "app.js", "kiosk.js"):
            text = (STATIC / name).read_text(encoding="utf-8")
            used |= set(re.findall(r'icons\.svg#i-([a-z-]+)', text))
            used |= set(re.findall(r'(?:iconSvg|kioskIcon)\("([a-z-]+)"', text))
            used |= set(re.findall(r'showKioskNotification\([^\n]*?, "([a-z-]+)", \d', text))
        self.assertEqual(sorted(used - have), [], "icone mancanti nello sprite")

    def test_version_injected(self):
        for page in ("index.html", "kiosk.html", "setup-sing.html"):
            html = (STATIC / page).read_text(encoding="utf-8")
            self.assertNotRegex(html, r"\?v=\d", f"{page}: ?v= fisso, usare __V__")


if __name__ == "__main__":
    unittest.main()
