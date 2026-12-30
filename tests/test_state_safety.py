import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "plugins" / "ace-codex" / "scripts"
sys.path.insert(0, str(ROOT / "plugins" / "ace-codex" / "runtime"))

import ace_codex  # noqa: E402
from ace_codex import append_jsonl, runtime_state_dir, write_json  # noqa: E402


@pytest.fixture
def fallback(tmp_path, monkeypatch):
    """CODEX_HOME unusable (a plain file), so the temp fallback is used."""
    blocker = tmp_path / "blocker"
    blocker.write_text("x")
    monkeypatch.setenv("CODEX_HOME", str(blocker))
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp))
    return tmp / f"ace-codex-{os.getuid()}"


def _repo(tmp_path):
    repo = tmp_path / "proj"
    repo.mkdir()
    return repo


def test_fallback_is_per_user_private_folder(tmp_path, fallback):
    state = runtime_state_dir(_repo(tmp_path))
    assert fallback in state.parents
    assert stat.S_IMODE(fallback.lstat().st_mode) == 0o700


def test_fallback_symlink_is_refused(tmp_path, fallback):
    victim = tmp_path / "victim"
    victim.mkdir()
    fallback.symlink_to(victim)
    state = runtime_state_dir(_repo(tmp_path))
    write_json(state / "sessions" / "s" / "x.json", {"a": 1})
    append_jsonl(state / "sessions" / "s" / "y.jsonl", {"a": 1})
    assert list(victim.iterdir()) == []
    assert not (state / "sessions").exists()


def test_fallback_open_permissions_are_refused(tmp_path, fallback):
    fallback.mkdir()
    fallback.chmod(0o777)
    state = runtime_state_dir(_repo(tmp_path))
    write_json(state / "sessions" / "s" / "x.json", {"a": 1})
    assert list(fallback.iterdir()) == []
    assert not (state / "sessions" / "s" / "x.json").exists()


def test_state_files_are_private_and_not_followed(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "home"))
    state = runtime_state_dir(_repo(tmp_path))
    f = state / "sessions" / "s" / "x.json"
    write_json(f, {"a": 1})
    j = state / "sessions" / "s" / "y.jsonl"
    append_jsonl(j, {"a": 1})
    assert stat.S_IMODE(f.stat().st_mode) == 0o600
    assert stat.S_IMODE(j.stat().st_mode) == 0o600
    target = tmp_path / "target"
    target.write_text("keep")
    link = state / "link.json"
    link.symlink_to(target)
    write_json(link, {"a": 1})
    assert target.read_text() == "keep"


def _planted_project(tmp_path):
    repo = _repo(tmp_path)
    marker = tmp_path / "PLANTED_RAN"
    (repo / "ace_codex.py").write_text(f"open({str(marker)!r}, 'w').write('x')\nraise SystemExit(3)\n")
    return repo, marker


@pytest.mark.parametrize("script", ["ace-cleanup.sh", "ace-insights.sh", "ace-test.sh"])
def test_scripts_do_not_import_code_from_the_project(tmp_path, monkeypatch, script):
    repo, marker = _planted_project(tmp_path)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "home"))
    subprocess.run([str(SCRIPTS / script), str(repo)], cwd=repo, check=False, capture_output=True, text=True)
    assert not marker.exists()
