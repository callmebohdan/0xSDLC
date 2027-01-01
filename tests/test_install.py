"""Installer regression checks for replacement rollouts."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "scripts" / "install.py"
INSTALLER_SPEC = importlib.util.spec_from_file_location("sdlc_installer", INSTALLER)
assert INSTALLER_SPEC is not None and INSTALLER_SPEC.loader is not None
INSTALLER_MODULE = importlib.util.module_from_spec(INSTALLER_SPEC)
INSTALLER_SPEC.loader.exec_module(INSTALLER_MODULE)


class InstallTests(unittest.TestCase):
    def test_retirement_rolls_back_when_later_publish_fails(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old = root / "0xsdlc-agent"
            old.mkdir()
            (old / "SKILL.md").write_text("original", encoding="utf-8")
            later = root / "later.txt"
            stages: list[Path] = []
            operations: list[dict[str, Path]] = []
            INSTALLER_MODULE.stage_retire(old, root, stages, operations)
            INSTALLER_MODULE.stage_copy(ROOT / "README.md", later, root, stages, operations)
            real_replace = INSTALLER_MODULE.os.replace

            def fail_later(source: Path, target: Path) -> None:
                if target == later:
                    raise OSError("simulated publish failure")
                real_replace(source, target)

            with patch.object(INSTALLER_MODULE.os, "replace", side_effect=fail_later):
                with self.assertRaisesRegex(OSError, "simulated publish failure"):
                    INSTALLER_MODULE.apply_staged(operations, stages)
            self.assertEqual((old / "SKILL.md").read_text(encoding="utf-8"), "original")
            self.assertFalse(later.exists())

    def test_failed_rollback_preserves_backup_and_reports_recovery_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stage_root = root / ".0xsdlc-stage-test"
            stage_root.mkdir()
            destination = root / "published.txt"
            destination.write_text("original", encoding="utf-8")
            staged = stage_root / "new"
            staged.write_text("replacement", encoding="utf-8")
            backup = stage_root / "backup"
            operation = {"root": root, "destination": destination, "staged": staged, "backup": backup}
            real_replace = INSTALLER_MODULE.os.replace
            calls = 0

            def fail_publish_and_restore(source: Path, target: Path) -> None:
                nonlocal calls
                calls += 1
                if calls in (2, 3):
                    raise OSError("simulated filesystem failure")
                real_replace(source, target)

            with patch.object(INSTALLER_MODULE.os, "replace", side_effect=fail_publish_and_restore):
                with self.assertRaisesRegex(OSError, "rollback was incomplete") as raised:
                    INSTALLER_MODULE.apply_staged([operation], [stage_root])

            self.assertIn(str(stage_root), str(raised.exception))
            self.assertTrue(stage_root.is_dir())
            self.assertTrue(backup.is_file())
            self.assertEqual(backup.read_text(encoding="utf-8"), "original")

    def test_installer_lock_prevents_concurrent_publish_and_preserves_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory) / "runtime"
            runtime.mkdir()
            keep = runtime / "keep.txt"
            keep.write_text("existing", encoding="utf-8")
            args = [sys.executable, str(INSTALLER), "--agents-dir", str(runtime), "--skip-provider-skills", "--force"]
            with INSTALLER_MODULE.install_locks([runtime]):
                blocked = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, check=False)
                self.assertEqual(blocked.returncode, 2)
                self.assertIn("another 0xSDLC install", blocked.stderr)
                self.assertEqual(keep.read_text(encoding="utf-8"), "existing")
                self.assertFalse((runtime / "scripts").exists())
            recovery = runtime / ".0xsdlc-stage-fixture"
            recovery.mkdir()
            (recovery / "backup").write_text("recoverable", encoding="utf-8")
            blocked = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, check=False)
            self.assertEqual(blocked.returncode, 2)
            self.assertIn("unfinished install recovery data", blocked.stderr)
            self.assertEqual((recovery / "backup").read_text(encoding="utf-8"), "recoverable")

    def test_forced_exit_after_backup_preserves_recovery_and_refuses_retry(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            import runpy
            updater_module = runpy.run_path(str(ROOT / "scripts" / "0xsdlc-autoupdate.py"))
            updater = updater_module["Updater"](Path(directory), process_probe=lambda: False)
            root = updater.roots[0]
            root.mkdir(parents=True)
            destination = root / "AGENTS.md"
            destination.write_text("original", encoding="utf-8")
            managed = [[0, "AGENTS.md"]]
            marker = {"commit": "a" * 40, "managed": managed,
                      "fingerprint": updater_module["install_fingerprint"](updater.roots, managed)}
            updater.state.write_text(json.dumps(marker), encoding="utf-8")
            marker_bytes = updater.state.read_bytes()
            script = (
                "import os, pathlib, runpy, sys\n"
                "from unittest.mock import patch\n"
                "m=runpy.run_path(sys.argv[1]); root=pathlib.Path(sys.argv[2]); stages=[]; ops=[]\n"
                "m['stage_copy'](pathlib.Path(sys.argv[1]), root/'AGENTS.md', root, stages, ops)\n"
                "replace=os.replace\n"
                "def stop(src, dst):\n"
                " replace(src,dst)\n"
                " if pathlib.Path(dst).name=='backup': os._exit(83)\n"
                "with patch.object(os,'replace',side_effect=stop): m['apply_staged'](ops,stages)\n"
            )
            child = subprocess.run([sys.executable, "-B", "-c", script, str(INSTALLER), str(root)],
                                   cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(child.returncode, 83, child.stderr)
            stages = list(root.glob(".0xsdlc-stage-*"))
            self.assertEqual(len(stages), 1)
            self.assertEqual((stages[0] / "backup").read_text(encoding="utf-8"), "original")
            self.assertEqual(json.loads((stages[0] / "destination.json").read_text())["name"], "AGENTS.md")
            self.assertFalse(destination.exists())
            with patch.object(updater, "fetch", return_value="b" * 40), patch.object(updater, "configured_roots", return_value=([], [])):
                self.assertEqual(updater.try_update(), 0)
            self.assertEqual(updater.state.read_bytes(), marker_bytes)
            self.assertEqual((stages[0] / "backup").read_text(encoding="utf-8"), "original")
            blocked = subprocess.run([sys.executable, "-B", str(INSTALLER), "--agents-dir", str(root),
                                      "--skip-provider-skills", "--force"], cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(blocked.returncode, 2)
            self.assertIn("unfinished install recovery", blocked.stderr)
            self.assertEqual((stages[0] / "backup").read_text(encoding="utf-8"), "original")

    def test_expected_snapshot_refuses_changed_managed_file(self) -> None:
        import runpy
        updater = runpy.run_path(str(ROOT / "scripts" / "0xsdlc-autoupdate.py"))
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            roots = updater["destinations"](base)
            roots[0].mkdir(parents=True)
            managed = [[0, "AGENTS.md"]]
            target = roots[0] / "AGENTS.md"
            target.write_text("known", encoding="utf-8")
            snapshot = base / "expected.json"
            snapshot.write_text(json.dumps({"managed": managed, "fingerprint":
                updater["install_fingerprint"](roots, managed, allow_missing=True)}))
            target.write_text("local edit", encoding="utf-8")
            child = subprocess.run([sys.executable, "-B", str(INSTALLER), "--force",
                                    *map(str, updater["installer_args"](roots)), "--expect-managed-snapshot", str(snapshot)],
                                   cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(child.returncode, 2, child.stderr)
            self.assertIn("managed paths changed", child.stderr)
            self.assertEqual(target.read_text(encoding="utf-8"), "local edit")

    def test_upgrade_preserves_sessions_and_does_not_recreate_native_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            runtime = base / "runtime"
            destinations = {
                "--codex-skills-dir": base / "codex",
                "--claude-skills-dir": base / "claude",
                "--cursor-skills-dir": base / "cursor",
                "--shared-skills-dir": base / "shared",
            }
            arguments = [sys.executable, str(INSTALLER), "--agents-dir", str(runtime)]
            for option, destination in destinations.items():
                arguments.extend((option, str(destination)))

            first = subprocess.run(arguments, cwd=ROOT, capture_output=True, text=True, check=False)
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertIn("<project-root>/.agents/0xSDLC/sessions", (runtime / "AGENTS.md").read_text(encoding="utf-8"))
            for skill_root in (destinations["--claude-skills-dir"], destinations["--shared-skills-dir"]):
                autopilot = (skill_root / "0xsdlc-autopilot" / "SKILL.md").read_text(encoding="utf-8")
                phase_agent = (skill_root / "0xsdlc-agent" / "SKILL.md").read_text(encoding="utf-8")
                bootstrap = (skill_root / "0xsdlc-bootstrap" / "SKILL.md").read_text(encoding="utf-8")
                self.assertIn("<project-root>/.agents/0xSDLC/sessions", autopilot)
                self.assertIn("nearest nested `AGENTS.md`", autopilot)
                self.assertIn("<project-root>/.agents/0xSDLC/sessions", phase_agent)
                self.assertIn("nearest nested instruction files", phase_agent)
                self.assertIn("init --check", bootstrap)
                self.assertIn("<project-root>/.agents/0xSDLC/sessions", bootstrap)
            self.assertFalse((destinations["--codex-skills-dir"] / "0xsdlc-agent").exists())
            self.assertFalse((destinations["--cursor-skills-dir"] / "0xsdlc-agent").exists())
            self.assertFalse(destinations["--codex-skills-dir"].exists())
            self.assertFalse(destinations["--cursor-skills-dir"].exists())
            self.assertTrue((destinations["--shared-skills-dir"] / "0xsdlc-agent" / "agents" / "openai.yaml").is_file())

            stale_runtime = runtime / "scripts" / "0xsdlc.py"
            stale_runtime.write_text("stale", encoding="utf-8")
            custom_runtime_file = runtime / "user-note.txt"
            custom_runtime_file.write_text("keep", encoding="utf-8")
            session_marker = runtime / "sessions" / "existing-task" / "route.json"
            session_marker.parent.mkdir(parents=True)
            session_marker.write_text("{}", encoding="utf-8")
            project_session = base / "repo" / ".agents" / "0xSDLC" / "sessions" / "task" / "route.json"
            project_session.parent.mkdir(parents=True)
            project_session.write_text("{}", encoding="utf-8")
            managed_skill = destinations["--shared-skills-dir"] / "0xsdlc-autopilot"
            sibling_skill = destinations["--codex-skills-dir"] / "my-other-skill" / "SKILL.md"
            sibling_skill.parent.mkdir(parents=True)
            sibling_skill.write_text("keep", encoding="utf-8")

            second = subprocess.run([*arguments, "--force"], cwd=ROOT, capture_output=True, text=True, check=False)
            self.assertEqual(second.returncode, 0, second.stderr)
            installed_script_names = {path.name for path in (runtime / "scripts").iterdir()}
            self.assertIn("0xSDLC.py", installed_script_names)
            self.assertNotIn("0xsdlc.py", installed_script_names)
            self.assertTrue(session_marker.is_file())
            self.assertTrue(custom_runtime_file.is_file())
            self.assertTrue(project_session.is_file())
            self.assertTrue(sibling_skill.is_file())
            self.assertTrue((managed_skill / INSTALLER_MODULE.MANAGED_MARKER).is_file())
            self.assertFalse((destinations["--codex-skills-dir"] / "0xsdlc-autopilot").exists())
            self.assertFalse((destinations["--cursor-skills-dir"] / "0xsdlc-autopilot").exists())

    def test_legacy_four_location_upgrade_retires_only_verified_copies(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            roots = {label: base / label for label in ("runtime", "codex", "claude", "cursor", "shared")}
            for label in ("codex", "claude", "cursor", "shared"):
                for name in INSTALLER_MODULE.SKILL_NAMES:
                    folder = roots[label] / name
                    folder.mkdir(parents=True)
                    (folder / "SKILL.md").write_bytes((INSTALLER_MODULE.SKILLS_SOURCE / name / "SKILL.md").read_bytes())
                    if label == "codex":
                        (folder / "agents").mkdir()
                        (folder / "agents" / "openai.yaml").write_bytes(
                            (INSTALLER_MODULE.CODEX_METADATA_SOURCE / name / "openai.yaml").read_bytes())
            unrelated = roots["cursor"] / "other-skill" / "SKILL.md"
            unrelated.parent.mkdir()
            unrelated.write_text("keep", encoding="utf-8")
            edited_cursor = roots["cursor"] / "0xsdlc-agent" / "local.txt"
            edited_cursor.write_text("keep", encoding="utf-8")
            arguments = [sys.executable, str(INSTALLER), "--agents-dir", str(roots["runtime"]),
                         "--codex-skills-dir", str(roots["codex"]), "--claude-skills-dir", str(roots["claude"]),
                         "--cursor-skills-dir", str(roots["cursor"]), "--shared-skills-dir", str(roots["shared"]),
                         "--upgrade"]
            first = subprocess.run(arguments, cwd=ROOT, capture_output=True, text=True, check=False)
            self.assertEqual(first.returncode, 0, first.stderr)
            for name in INSTALLER_MODULE.SKILL_NAMES:
                self.assertFalse((roots["codex"] / name).exists())
                self.assertTrue((roots["claude"] / name / "SKILL.md").is_file())
                self.assertTrue((roots["shared"] / name / "agents" / "openai.yaml").is_file())
                self.assertEqual((roots["cursor"] / name).exists(), name == "0xsdlc-agent")
            self.assertTrue(edited_cursor.is_file())
            self.assertTrue(unrelated.is_file())
            second = subprocess.run(arguments, cwd=ROOT, capture_output=True, text=True, check=False)
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertFalse((roots["codex"] / "0xsdlc-agent").exists())
            self.assertTrue(edited_cursor.is_file())

    def test_modified_managed_wrapper_blocks_upgrade_before_runtime_changes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            roots = {label: base / label for label in ("runtime", "codex", "claude", "cursor", "shared")}
            arguments = [sys.executable, str(INSTALLER), "--agents-dir", str(roots["runtime"]),
                         "--codex-skills-dir", str(roots["codex"]), "--claude-skills-dir", str(roots["claude"]),
                         "--cursor-skills-dir", str(roots["cursor"]), "--shared-skills-dir", str(roots["shared"])]
            first = subprocess.run(arguments, cwd=ROOT, capture_output=True, text=True, check=False)
            self.assertEqual(first.returncode, 0, first.stderr)
            folder = roots["claude"] / "0xsdlc-agent"
            extra = folder / "user.txt"
            extra.write_text("keep", encoding="utf-8")
            before = (roots["runtime"] / "AGENTS.md").read_bytes()
            blocked = subprocess.run([*arguments, "--upgrade"], cwd=ROOT, capture_output=True, text=True, check=False)
            self.assertEqual(blocked.returncode, 2)
            self.assertIn("unknown files", blocked.stderr)
            self.assertEqual((roots["runtime"] / "AGENTS.md").read_bytes(), before)
            self.assertTrue(extra.is_file())
            extra.unlink()
            (folder / "SKILL.md").write_text("local edit", encoding="utf-8")
            blocked = subprocess.run([*arguments, "--upgrade"], cwd=ROOT, capture_output=True, text=True, check=False)
            self.assertEqual(blocked.returncode, 2)
            self.assertIn("modified 0xSDLC skill", blocked.stderr)

    def test_provider_conflict_is_found_before_runtime_changes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            runtime = base / "runtime"
            codex = base / "codex"
            (codex / "0xsdlc-agent").mkdir(parents=True)
            arguments = [
                sys.executable, str(INSTALLER), "--agents-dir", str(runtime),
                "--codex-skills-dir", str(codex), "--claude-skills-dir", str(base / "claude"),
                "--cursor-skills-dir", str(base / "cursor"), "--portable-skills-dir", str(base / "shared"),
            ]
            result = subprocess.run(arguments, cwd=ROOT, capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 2)
            self.assertFalse(runtime.exists())
            self.assertIn("already exist", result.stderr)
            upgraded = subprocess.run([*arguments, "--upgrade"], cwd=ROOT, capture_output=True, text=True, check=False)
            self.assertEqual(upgraded.returncode, 2)
            self.assertIn("unknown files", upgraded.stderr)
            self.assertFalse(runtime.exists())

    def test_legacy_skip_codex_option_refuses_ambiguous_shared_install(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory) / "runtime"
            result = subprocess.run(
                [sys.executable, str(INSTALLER), "--agents-dir", str(runtime), "--skip-codex-skills"],
                cwd=ROOT, capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn("use --skip-provider-skills", result.stderr)
            self.assertFalse(runtime.exists())


if __name__ == "__main__":
    unittest.main()
