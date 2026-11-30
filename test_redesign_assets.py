import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent


class RedesignAssetRegressionTests(unittest.TestCase):
    """Guard the visual layer against broken links and route-scope regressions."""

    def read(self, name):
        path = ROOT / name
        self.assertTrue(path.is_file(), f"Required redesign asset is missing: {name}")
        return path.read_text(encoding="utf-8")

    def test_all_global_redesign_styles_are_linked_from_main_document(self):
        html = self.read("index.html")
        for name in (
            "redesign.css",
            "redesign-phase2.css",
            "redesign-phase3.css",
            "redesign-phase4.css",
        ):
            with self.subTest(stylesheet=name):
                self.assertRegex(
                    html,
                    rf'<link\b[^>]*href=["\'][^"\']*/{re.escape(name)}\?v=\d+["\']',
                )

    def test_dynamic_loader_keeps_late_styles_after_game_themes(self):
        script = self.read("script.js")
        for phase in (2, 3, 4):
            with self.subTest(phase=phase):
                self.assertIn(
                    f'phase{("Two", "Three", "Four")[phase - 2]}Theme.href = "/redesign-phase{phase}.css?v=1";',
                    script,
                )
                self.assertIn(f'link[href^="/redesign-phase{phase}.css"]', script)

    def test_dnd_theme_is_scoped_only_to_dnd_routes(self):
        script = self.read("script.js")
        theme = self.read("dnd-theme.css")
        self.assertRegex(
            script,
            r'document\.body\.dataset\.gameSite\s*=\s*/\^\\/games\\/dnd\(\?:\\/play\)\?\\/\?\$/.test\(path\)\s*\?\s*"true"\s*:\s*"false"',
        )
        self.assertIn('body[data-game-site="true"]', theme)
        self.assertIn('document.body.dataset.page = page;', script)

    def test_reader_shelf_remains_confined_to_library_route(self):
        styles = self.read("styles.css")
        script = self.read("script.js")
        self.assertIn('body:not([data-page="library"]) #reading-library', styles)
        self.assertIn('if (section.id === "reading-library")', script)

    def test_bunker_page_keeps_its_dedicated_stylesheet(self):
        html = self.read("games/bunker-online.html")
        self.assertRegex(
            html,
            r'<link\b[^>]*href=["\'][^"\']*bunker-redesign\.css\?v=\d+["\']',
        )

    def test_redesign_css_files_have_balanced_blocks_and_mobile_support(self):
        for name in (
            "redesign.css",
            "redesign-phase2.css",
            "redesign-phase3.css",
            "redesign-phase4.css",
            "bunker-redesign.css",
        ):
            with self.subTest(stylesheet=name):
                css = self.read(name)
                depth = 0
                for char in css:
                    if char == "{":
                        depth += 1
                    elif char == "}":
                        depth -= 1
                    self.assertGreaterEqual(depth, 0, f"Unexpected closing brace in {name}")
                self.assertEqual(depth, 0, f"Unclosed CSS block in {name}")
                self.assertRegex(css, r"@media\s*\(max-width\s*:")
        phase4 = self.read("redesign-phase4.css")
        self.assertIn("prefers-reduced-motion", phase4)


if __name__ == "__main__":
    unittest.main()
