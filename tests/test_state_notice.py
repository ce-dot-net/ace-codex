import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "ace-codex" / "runtime"))

import hook_entry  # noqa: E402
from ace_codex import runtime_state_dir, write_json  # noqa: E402
from test_state_out_of_repo import _walk  # noqa: E402


def test_notice_once_and_marker_stays_out_of_project(tmp_path: Path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    repo = tmp_path / "proj"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    write_json(repo / ".codex" / "ace.json", {"org_id": "o", "project_id": "p"})
    before = _walk(repo)

    first = hook_entry.with_state_notice(repo, {})
    second = hook_entry.with_state_notice(repo, {})

    msg = first["systemMessage"]
    assert "~/.codex/ace-codex/proj-" in msg and str(home) not in msg
    assert "can be removed" in msg
    assert "systemMessage" not in second
    assert _walk(repo) == before
    assert (runtime_state_dir(repo) / ".notice-shown").exists()
