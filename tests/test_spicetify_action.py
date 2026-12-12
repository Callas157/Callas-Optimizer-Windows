import ast
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from spicetify_action import WORKER, _encoded
from extra_installers import CATALOG

class SpicetifyTest(unittest.TestCase):
    def test_worker_uses_official_install_and_reapply(self):
        self.assertIn("install --id Spicetify.Spicetify --exact --source winget", WORKER)
        self.assertIn("Invoke-Spice @('backup','apply')", WORKER)
        self.assertIn("WindowsBuiltInRole]::Administrator", WORKER)
        self.assertIn("$expectedSid", WORKER)
        self.assertNotIn("Invoke-Expression", WORKER)
        self.assertTrue(CATALOG["spicetify"]["website"].startswith("https://spicetify.app/"))
        self.assertTrue(_encoded(WORKER))
    def test_gui_routes_click_to_reapply(self):
        source = (ROOT / "src/app.py").read_text(encoding="utf-8")
        ast.parse(source)
        self.assertIn('self.install_extra("spicetify")', source)
        self.assertIn('app_id != "spicetify" and not upgrade', source)
        self.assertIn('"Reaplicar" if installed[key]', source)
