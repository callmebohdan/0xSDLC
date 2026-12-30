"""Reproduce unreadable generated session names without touching existing sessions."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts" / "0xSDLC.py"
sys.path.insert(0, str(ROOT / "scripts"))
from sdlc_core.cli import slugify, now_id


class SessionNameReproduction(unittest.TestCase):
    def test_slug_normalization_and_bounds(self) -> None:
        cases = (
            ("Оновити екран", "оновити-екран"),
            ("画面の修正", "画面の修正"),
            ("تحديث الشاشة", "تحديث-الشاشة"),
            ("Fix 画面 Екран", "fix-画面-екран"),
            ("Cafe\u0301", "café"),
            ("--native -v --option=setting Fix label", "fix-label"),
            ("src/ui.py Fix label", "fix-label"),
            ('"C:\\Program Files\\fixture.txt" Fix label', "fix-label"),
            ("/tmp/file.txt", "task"),
            ("./local/path", "task"),
            (".gitignore", "task"),
            ("report.md", "task"),
            ("!!! \u202e \u0001", "task"),
            ("x" * 60, "x" * 42),
            ("short " + "x" * 42, "short"),
            ("a" * 42 + " next", "a" * 42),
        )
        for request, expected in cases:
            with self.subTest(request=request):
                self.assertEqual(slugify(request), expected)
        route_schema = json.loads((ROOT / "schemas" / "route.schema.json").read_text(encoding="utf-8"))
        pattern = route_schema["properties"]["task_id"]["pattern"]
        for request in ("Fix label", "画面修正", "تحديث", "𠀀" * 60):
            task = now_id(request)
            self.assertRegex(task, pattern)
            self.assertLessEqual(len(task.encode("utf-8")), 255)
            self.assertEqual(task, unicodedata.normalize("NFC", task))
        self.assertRegex(now_id("Fix label"), r"^\d{4}-\d{2}-\d{2}_fix-label_[a-f0-9]{8}$")
        self.assertRegex(now_id("Fix label", "!!!"), r"_fix-label_[a-f0-9]{8}$")
        self.assertRegex(now_id("Fix label", "Guide / docs.md \u202e"), r"_guide-docs-md_[a-f0-9]{8}$")
        self.assertRegex(now_id("Fix label", "../CON: \u0001<bad>|name"), r"_con-bad-name_[a-f0-9]{8}$")

    def test_cli_title_bootstrap_native_and_old_style_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory).resolve()
            workspace = base / "workspace"
            workspace.mkdir()
            env = {**os.environ, "0XSDLC_AGENTS_HOME": str(base / "runtime")}
            env.pop("0XSDLC_SESSIONS_ROOT", None)
            # Do not depend on PYTHONIOENCODING to make redirected Windows CLI output Unicode-safe.
            env.pop("PYTHONIOENCODING", None)
            def run(*args: str, code: int = 0) -> str:
                result = subprocess.run([sys.executable, str(CLI), *args], cwd=workspace, env=env,
                                        capture_output=True, text=True, encoding="utf-8", timeout=30)
                self.assertEqual(result.returncode, code, result.stderr)
                return result.stdout
            request = "https://example.invalid/fixture Full original request"
            title = "画面の修正"
            run("autopilot", request, "--native", "--phase", "test", "--title", title)
            tasks = workspace / ".agents" / "0xSDLC" / "sessions"
            task = next(tasks.iterdir())
            self.assertIn("_" + title + "_", task.name)
            route = json.loads((task / "route.json").read_text(encoding="utf-8"))
            self.assertEqual(route["request"], request)
            self.assertIn(request, (task / "brief.md").read_text(encoding="utf-8"))
            self.assertIn(task.name, run("status"))
            opened = json.loads(run("native", "open", task.name, "test"))
            self.assertIn(task.name, opened["artifact"])
            run("native", "interrupt", task.name, opened["attempt_id"])
            run("autopilot", "Old style label", "--native", "--phase", "test")
            legacy = next(p for p in tasks.iterdir() if "old-style-label" in p.name)
            self.assertIn(legacy.name, run("status"))
            run("native", "open", legacy.name, "test")
            self.assertEqual(run("bootstrap", "--check", "--title", "not creating", code=2), "")
            run("init", "--title", "تحديث")
            bootstrap = next(p for p in tasks.iterdir() if "_تحديث_" in p.name)
            self.assertEqual(json.loads((bootstrap / "route.json").read_text())["request"], "Initialize project readiness")
            self.assertIn(bootstrap.name, run("status"))
            run("bootstrap", "--adopt", bootstrap.name, "--title", "cannot rename", code=2)

    def test_brief_preserves_multiline_request_with_template_literals(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory).resolve()
            request = 'Збережи порядок.\nLiteral {{mode}} and {{task_id}}; \"quoted\" text.\nДругий рядок.'
            result = subprocess.run(
                [sys.executable, str(CLI), "autopilot", request, "--native", "--phase", "specify"],
                cwd=workspace, capture_output=True, text=True, encoding="utf-8", timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            task = next((workspace / ".agents" / "0xSDLC" / "sessions").iterdir())
            brief = (task / "brief.md").read_text(encoding="utf-8")
            original = brief.split("## Original request\n\n", 1)[1].split("\n\n## Desired outcome", 1)[0]
            self.assertEqual(original, request)
            self.assertEqual(json.loads((task / "route.json").read_text(encoding="utf-8"))["request"], request)

    def test_brief_preserves_mixed_line_endings_and_trailing_spaces(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory).resolve()
            request = "first\r\nsecond\nthird\rfourth  "
            result = subprocess.run(
                [sys.executable, str(CLI), "autopilot", request, "--native", "--phase", "specify"],
                cwd=workspace, capture_output=True, text=True, encoding="utf-8", timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            task = next((workspace / ".agents" / "0xSDLC" / "sessions").iterdir())
            brief = (task / "brief.md").read_bytes().decode("utf-8")
            original = brief.split("## Original request\n\n", 1)[1].split("\n\n## Desired outcome", 1)[0]
            self.assertEqual(original, request)
            self.assertEqual(json.loads((task / "route.json").read_text(encoding="utf-8"))["request"], request)

    def test_generated_names_discard_links_and_keep_meaningful_language(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            workspace = base / "workspace"
            workspace.mkdir()
            env = {**os.environ, "0XSDLC_AGENTS_HOME": str(base / "runtime")}
            env.pop("0XSDLC_SESSIONS_ROOT", None)
            tasks = workspace / ".agents" / "0xSDLC" / "sessions"
            cases = (
                ("https://example.invalid/long-link Fix display label", "fix-display-label"),
                ("\u041e\u043d\u043e\u0432\u0438\u0442\u0438 \u0435\u043a\u0440\u0430\u043d", None),
                ("\u753b\u9762\u306e\u4fee\u6b63", None),
            )
            for request, expected in cases:
                with self.subTest(request=request):
                    before = set(tasks.iterdir()) if tasks.exists() else set()
                    result = subprocess.run([sys.executable, str(CLI), "autopilot", request, "--native"],
                                            cwd=workspace, env=env, capture_output=True, text=True, encoding="utf-8",
                                            errors="replace", timeout=30)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    task = next(iter(set(tasks.iterdir()) - before))
                    route = json.loads((task / "route.json").read_text(encoding="utf-8"))
                    self.assertEqual(route["request"], request)
                    slug = task.name.split("_")[1]
                    if expected:
                        self.assertEqual(slug, expected)
                    else:
                        self.assertNotEqual(slug, "task")


if __name__ == "__main__":
    unittest.main()
