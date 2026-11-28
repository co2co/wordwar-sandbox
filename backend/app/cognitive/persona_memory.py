from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import shutil
import threading
from typing import Callable

DEFAULT_ENTITIES_DIR = Path("seed") / "entities"
DEFAULT_RUNTIME_DIR = Path("runtime")
DEFAULT_MEMORY_BUDGET = 1800

_FILE_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()
_COMPACT_SERIAL_LOCK = threading.Lock()


def _get_lock(key: str) -> threading.RLock:
    with _LOCKS_GUARD:
        lock = _FILE_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _FILE_LOCKS[key] = lock
        return lock


def _safe_id(raw: str) -> str:
    return "".join(ch if (ch.isalnum() or ch in ("_", "-", ".")) else "_" for ch in raw.strip()) or "unknown"


def _read_optional(path: Path) -> str:
    return path.read_text(encoding="utf-8").strip() if path.exists() else ""


def get_entities_dir(entities_dir: Path | None = None) -> Path:
    if entities_dir is not None:
        return entities_dir
    env = os.environ.get("CANGLAN_ENTITIES_DIR")
    return Path(env) if env else DEFAULT_ENTITIES_DIR


def get_runtime_dir(runtime_dir: Path | None = None) -> Path:
    if runtime_dir is not None:
        return runtime_dir
    env = os.environ.get("CANGLAN_RUNTIME_DIR")
    return Path(env) if env else DEFAULT_RUNTIME_DIR


def save_scope_dir(save_id: str, runtime_dir: Path | None = None) -> Path:
    """Strictly save-scoped runtime memory directory (Mode B)."""
    return get_runtime_dir(runtime_dir) / "saves" / _safe_id(save_id)


def load_world(entities_dir: Path | None = None) -> str:
    return _read_optional(get_entities_dir(entities_dir) / "WORLD.md")


def load_shared_memory(save_id: str, runtime_dir: Path | None = None) -> str:
    return _read_optional(save_scope_dir(save_id, runtime_dir) / "SHARED_MEMORY.md")


def append_shared_memory(save_id: str, line: str, runtime_dir: Path | None = None, max_chars: int = 1600) -> None:
    text = (line or "").strip()
    if not text:
        return
    path = save_scope_dir(save_id, runtime_dir) / "SHARED_MEMORY.md"
    lock = _get_lock(str(path.resolve()))
    with lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        existing = _read_optional(path)
        lines = [ln for ln in existing.splitlines() if ln.strip()]
        if text not in lines:
            lines.append(f"- {text}" if not text.startswith("-") else text)
        joined = "\n".join(lines)
        while len(joined) > max_chars and len(lines) > 3:
            lines.pop(0)
            joined = "\n".join(lines)
        tmp = path.with_suffix(".md.tmp")
        tmp.write_text(joined + "\n", encoding="utf-8")
        os.replace(tmp, path)


def soul_path(entity_id: str, entities_dir: Path | None = None) -> Path:
    return get_entities_dir(entities_dir) / _safe_id(entity_id) / "SOUL.md"


def load_soul(entity_id: str, entities_dir: Path | None = None) -> str:
    return _read_optional(soul_path(entity_id, entities_dir))


def save_soul(entity_id: str, content: str, entities_dir: Path | None = None) -> str:
    """Human-author-only API for updating SOUL.md (never called by LLM memory pipelines)."""
    text = (content or "").strip()
    if len(text) < 10:
        raise ValueError("SOUL.md 内容过短（至少 10 字符）")
    if len(text) > 4000:
        raise ValueError("SOUL.md 内容过长（上限 4000 字符）")
    path = soul_path(entity_id, entities_dir)
    lock = _get_lock(str(path.resolve()))
    with lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".md.tmp")
        tmp.write_text(text + "\n", encoding="utf-8")
        os.replace(tmp, path)
    return text


def memory_path(entity_id: str, save_id: str, runtime_dir: Path | None = None) -> Path:
    return save_scope_dir(save_id, runtime_dir) / _safe_id(entity_id) / "MEMORY.md"


def load_memory(entity_id: str, save_id: str, runtime_dir: Path | None = None) -> str:
    return _read_optional(memory_path(entity_id, save_id, runtime_dir))


def save_memory_atomic(
    entity_id: str,
    save_id: str,
    new_content: str,
    runtime_dir: Path | None = None,
    max_snapshots: int = 8,
    min_chars: int = 10,
    max_chars: int = 3600,
) -> bool:
    """Validate, snapshot, and atomically write a single entity's MEMORY.md."""
    text = (new_content or "").strip()
    if len(text) < min_chars or len(text) > max_chars:
        return False

    path = memory_path(entity_id, save_id, runtime_dir)
    lock = _get_lock(str(path.resolve()))
    with lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            snap_dir = path.parent / ".snapshots"
            snap_dir.mkdir(exist_ok=True)
            ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            shutil.copy2(path, snap_dir / f"MEMORY.{ts}.md")
            snaps = sorted(snap_dir.glob("MEMORY.*.md"))
            for old in snaps[:-max_snapshots]:
                old.unlink(missing_ok=True)

        tmp = path.with_suffix(".md.tmp")
        tmp.write_text(text + "\n", encoding="utf-8")
        os.replace(tmp, path)
        return True


def append_turn_memory(
    entity_id: str,
    save_id: str,
    turn: int,
    label: str,
    note: str,
    runtime_dir: Path | None = None,
    char_budget: int = DEFAULT_MEMORY_BUDGET,
) -> bool:
    """Track 1: Zero-extra-LLM-call synchronous incremental memory bookkeeping."""
    clean_note = (note or "").strip().replace("\n", " ")
    if not clean_note:
        return False

    existing = load_memory(entity_id, save_id, runtime_dir)
    tag = f"[T{turn} {label}]"
    entry_line = f"- {tag} {clean_note}"

    if not existing:
        now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
        content = (
            f"---\nentity_id: {entity_id}\nsave_id: {save_id}\n"
            f"updated_at: {now_iso}\nturn_count: {turn}\nchar_budget: {char_budget}\n---\n\n"
            f"## 核心关系与印象\n- 尚待各国交锋与遣使往来后形成判断。\n\n"
            f"## 关键经历与主观事实\n{entry_line}\n\n"
            f"## 未完承诺与当前执念\n- 暂无。\n\n"
            f"## 近期亲历摘要\n{entry_line}"
        )
        return save_memory_atomic(entity_id, save_id, content, runtime_dir=runtime_dir, max_chars=char_budget * 2)

    lines = [ln for ln in existing.splitlines() if not ln.strip().startswith(f"- {tag}")]
    lines.append(entry_line)
    return save_memory_atomic(entity_id, save_id, "\n".join(lines), runtime_dir=runtime_dir, max_chars=char_budget * 2)


def list_memory_snapshots(entity_id: str, save_id: str, runtime_dir: Path | None = None) -> list[str]:
    snap_dir = memory_path(entity_id, save_id, runtime_dir).parent / ".snapshots"
    if not snap_dir.exists():
        return []
    return [p.name for p in sorted(snap_dir.glob("MEMORY.*.md"), reverse=True)]


def rollback_memory(entity_id: str, save_id: str, snapshot_name: str, runtime_dir: Path | None = None) -> bool:
    path = memory_path(entity_id, save_id, runtime_dir)
    snap_file = path.parent / ".snapshots" / Path(snapshot_name).name
    if not snap_file.exists():
        return False
    content = snap_file.read_text(encoding="utf-8")
    return save_memory_atomic(entity_id, save_id, content, runtime_dir=runtime_dir)


def reset_memory(entity_id: str, save_id: str, runtime_dir: Path | None = None) -> None:
    path = memory_path(entity_id, save_id, runtime_dir)
    lock = _get_lock(str(path.resolve()))
    with lock:
        if path.exists():
            snap_dir = path.parent / ".snapshots"
            snap_dir.mkdir(exist_ok=True)
            ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            shutil.copy2(path, snap_dir / f"MEMORY.{ts}.md")
            path.unlink(missing_ok=True)


def compact_memory_serial(
    entity_id: str,
    save_id: str,
    visible_logs: list[str],
    summarizer_fn: Callable[[str, list[str], int], str],
    runtime_dir: Path | None = None,
    char_budget: int = DEFAULT_MEMORY_BUDGET,
) -> bool:
    """
    Track 2: Serial compaction triggered when MEMORY.md approaches budget (>= 85%).
    Never touches SOUL.md; discards malformed output without breaking main flow.
    """
    with _COMPACT_SERIAL_LOCK:
        current = load_memory(entity_id, save_id, runtime_dir)
        try:
            compacted = (summarizer_fn(current, visible_logs, char_budget) or "").strip()
        except Exception:
            return False

        if "## " not in compacted or len(compacted) < 20 or len(compacted) > int(char_budget * 1.2):
            return False
        return save_memory_atomic(
            entity_id,
            save_id,
            compacted,
            runtime_dir=runtime_dir,
            max_chars=int(char_budget * 1.25),
        )
