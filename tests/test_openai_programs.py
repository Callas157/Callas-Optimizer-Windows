"""Garante que o ChatGPT/Codex não integrem mais a Central do Callas Optima."""
from pathlib import Path
import ast
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import extra_installers


class OpenAIProgramsTest(unittest.TestCase):
    def test_openai_apps_are_absent_from_the_catalog_and_ui(self):
        gui = (ROOT / "src/app.py").read_text(encoding="utf-8")
        installers = (ROOT / "src/extra_installers.py").read_text(encoding="utf-8")
        ast.parse(gui)
        ast.parse(installers)
        self.assertNotIn("chatgpt", extra_installers.CATALOG)
        self.assertNotIn("codex", extra_installers.CATALOG)
        self.assertNotIn("ChatGPT", gui)
        self.assertNotIn("Codex", gui)
        self.assertNotIn("learn.chatgpt.com", gui)
        self.assertNotIn("CHATGPT_STORE_ID", installers)
        self.assertNotIn("CHATGPT_PACKAGE", installers)

    def test_version(self):
        version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        gui = (ROOT / "src/app.py").read_text(encoding="utf-8")
        self.assertIn(f'APP_VERSION = "{version}"', gui)


if __name__ == "__main__":
    unittest.main()
