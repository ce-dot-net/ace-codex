from __future__ import annotations

import json
import re
import hashlib
import errno
import os
import stat
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


IMPLEMENTATION_KEYWORDS = (
    "implement",
    "build",
    "create",
    "fix",
    "debug",
    "refactor",
    "optimize",
    "migrate",
    "update",
    "add",
    "modify",
    "change",
    "edit",
    "enhance",
    "extend",
    "troubleshoot",
    "resolve",
    "diagnose",
    "integrate",
    "connect",
    "setup",
    "configure",
)

CONTROL_PROMPT_PATTERNS = (
    r"^/(plugins?|help|status)\b",
    r"^/ace[-:]",
    r"^@(ace-codex|ace-login|ace-configure|ace-bootstrap|ace-status)\b",
    r"^\$(ace-codex|ace-login|ace-configure|ace-bootstrap|ace-status)\b",
)

STATE_CHANGING_TOOL_MATCHERS = ("Edit", "Write", "Bash", "apply_patch", "NotebookEdit")
SAFE_PERMISSION_PREFIXES = ("ace-cli search", "ace-cli cache recall", "ace-cli learn", "ace-cli whoami", "ace-cli status")
ACE_REVIEW_RE = re.compile(r"ACE_REVIEW:\s*(?P<pct>\d+)%?\s*\|\s*(?P<time>[^|]+?)\s*\|\s*(?P<reason>.+)")


@dataclass
class ACEReview:
    helpful_pct: int
    time_saved: str
    reason: str


def classify_prompt_for_search(prompt: str) -> bool:
    text = prompt.strip().lower()
    if not text:
        return False
    if any(re.search(pattern, text) for pattern in CONTROL_PROMPT_PATTERNS):
        return False
    return True


def should_skip_learning(prompt: str) -> bool:
    text = prompt.strip().lower()
    return not text or any(re.search(pattern, text) for pattern in CONTROL_PROMPT_PATTERNS)


def has_substantial_work(tool_names: list[str]) -> bool:
    return any(any(marker in name for marker in STATE_CHANGING_TOOL_MATCHERS) for name in tool_names)


APPLY_PATCH_FILE_HEADER_RE = re.compile(
    r"^\*\*\*\s+(?:Add|Update|Delete)\s+File:\s*(.+?)\s*$",
    re.MULTILINE,
)
# Heuristic: a Bash arg looks like a path if it contains a slash and ends in
# one of these common code extensions. Avoid catching ad-hoc tokens.
BASH_FILE_ARG_RE = re.compile(
    r"(?:^|\s)((?:[\w./~-]|\\ )+\.(?:py|ts|tsx|js|jsx|rs|go|java|rb|php|c|cc|cpp|h|hpp|sh|bash|zsh|md|toml|json|yaml|yml|sql|html|css|scss|vue|svelte))(?=\s|$)"
)


def extract_codex_file_paths(tool_name: str, tool_input: dict) -> list[str]:
    """
    Codex hook events deliver `tool_input = {"command": "..."}` for both Bash
    and apply_patch — there is no `file_path` field. Pull file paths out of the
    command text so domain-shift detection has something to work with.
    """
    command = (tool_input or {}).get("command")
    if not command or not isinstance(command, str):
        return []

    if tool_name == "apply_patch":
        return [match.strip() for match in APPLY_PATCH_FILE_HEADER_RE.findall(command) if match.strip()]

    if tool_name == "Bash":
        # Only the last looks-like-a-source-file argument; Bash commands often
        # touch many irrelevant paths and we don't want to spam re-search.
        matches = BASH_FILE_ARG_RE.findall(command)
        return [matches[-1]] if matches else []

    return []


def _matched_domain(file_path: str, known_domains: list[str]) -> str | None:
    words = set(re.split(r"[/._-]+", file_path.lower()))
    for domain in known_domains:
        domain_words = [part for part in domain.lower().split("-") if len(part) >= 3]
        if any(word in words for word in domain_words):
            return domain
    return None


def _path_scope(file_path: str) -> tuple[str, str]:
    path = Path(file_path)
    return (path.parent.as_posix(), path.suffix.lower())


def detect_domain_shift(
    file_path: str,
    known_domains: list[str],
    last_domain: str | None = None,
    last_file_path: str | None = None,
) -> str | None:
    domain = _matched_domain(file_path, known_domains)
    if not domain:
        return None
    if domain != last_domain:
        return domain
    if last_file_path and _path_scope(file_path) != _path_scope(last_file_path):
        return domain
    return None


def parse_ace_review(message: str) -> ACEReview | None:
    match = ACE_REVIEW_RE.search(message)
    if not match:
        return None
    return ACEReview(
        helpful_pct=int(match.group("pct")),
        time_saved=match.group("time").strip(),
        reason=match.group("reason").strip(),
    )


def codex_home() -> Path:
    configured = os.environ.get("CODEX_HOME")
    if configured:
        return Path(configured).expanduser()
    return Path.home() / ".codex"


# Returned when no safe per-user folder can be had: nothing is persisted (writes are skipped).
NO_STATE = Path("/nonexistent/ace-codex-no-state")


def _private_dir(path: Path) -> bool:
    """Create `path` at 0700 if missing; accept it only if it is ours, private and not a symlink."""
    try:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = path.lstat()
    except OSError:
        return False
    return (
        stat.S_ISDIR(info.st_mode)
        and info.st_uid == os.getuid()
        and not info.st_mode & 0o077
    )


def runtime_state_dir(repo_root: Path) -> Path:
    """Per-user, per-project state folder, never inside the project.

    `${CODEX_HOME:-~/.codex}/ace-codex/<project-name>-<sha1 of resolved path [:12]>`.
    If that cannot be created, `<tmp>/ace-codex-<uid>/<same name>` (private, owner-only).
    If neither is safe, NO_STATE: the hooks keep working but persist nothing.
    State once kept in `<repo>/.codex/.ace-codex/` is left where it is (not read, not deleted).
    """
    resolved = repo_root.resolve()
    key = hashlib.sha1(str(resolved).encode("utf-8")).hexdigest()[:12]
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", resolved.name).strip("-.") or "project"
    folder = codex_home() / "ace-codex" / f"{name}-{key}"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o700)
        return folder
    except OSError:
        pass
    base = Path(tempfile.gettempdir()) / f"ace-codex-{os.getuid()}"
    folder = base / f"{name}-{key}"
    if _private_dir(base) and _private_dir(folder):
        return folder
    return NO_STATE


def state_notice_once(repo_root: Path) -> str | None:
    """One-line notice on the first run; the marker lives in the per-user folder."""
    folder = runtime_state_dir(repo_root)
    if folder == NO_STATE:
        return None
    marker = folder / ".notice-shown"
    if marker.exists():
        return None
    try:
        handle = _open_private(marker, os.O_TRUNC)
        if handle is None:
            return None
        with handle:
            handle.write("1\n")
    except Exception:
        return None
    shown = str(folder)
    home = str(Path.home())
    if shown.startswith(home + os.sep):
        shown = "~" + shown[len(home):]
    return (
        f"ACE: logs and state are now kept outside the project, in {shown}. "
        "Old files in the project's .codex/.ace-codex/ can be removed by you."
    )


def workspace_state_dir(repo_root: Path) -> Path:
    return runtime_state_dir(repo_root) / "workspace"


def sessions_state_dir(repo_root: Path) -> Path:
    return runtime_state_dir(repo_root) / "sessions"


def session_key(session_id: str | None) -> str:
    value = (session_id or "codex-session").strip() or "codex-session"
    return re.sub(r"[^A-Za-z0-9._-]+", "-", value)


def session_state_dir(repo_root: Path, session_id: str | None) -> Path:
    return sessions_state_dir(repo_root) / session_key(session_id)


def latest_session_state_dir(repo_root: Path) -> Path | None:
    sessions_dir = sessions_state_dir(repo_root)
    if not sessions_dir.exists():
        return None
    candidates = [path for path in sessions_dir.iterdir() if path.is_dir()]
    if not candidates:
        return None
    return max(candidates, key=lambda path: path.stat().st_mtime)


def repo_config_path(repo_root: Path) -> Path:
    return repo_root / ".codex" / "ace.json"


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text())
    except Exception:
        return default


def _open_private(path: Path, flags: int):
    """Open for writing at 0600 without following a final symlink (None if it is one)."""
    try:
        fd = os.open(path, flags | os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            return None
        raise
    return os.fdopen(fd, "w", encoding="utf-8")


def write_json(path: Path, payload: Any) -> None:
    if NO_STATE in path.parents:
        return
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle = _open_private(path, os.O_TRUNC)
    if handle is None:
        return
    with handle:
        handle.write(json.dumps(payload, indent=2) + "\n")


def append_jsonl(path: Path, payload: Any) -> None:
    if NO_STATE in path.parents:
        return
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle = _open_private(path, os.O_APPEND)
    if handle is None:
        return
    with handle:
        handle.write(json.dumps(payload, ensure_ascii=True))
        handle.write("\n")


def hook_events_path(repo_root: Path, session_id: str | None) -> Path:
    return session_state_dir(repo_root, session_id) / "hook_events.jsonl"


def build_review_request(patterns_injected: int, avg_relevance: int, tools_executed: int) -> str:
    return (
        f"Review prior ACE guidance as a human developer. {patterns_injected} patterns were injected "
        f"at roughly {avg_relevance}% relevance and {tools_executed} tools executed. "
        "Reply with: ACE_REVIEW: N% | Xm saved | one-line reason"
    )


def permission_decision(command: str) -> str | None:
    normalized = " ".join(command.split())
    for prefix in SAFE_PERMISSION_PREFIXES:
        if normalized.startswith(prefix):
            return "allow"
    return None


def search_warning_message(prompt: str) -> str:
    return f"ACE retrieval should run before state-changing work for: {prompt[:160]}"


_CODE_BLOCK_RE = re.compile(r"```.*?```", re.DOTALL)
_WHITESPACE_RE = re.compile(r"\s+")
PATTERN_RENDER_TOP_K = 10
PATTERN_RENDER_PER_LINE_CHARS = 120
PATTERN_RENDER_MAX_TOTAL_CHARS = 1500


def _is_mostly_code(content: str) -> bool:
    stripped = content.lstrip()
    return stripped.startswith("```") or content.count("```") >= 2


def _trim_pattern_content(content: str, max_chars: int = PATTERN_RENDER_PER_LINE_CHARS) -> str:
    cleaned = _CODE_BLOCK_RE.sub("[code omitted]", content)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[: max_chars - 1].rstrip() + "…"


def summarize_pattern(pattern: dict) -> str:
    domain = pattern.get("domain", "general")
    confidence = pattern.get("confidence", 0)
    helpful = pattern.get("helpful", 0)
    content = _trim_pattern_content(pattern.get("content", ""))
    return f"[{domain}] {content} (conf={confidence:.2f}, helpful={helpful})"


def render_patterns_context(
    patterns: list[dict],
    tag: str = "ace-patterns",
    top_k: int = PATTERN_RENDER_TOP_K,
    max_total_chars: int = PATTERN_RENDER_MAX_TOTAL_CHARS,
) -> str:
    """
    Render retrieved patterns as a compact `<ace-patterns>` block.

    Trusts ace-cli's relevance ranking (no local re-sort) so the most
    semantically relevant pattern stays first. Drops patterns whose body is
    mostly a code block — those are too long for inline injection and rarely
    useful as guidance. Each pattern's content is collapsed to a single line
    and trimmed to `PATTERN_RENDER_PER_LINE_CHARS`. Total output is capped at
    `max_total_chars` to avoid bloating the model's developer context.
    """
    if not patterns:
        return ""
    pool = [p for p in patterns if not _is_mostly_code(p.get("content", ""))]
    lines: list[str] = []
    total = len(tag) * 2 + len("<></>") + 2
    for pattern in pool[:top_k]:
        line = f"- {summarize_pattern(pattern)}"
        if total + len(line) + 1 > max_total_chars:
            break
        lines.append(line)
        total += len(line) + 1
    if not lines:
        return ""
    return f"<{tag}>\n" + "\n".join(lines) + f"\n</{tag}>"


def now_iso() -> str:
    return datetime.utcnow().isoformat() + "Z"
