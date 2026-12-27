"""Check the controller privilege boundary without touching a live installation."""
import importlib.machinery
import importlib.util
import os
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.security
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def verifier():
    loader = importlib.machinery.SourceFileLoader(
        "controller_installation_verifier",
        str(ROOT / "scripts/journeyman-verify-controller-installation"),
    )
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


@pytest.fixture
def staged_tree(tmp_path):
    root = tmp_path / "controller"
    for name in (
        "bin/journeyman-service-coordinator", "run.py", "journeyman_configuration.py",
        "journeyman_session_key.py", "requirements-postgresql.lock", "venv/bin/python3",
    ):
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("test\n", encoding="utf-8")
    for name in (".ssh", "environments", "instance"):
        (root / name).mkdir(mode=0o777)
    return root


def check(verifier, root, **kwargs):
    # Simulate the trusted owner rather than require root in the test suite.
    verifier.verify_deployment(root, owner_uid=os.getuid(), check_ancestors=False, **kwargs)


def test_immutable_code_and_real_runtime_directories_are_accepted(verifier, staged_tree):
    (staged_tree / "environments" / "service-owned-data").write_text("data")
    (staged_tree / "environments").chmod(0o777)
    (staged_tree / "venv/lib").mkdir()
    (staged_tree / "venv/lib64").symlink_to("lib")
    check(verifier, staged_tree)


@pytest.mark.parametrize("relative", ["", "bin", "bin/journeyman-service-coordinator",
                                       "venv", "venv/bin/python3", "run.py"])
def test_writable_protected_path_is_rejected(verifier, staged_tree, relative):
    path = staged_tree / relative
    path.chmod(path.stat().st_mode | 0o020)
    with pytest.raises(verifier.InstallationError, match="writable"):
        check(verifier, staged_tree)


def test_link_into_runtime_data_is_rejected(verifier, staged_tree):
    target = staged_tree / "environments" / "python"
    target.write_text("untrusted")
    executable = staged_tree / "venv/bin/python3"
    executable.unlink()
    executable.symlink_to(target)
    with pytest.raises(verifier.InstallationError, match="runtime data"):
        check(verifier, staged_tree)


def test_runtime_directory_link_is_rejected(verifier, staged_tree):
    runtime = staged_tree / ".ssh"
    runtime.rmdir()
    runtime.symlink_to(staged_tree / "bin")
    with pytest.raises(verifier.InstallationError, match="real runtime directory"):
        check(verifier, staged_tree)


def test_untrusted_owner_is_rejected(verifier, staged_tree):
    with pytest.raises(verifier.InstallationError, match="Not owned by root"):
        verifier.verify_deployment(staged_tree, owner_uid=os.getuid() + 1,
                                   check_ancestors=False)


def test_preflight_runs_before_venv_and_installer_uses_release_lock():
    unit = (ROOT / "deploy/systemd/journeyman.service").read_text()
    assert "ExecStartPre=/usr/bin/python3 -I /usr/local/sbin/journeyman-verify-controller-installation" in unit
    assert "ExecStart=/opt/journeyman/venv/bin/python3 -I " in unit
    tasks = yaml.safe_load((ROOT / "deploy/ansible/install-journeyman.yml").read_text())[0]["tasks"]
    tasks_by_name = {task["name"]: task for task in tasks}
    verify_index = next(i for i, task in enumerate(tasks) if task["name"].startswith("Verify trusted staged"))
    for name in (
        "Create canonical application virtual environment",
        "Install Journeyman Python dependencies through proxy",
        "Install Journeyman Python dependencies without proxy",
        "Install privileged Nginx apply helper",
    ):
        task = tasks_by_name[name]
        assert tasks.index(task) > verify_index
        assert "become_user" not in task
        if "dependencies" in name:
            assert "/opt/journeyman/requirements-postgresql.lock" in task["ansible.builtin.command"]["argv"]
    root = next(item for item in tasks_by_name["Create Journeyman system directories"]["loop"]
                if item["path"] == "/opt/journeyman")
    assert root["owner"] == root["group"] == "root"
