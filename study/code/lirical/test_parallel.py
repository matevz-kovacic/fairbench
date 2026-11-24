"""Concurrent patient isolation, parent-thread commits and child shutdown."""

from concurrent.futures import CancelledError
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Barrier, Event, Lock, Thread, get_ident
import time
import unittest
from unittest.mock import patch

from lirical import measurement, operations
from lirical.measurement import parallel


class ParallelTest(unittest.TestCase):
    def test_bounded_execution_and_parent_thread_commits(self):
        parent = get_ident()
        gate = Barrier(2, timeout=5)
        lock = Lock()
        active = maximum = 0
        recorded = {}

        def execute(job, cancel):
            nonlocal active, maximum
            self.assertNotEqual(get_ident(), parent)

            with lock:
                active += 1
                maximum = max(maximum, active)

            try:
                gate.wait()

                if job == 3:
                    raise RuntimeError("native failure")

                return job * 2

            finally:
                with lock:
                    active -= 1

        def consume(job, value, error):
            self.assertEqual(get_ident(), parent)
            recorded[job] = (value, str(error) if error else None)

        parallel.run(range(6), execute, consume, 2)
        self.assertEqual(maximum, 2)
        self.assertEqual(active, 0)
        self.assertEqual(recorded, {i: (None, "native failure") if i == 3 else (i * 2, None) for i in range(6)})

    def test_commit_failure_or_interrupt_drains_running_worker(self):
        for exception in (ValueError("rank verification failed"), KeyboardInterrupt()):
            with self.subTest(exception=type(exception).__name__):
                started, drained = Event(), Event()
                launched = []

                def execute(job, cancel):
                    launched.append(job)

                    if job == 0:
                        self.assertTrue(started.wait(5))
                        return job

                    started.set()

                    try:
                        self.assertTrue(cancel.wait(5))
                        raise CancelledError()

                    finally:
                        drained.set()

                def consume(job, value, error):
                    raise exception

                with self.assertRaises(type(exception)):
                    parallel.run(range(1000), execute, consume, 2)

                self.assertEqual(sorted(launched), [0, 1])
                self.assertTrue(drained.is_set())

    def test_worker_interrupt_is_not_demoted_to_patient_failure(self):
        def execute(job, cancel):
            raise KeyboardInterrupt()

        with patch.object(measurement.storage, "save") as save:
            with self.assertRaises(KeyboardInterrupt):
                parallel.run([1], execute, lambda *args: save(*args), 2)

        save.assert_not_called()

    def test_parallel_patient_path_commits_scores_and_failures_on_parent(self):
        parent = get_ident()
        jobs = [{"dataset_id": "snapshot", "patient_id": str(i)} for i in range(4)]
        cases = {str(i): {"truth": {"entrez_id": str(i)}} for i in range(4)}
        gate = Barrier(2, timeout=5)
        commits = {}
        progress = []

        def execute(patient, snapshot, engine, settings, work, *, cancel, phenotype_expectation):
            self.assertNotEqual(parent, get_ident())
            gate.wait()

            if patient == "1":
                raise RuntimeError("case 1 failed")

            return ([{"id": patient, "score": 1}], {"input": patient})

        def record(job, truth, results, value, error):
            self.assertEqual(parent, get_ident())
            self.assertEqual(truth, cases[job["patient_id"]]["truth"])
            commits[job["patient_id"]] = error if error else value

        def update(*args, **kwargs):
            self.assertEqual(parent, get_ident())
            progress.append(args[3])

        with (patch.object(measurement.native, "run", side_effect=execute),
              patch.object(measurement, "_record", side_effect=record),
              patch.object(measurement, "_progress", side_effect=update)):
            measurement._patients(jobs, {str(i): str(i) for i in range(4)}, cases,
                                  None, None, {}, None, None, None, 2, {str(i): {} for i in range(4)})

        self.assertEqual(set(commits), {"0", "1", "2", "3"})
        self.assertIsInstance(commits["1"], RuntimeError)
        self.assertEqual(progress, [0, 1, 2, 3, 4])


class CancellationTest(unittest.TestCase):
    def test_actual_child_stops_before_workspace_cleanup(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            stop = Event()
            children = []
            real_launch = subprocess.Popen

            def launch(*args, **kwargs):
                child = real_launch(*args, **kwargs)
                children.append(child)
                return child

            def cancel_when_ready():
                deadline = time.monotonic() + 5

                while not list(root.rglob("ready")) and time.monotonic() < deadline:
                    time.sleep(.01)

                stop.set()

            canceller = Thread(target=cancel_when_ready)
            canceller.start()

            try:
                with operations.workspace(root, "patient-") as work:
                    script = "from pathlib import Path; import time; Path(" + repr(str(work / "ready")) + ").touch(); time.sleep(30)"

                    with patch.object(operations.subprocess, "Popen", side_effect=launch):
                        with self.assertRaises(CancelledError):
                            operations.execute([sys.executable, "-c", script], work / "run.log", timeout=60, cancel=stop)

                    self.assertEqual(len(children), 1)
                    self.assertIsNotNone(children[0].poll())

            finally:
                canceller.join(timeout=6)

            self.assertEqual(list(root.iterdir()), [])

    def test_cancel_before_launch_creates_no_child(self):
        cancel = Event()
        cancel.set()

        with patch.object(operations.subprocess, "Popen") as launch:
            with self.assertRaises(CancelledError):
                operations.execute(["java"], "unused.log", timeout=10, cancel=cancel)

        launch.assert_not_called()

    def test_timeout_still_terminates_child_with_cancellation_enabled(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaises(subprocess.TimeoutExpired):
                operations.execute([sys.executable, "-c", "import time; time.sleep(30)"],
                                   Path(temporary) / "run.log", timeout=.1, cancel=Event())


if __name__ == "__main__":
    unittest.main()
