import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "ace-codex" / "runtime"))

import hook_entry  # noqa: E402
from ace_codex import runtime_state_dir, write_json  # noqa: E402


def _project(base: Path, name: str) -> Path:
    repo = base / name
    repo.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    write_json(repo / ".codex" / "ace.json", {"org_id": "o", "project_id": "p", "verbosity": "detailed"})
    return repo


def _walk(repo: Path) -> dict:
    found = {}
    for dirpath, dirnames, filenames in os.walk(repo):
        dirnames[:] = [d for d in dirnames if d != ".git"]
        for name in dirnames + filenames:
            path = Path(dirpath) / name
            found[str(path)] = path.stat().st_mtime_ns if path.is_file() else None
    return found


def test_hooks_write_nothing_into_the_project(tmp_path: Path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("CODEX_HOME", str(home))
    repo = _project(tmp_path / "work", "proj")
    hook_entry.whoami = lambda: type("R", (), {"data": {"authenticated": True}})()
    hook_entry.search = lambda prompt, binding, session_id=None: type(
        "R", (), {"data": {"similar_patterns": [{"id": "p1", "domain": "auth", "content": "x", "confidence": 0.9, "helpful": 1}]}}
    )()
    before = _walk(repo)

    event = {"cwd": str(repo), "session_id": "s1"}
    hook_entry.handle_user_prompt_submit({**event, "prompt": "implement jwt auth"})
    hook_entry.handle_post_tool_use({**event, "tool_name": "Read", "tool_input": {"file_path": "a.py"}})

    assert _walk(repo) == before
    state = runtime_state_dir(repo)
    assert home in state.parents
    assert (state / "sessions" / "s1" / "retrieval_state.json").exists()
    assert (state / "sessions" / "s1" / "hook_events.jsonl").exists()
    assert (state / "workspace" / "domains.json").exists()


def test_two_projects_get_two_state_folders(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "home"))
    a = _project(tmp_path / "x", "app")
    b = _project(tmp_path / "y", "app")
    assert runtime_state_dir(a) != runtime_state_dir(b)
    assert runtime_state_dir(a).name.startswith("app-")
    assert runtime_state_dir(a) == runtime_state_dir(a)


def test_codex_home_override_is_honoured(tmp_path: Path, monkeypatch):
    repo = _project(tmp_path, "proj")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "one"))
    first = runtime_state_dir(repo)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "two"))
    second = runtime_state_dir(repo)
    assert (tmp_path / "one") in first.parents
    assert (tmp_path / "two") in second.parents
