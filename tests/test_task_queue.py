"""Pure-stdlib unit tests for `openzenless.task_queue`."""
from __future__ import annotations

import threading
import time
import unittest

from openzenless.task_queue import TaskQueueEngine


class TaskQueueTests(unittest.TestCase):
    def test_fifo_sequential_execution_and_logs(self):
        events: list[tuple[str, dict]] = []
        active_now = [0]
        max_concurrent = [0]
        order: list[str] = []

        def _on_ev(name, payload):
            if isinstance(payload, dict):
                events.append((name, payload))

        q = TaskQueueEngine(on_event=_on_ev)
        try:
            done_evt = threading.Event()

            def _make_job(label: str, last: bool = False):
                def _run(cb):
                    active_now[0] += 1
                    max_concurrent[0] = max(max_concurrent[0], active_now[0])
                    cb(f"[{label}] 50% working")
                    time.sleep(0.02)
                    order.append(label)
                    cb(f"[2/2] {label} finished")
                    active_now[0] -= 1
                    if last:
                        done_evt.set()
                    return 0

                return _run

            t1 = q.enqueue("First", _make_job("one"), category="characters", dest_dir="/tmp/a")
            t2 = q.enqueue("Second", _make_job("two", last=True), category="maps", dest_dir="/tmp/b")
            self.assertTrue(done_evt.wait(timeout=3.0))
            time.sleep(0.05)

            self.assertEqual(max_concurrent[0], 1)
            self.assertEqual(order, ["one", "two"])
            snaps = {s["task_id"]: s for s in q.snapshot()}
            self.assertEqual(snaps[t1.task_id]["status"], "done")
            self.assertEqual(snaps[t2.task_id]["status"], "done")
            self.assertEqual(snaps[t2.task_id]["progress"], 100)
            self.assertEqual(len(q.get_logs(t1.task_id)), 2)
            self.assertTrue(any(ev == "idle" for ev, _ in events))
        finally:
            q.shutdown(wait_timeout=2.0)

    def test_cancel_running_and_queued_and_reorder_retry_clear(self):
        cancel_flag = threading.Event()
        started_1 = threading.Event()
        release_1 = threading.Event()

        q = TaskQueueEngine(
            cancel_active_cb=cancel_flag.set,
            reset_cancel_cb=cancel_flag.clear,
        )
        try:
            def _job_blocking(cb):
                started_1.set()
                release_1.wait(timeout=3.0)
                if cancel_flag.is_set():
                    cb("Cancelled mid-work")
                    return 130
                return 0

            ran: list[str] = []
            done_rest = threading.Event()

            def _job_quick(tag: str, set_done: bool = False):
                def _run(_cb):
                    ran.append(tag)
                    if set_done:
                        done_rest.set()
                    return 0

                return _run

            t1 = q.enqueue("Job 1", _job_blocking)
            self.assertTrue(started_1.wait(timeout=2.0))

            # Enqueue 3 queued jobs while paused so we can test move + cancel_queued
            q.set_paused(True)
            t2 = q.enqueue("Job 2", _job_quick("two"))
            t3 = q.enqueue("Job 3", _job_quick("three"))
            t4 = q.enqueue("Job 4", _job_quick("four", set_done=True))

            # Cancel running t1 -> release it -> should end as cancelled
            self.assertTrue(q.cancel_task(t1.task_id))
            release_1.set()
            time.sleep(0.05)
            snaps = {s["task_id"]: s for s in q.snapshot()}
            self.assertEqual(snaps[t1.task_id]["status"], "cancelled")

            # Reorder t3 before t2, cancel t2
            self.assertTrue(q.move_task(t3.task_id, -1))
            self.assertTrue(q.cancel_task(t2.task_id))
            q.set_paused(False)
            self.assertTrue(done_rest.wait(timeout=3.0))
            time.sleep(0.05)

            self.assertEqual(ran, ["three", "four"])

            # Retry cancelled t2 -> runs and completes
            done_retry = threading.Event()
            t_fail = q.enqueue("Failing", lambda _cb: (_ for _ in ()).throw(RuntimeError("boom")))
            time.sleep(0.05)
            snaps = {s["task_id"]: s for s in q.snapshot()}
            self.assertEqual(snaps[t_fail.task_id]["status"], "failed")
            self.assertEqual(snaps[t_fail.task_id]["error"], "boom")

            t_ret = q.retry_task(t2.task_id)
            self.assertIsNotNone(t_ret)
            time.sleep(0.05)
            self.assertEqual(ran, ["three", "four", "two"])

            self.assertGreaterEqual(q.clear_finished(), 4)
            self.assertEqual(q.snapshot(), [])
            self.assertFalse(done_retry.is_set())
        finally:
            q.shutdown(wait_timeout=2.0)


if __name__ == "__main__":
    unittest.main()
