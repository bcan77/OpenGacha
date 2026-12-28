"""Pure-stdlib sequential background task queue engine for OpenZenless exports."""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Callable


_PCT_RE = re.compile(r"\b(\d{1,3})%")
_RATIO_RE = re.compile(r"\[(\d+)\s*/\s*(\d+)\]")
_LABELED_RATIO_RE = re.compile(
    r"(?:batch|so far:|extracted|exported|decoded|copied)\s+(\d+)\s*/\s*(\d+)",
    re.IGNORECASE,
)
_EXIT_CODE_ONLY_RE = re.compile(r"^exited with code \d+$", re.IGNORECASE)
_MEANINGFUL_ERR_MARKERS = (
    "ERROR:",
    "[ERROR]",
    "[rust:err]",
    "[CDN] WARNING:",
    "No .blk files resolved",
    "has no mesh",
    "No exportable meshes",
    "No AnimatorEventPattern",
    "is unavailable",
    "Exception:",
    "failed",
)


def extract_meaningful_error(logs: list[str] | tuple[str, ...], rc: int, err_msg: str = "") -> str:
    """Return the most informative failure line from task logs instead of a bare exit code."""
    clean_err = str(err_msg or "").strip()
    if clean_err and not _EXIT_CODE_ONLY_RE.match(clean_err):
        return clean_err
    fallback_hit = ""
    for raw in reversed(logs or ()):
        line = str(raw or "").strip()
        if not line:
            continue
        low = line.lower()
        for marker in _MEANINGFUL_ERR_MARKERS:
            ml = marker.lower()
            if ml in low:
                if ml in ("error:", "[error]", "[rust:err]", "no .blk files resolved", "no exportable meshes", "no animatoreventpattern", "is unavailable"):
                    return f"{line[:360]} (exit {rc})"
                if not fallback_hit:
                    fallback_hit = line
                break
    if fallback_hit:
        return f"{fallback_hit[:360]} (exit {rc})"
    return f"Exited with code {rc}"


@dataclass
class ExportTask:
    """Represents one queued, active, or completed export/indexing task."""

    task_id: str
    title: str
    fn: Callable[[Callable[[str], None]], int] = field(repr=False)
    category: str = ""
    dest_dir: str = ""
    status: str = "queued"  # queued | running | done | failed | cancelled
    progress: int = 0       # 0..100, or -1 while indeterminate
    status_text: str = "Queued"
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    return_code: int | None = None
    error: str = ""
    logs: list[str] = field(default_factory=list)

    def elapsed_seconds(self) -> float:
        if self.started_at is None:
            return 0.0
        end_t = self.finished_at if self.finished_at is not None else time.time()
        return max(0.0, end_t - self.started_at)

    def to_dict(self) -> dict:
        """Return a thread-safe JSON-serializable snapshot without the callable."""
        return {
            "task_id": self.task_id,
            "title": self.title,
            "category": self.category,
            "dest_dir": self.dest_dir,
            "status": self.status,
            "progress": self.progress,
            "status_text": self.status_text,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "elapsed": self.elapsed_seconds(),
            "return_code": self.return_code,
            "error": self.error,
            "log_count": len(self.logs),
        }


def _parse_progress_hint(msg: str) -> int | None:
    m_ratio = _RATIO_RE.search(msg)
    if m_ratio:
        cur = int(m_ratio.group(1))
        tot = int(m_ratio.group(2))
        if tot > 0:
            return max(0, min(100, int(cur * 100 / tot)))
    m_labeled = _LABELED_RATIO_RE.search(msg)
    if m_labeled:
        cur = int(m_labeled.group(1))
        tot = int(m_labeled.group(2))
        if tot > 0:
            return max(0, min(100, int(cur * 100 / tot)))
    m_pct = _PCT_RE.search(msg)
    if m_pct:
        val = int(m_pct.group(1))
        if 0 <= val <= 100:
            return val
    return None


class TaskQueueEngine:
    """Single-worker FIFO sequential export runner with cancel, pause, retry, and reorder."""

    def __init__(
        self,
        on_event: Callable[[str, object], None] | None = None,
        cancel_active_cb: Callable[[], None] | None = None,
        reset_cancel_cb: Callable[[], None] | None = None,
        before_start_cb: Callable[[dict], None] | None = None,
        max_log_lines: int = 2000,
    ):
        self._on_event = on_event
        self._cancel_active_cb = cancel_active_cb
        self._reset_cancel_cb = reset_cancel_cb
        self._before_start_cb = before_start_cb
        self._max_log_lines = max(50, int(max_log_lines))

        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._tasks: list[ExportTask] = []
        self._seq = 0
        self._paused = False
        self._shutdown = False
        self._cancel_requested_for: set[str] = set()
        self._current_task_id: str | None = None

        self._worker = threading.Thread(target=self._worker_loop, name="OpenZenlessTaskQueue", daemon=True)
        self._worker.start()

    def _emit(self, event_name: str, payload: object) -> None:
        if self._on_event is not None:
            try:
                self._on_event(event_name, payload)
            except Exception:
                pass

    def enqueue(
        self,
        title: str,
        fn: Callable[[Callable[[str], None]], int],
        *,
        category: str = "",
        dest_dir: str = "",
    ) -> ExportTask:
        """Append a new task to the tail of the queue and wake the worker."""
        with self._cond:
            if self._shutdown:
                raise RuntimeError("TaskQueueEngine has been shut down")
            self._seq += 1
            tid = f"job-{self._seq}"
            task = ExportTask(
                task_id=tid,
                title=str(title or f"Task {self._seq}"),
                fn=fn,
                category=str(category or ""),
                dest_dir=str(dest_dir or ""),
            )
            self._tasks.append(task)
            snap = task.to_dict()
            self._cond.notify_all()
        self._emit("enqueued", snap)
        return task

    def _find_task_locked(self, task_id: str) -> tuple[int, ExportTask | None]:
        for idx, t in enumerate(self._tasks):
            if t.task_id == task_id:
                return idx, t
        return -1, None

    def cancel_task(self, task_id: str) -> bool:
        """Cancel a queued or currently running task."""
        call_active = False
        snap: dict | None = None
        with self._cond:
            _, task = self._find_task_locked(task_id)
            if task is None:
                return False
            if task.status == "queued":
                task.status = "cancelled"
                task.status_text = "Cancelled"
                task.finished_at = time.time()
                task.return_code = 130
                snap = task.to_dict()
                self._cond.notify_all()
            elif task.status == "running":
                self._cancel_requested_for.add(task_id)
                task.status_text = "Cancelling..."
                snap = task.to_dict()
                call_active = True
            else:
                return False
        if call_active and self._cancel_active_cb is not None:
            try:
                self._cancel_active_cb()
            except Exception:
                pass
        if snap is not None:
            ev = "finished" if snap["status"] == "cancelled" else "updated"
            self._emit(ev, snap)
        return True

    def cancel_all(self) -> int:
        """Cancel all queued tasks immediately and signal cancellation to the running task."""
        cancelled_snaps: list[dict] = []
        active_id: str | None = None
        now = time.time()
        with self._cond:
            for t in self._tasks:
                if t.status == "queued":
                    t.status = "cancelled"
                    t.status_text = "Cancelled"
                    t.finished_at = now
                    t.return_code = 130
                    cancelled_snaps.append(t.to_dict())
                elif t.status == "running":
                    self._cancel_requested_for.add(t.task_id)
                    t.status_text = "Cancelling..."
                    active_id = t.task_id
                    cancelled_snaps.append(t.to_dict())
            self._cond.notify_all()
        if active_id is not None and self._cancel_active_cb is not None:
            try:
                self._cancel_active_cb()
            except Exception:
                pass
        for s in cancelled_snaps:
            self._emit("finished" if s["status"] == "cancelled" else "updated", s)
        return len(cancelled_snaps)

    def remove_task(self, task_id: str) -> bool:
        """Remove a non-running task from history/queue."""
        with self._cond:
            idx, task = self._find_task_locked(task_id)
            if task is None or task.status == "running":
                return False
            self._tasks.pop(idx)
            self._cond.notify_all()
        self._emit("removed", {"task_id": task_id})
        return True

    def move_task(self, task_id: str, delta: int) -> bool:
        """Reorder a queued task among other queued tasks (`delta < 0` moves earlier)."""
        if delta == 0:
            return False
        with self._cond:
            idx, task = self._find_task_locked(task_id)
            if task is None or task.status != "queued":
                return False
            queued_indices = [i for i, t in enumerate(self._tasks) if t.status == "queued"]
            qpos = queued_indices.index(idx)
            new_qpos = max(0, min(len(queued_indices) - 1, qpos + (1 if delta > 0 else -1)))
            if new_qpos == qpos:
                return False
            target_idx = queued_indices[new_qpos]
            self._tasks[idx], self._tasks[target_idx] = self._tasks[target_idx], self._tasks[idx]
            self._cond.notify_all()
        self._emit("reordered", {"task_id": task_id})
        return True

    def retry_task(self, task_id: str) -> ExportTask | None:
        """Re-enqueue a failed or cancelled task with the same callable and metadata."""
        with self._cond:
            _, orig = self._find_task_locked(task_id)
            if orig is None or orig.status in ("queued", "running"):
                return None
            title = orig.title
            fn = orig.fn
            cat = orig.category
            dest = orig.dest_dir
        return self.enqueue(title, fn, category=cat, dest_dir=dest)

    def clear_finished(self) -> int:
        """Remove all `done`, `failed`, and `cancelled` tasks from the list."""
        removed = 0
        with self._cond:
            kept: list[ExportTask] = []
            for t in self._tasks:
                if t.status in ("done", "failed", "cancelled"):
                    removed += 1
                else:
                    kept.append(t)
            self._tasks = kept
            self._cond.notify_all()
        if removed:
            self._emit("cleared", {"removed": removed})
        return removed

    def set_paused(self, paused: bool) -> None:
        """Pause or resume starting subsequent queued tasks (does not suspend active task)."""
        with self._cond:
            self._paused = bool(paused)
            self._cond.notify_all()
        self._emit("paused_changed", {"paused": self._paused})

    def is_paused(self) -> bool:
        with self._lock:
            return self._paused

    def counts(self) -> dict[str, int]:
        """Return counts by task status plus `active` (`queued + running`) and `total`."""
        c = {"queued": 0, "running": 0, "done": 0, "failed": 0, "cancelled": 0}
        with self._lock:
            for t in self._tasks:
                c[t.status] = c.get(t.status, 0) + 1
        c["active"] = c["queued"] + c["running"]
        c["total"] = sum(c[k] for k in ("queued", "running", "done", "failed", "cancelled"))
        return c

    def snapshot(self) -> list[dict]:
        """Return ordered list of `ExportTask.to_dict()` snapshots."""
        with self._lock:
            return [t.to_dict() for t in self._tasks]

    def get_logs(self, task_id: str) -> list[str]:
        """Return a copy of stored log lines for `task_id`."""
        with self._lock:
            _, t = self._find_task_locked(task_id)
            return list(t.logs) if t is not None else []

    def shutdown(self, wait_timeout: float = 3.0) -> None:
        """Cancel queued/running jobs and wait up to `wait_timeout` seconds for worker exit."""
        self.cancel_all()
        with self._cond:
            self._shutdown = True
            self._cond.notify_all()
        if self._worker.is_alive():
            self._worker.join(timeout=max(0.0, wait_timeout))

    def _next_queued_locked(self) -> ExportTask | None:
        for t in self._tasks:
            if t.status == "queued":
                return t
        return None

    def _worker_loop(self) -> None:
        while True:
            task: ExportTask | None = None
            with self._cond:
                while not self._shutdown:
                    if not self._paused:
                        task = self._next_queued_locked()
                        if task is not None:
                            break
                    self._cond.wait(timeout=0.5)
                if self._shutdown:
                    break
                assert task is not None
                task.status = "running"
                task.progress = -1
                task.status_text = "Running..."
                task.started_at = time.time()
                self._current_task_id = task.task_id
                start_snap = task.to_dict()

            self._emit("started", start_snap)
            if self._reset_cancel_cb is not None:
                try:
                    self._reset_cancel_cb()
                except Exception:
                    pass
            if self._before_start_cb is not None:
                try:
                    self._before_start_cb(start_snap)
                except Exception:
                    pass

            def _log_cb(raw_msg: str) -> None:
                msg = str(raw_msg or "").rstrip("\n")
                if not msg:
                    return
                pct_hint = _parse_progress_hint(msg)
                with self._lock:
                    task.logs.append(msg)
                    if len(task.logs) > self._max_log_lines:
                        del task.logs[: len(task.logs) - self._max_log_lines]
                    task.status_text = msg[:140]
                    if pct_hint is not None:
                        task.progress = pct_hint
                self._emit("log", {"task_id": task.task_id, "line": msg, "progress": task.progress})

            rc: int = 1
            err_msg = ""
            try:
                res = task.fn(_log_cb)
                rc = 0 if res is None else int(res)
            except Exception as exc:
                rc = 1
                err_msg = str(exc) or exc.__class__.__name__
                _log_cb(f"[ERROR] {err_msg}")

            with self._cond:
                was_cancelled = (task.task_id in self._cancel_requested_for) or rc == 130 or "cancelled" in err_msg.lower()
                self._cancel_requested_for.discard(task.task_id)
                self._current_task_id = None
                task.finished_at = time.time()
                task.return_code = rc
                if was_cancelled:
                    task.status = "cancelled"
                    task.status_text = "Cancelled"
                elif rc == 0:
                    task.status = "done"
                    task.progress = 100
                    task.status_text = "Completed"
                else:
                    task.status = "failed"
                    task.error = extract_meaningful_error(task.logs, rc, err_msg)
                    task.status_text = task.error[:140]
                fin_snap = task.to_dict()
                idle_now = self._next_queued_locked() is None
                self._cond.notify_all()

            self._emit("finished", fin_snap)
            if idle_now:
                self._emit("idle", self.counts())
