"""Local tests: no root privileges, systemd, database or network required."""
import argparse
import importlib.machinery
import importlib.util
import io
from pathlib import Path
import shutil
import tarfile
import tempfile
import unittest
from contextlib import ExitStack
from unittest.mock import patch, Mock

import yaml

ROOT = Path(__file__).resolve().parents[2]
loader = importlib.machinery.SourceFileLoader(
    "controller_hardening_migration", str(ROOT / "scripts/journeyman-harden-controller"))
module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(module)


def archive(path, files):
    with tarfile.open(path, "w") as bundle:
        for name, value in files.items():
            member = tarfile.TarInfo(name)
            if isinstance(value, tarfile.TarInfo):
                bundle.addfile(value)
            else:
                member.size = len(value)
                member.mode = 0o777
                bundle.addfile(member, io.BytesIO(value))


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)

    def test_extract_preserves_exec_but_not_writable_bits(self):
        bundle = self.directory / "release.tar"
        archive(bundle, {"app/run.py": b"code"})
        target = self.directory / "stage"
        target.mkdir()
        module.extract_release(bundle, target)
        self.assertEqual((target / "app/run.py").read_bytes(), b"code")
        self.assertEqual((target / "app/run.py").stat().st_mode & 0o777, 0o755)

    def test_extract_rejects_traversal_legacy_venv_and_links(self):
        link = tarfile.TarInfo("bin/python")
        link.type = tarfile.SYMTYPE
        link.linkname = "/etc/shadow"
        for files in ({"../escape": b"x"}, {"/etc/shadow": b"x"},
                      {"venv314/bin/python": b"x"}, {".ssh/config": b"x"},
                      {"bin/python": link}):
            with self.subTest(files=files):
                bundle = self.directory / "release.tar"
                archive(bundle, files)
                target = self.directory / "stage"
                target.mkdir(exist_ok=True)
                with self.assertRaises(module.MigrationError):
                    module.extract_release(bundle, target)

    def test_probe_source_compiles_and_requires_read_only_transaction(self):
        compile(module.DATABASE_PROBE, "<probe>", "exec")
        self.assertIn("SET TRANSACTION READ ONLY", module.DATABASE_PROBE)
        self.assertIn("SELECT version_num FROM alembic_version", module.DATABASE_PROBE)

    def test_playbook_default_is_preflight_and_requires_drain_flag(self):
        play = yaml.safe_load((ROOT / "deploy/ansible/harden-journeyman-controller.yml").read_text())[0]
        self.assertFalse(play["vars"]["journeyman_hardening_apply"])
        self.assertFalse(play["vars"]["journeyman_hardening_drained"])
        self.assertEqual(play["serial"], 1)
        self.assertIn("journeyman_hardening_drained", str(play["tasks"][0]))

    def simulate(self, *, apply=False, fail=False):
        live = self.directory / "journeyman"
        live.mkdir()
        for name in ("environments", "venv", "venv314"):
            (live / name).mkdir()
            (live / name / "old").write_text(name)
        (live / "VERSION").write_text("2.1.0")
        unit = self.directory / "old.service"
        unit.write_text("old unit")
        verifier = self.directory / "verifier"
        verifier.write_text("old verifier")
        config = self.directory / "config.yml"
        config.write_text("old config")
        bundle = self.directory / "release.tar"
        archive(bundle, {
            "VERSION": b"2.1.0",
            "scripts/journeyman-verify-controller-installation": b"verified",
            "deploy/systemd/journeyman.service":
                ("ExecStartPre=/usr/bin/python3 -I " + str(verifier)).encode(),
            "deploy/journeyman.bashrc": b"new shell",
            "requirements-postgresql.lock": b"locked",
        })
        args = argparse.Namespace(archive=bundle, sha256=module.digest(bundle),
                                  python="/usr/bin/python3", apply=apply)
        simulated_verifier = Mock()
        run_calls = []
        def fake_run(*args, **kwargs):
            run_calls.append(args)
            if fail and str(args[0]) == str(live / "venv/bin/python"):
                raise module.MigrationError("simulated installation failure")
        with ExitStack() as stack:
            replacements = {
                "ROOT": live, "UNIT": unit, "VERIFIER": verifier, "CONFIG": config,
                "trusted": Mock(), "verifier_module": Mock(return_value=simulated_verifier),
                "unit_check": Mock(), "require_runtime_directories": Mock(),
                "check_runtime_links": Mock(), "database_check": Mock(),
                "stop_services": Mock(), "run": Mock(side_effect=fake_run),
                "verify_health": Mock(), "service_state": Mock(return_value="active"),
                "install_runtime_dir": lambda path, name: path.mkdir(),
                "atomic_install": lambda src, dst, mode: shutil.copyfile(src, dst),
            }
            for key, value in replacements.items():
                stack.enter_context(patch.object(module, key, value))
            # Keep the testing process umask unchanged.
            stack.enter_context(patch.object(module.os, "umask", Mock()))
            if fail:
                with self.assertRaises(module.MigrationError):
                    module.migrate(args)
            else:
                module.migrate(args)
            if apply and not fail:
                module.migrate(args)  # Same archive and healthy services: no second swap.
            self.assertEqual(replacements["stop_services"].call_count, int(apply))
            if not apply or fail:
                self.assertEqual((live / "venv/old").read_text(), "venv")
                self.assertEqual(unit.read_text(), "old unit")
                self.assertEqual(verifier.read_text(), "old verifier")
            else:
                self.assertFalse((live / "venv314").exists())
                self.assertEqual((live / ".controller-hardening-sha256").read_text().strip(), args.sha256)
                self.assertTrue(any("start" in call for call in run_calls))
            if fail:
                self.assertFalse(any("start" in call for call in run_calls))
            self.assertEqual((live / "environments/old").read_text(), "environments")
            self.assertEqual(config.read_text(), "old config")

    def test_preflight_changes_no_live_installation(self):
        self.simulate()

    def test_apply_moves_runtime_and_replaces_code(self):
        self.simulate(apply=True)

    def test_prestart_failure_restores_old_tree_without_restarting(self):
        self.simulate(apply=True, fail=True)


if __name__ == "__main__":
    unittest.main()
