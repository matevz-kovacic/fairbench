"""Processes cannot publish shared files concurrently; dead owners release locks."""

import multiprocessing
import tempfile
import unittest
from pathlib import Path

from . import locking


def hold(path, waiting, acquired, release):
    waiting.set()

    with locking.exclusive(path):
        acquired.set()
        release.wait(15)


class LockingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "resource.lock"
        self.context = multiprocessing.get_context("spawn")

    def worker(self):
        waiting, acquired, release = (self.context.Event() for _ in range(3))
        process = self.context.Process(target=hold, args=(self.path, waiting, acquired, release))
        process.start()
        self.addCleanup(self.stop, process, release)
        self.assertTrue(waiting.wait(10))

        return process, acquired, release

    @staticmethod
    def stop(process, release):
        if process.is_alive():
            release.set()

        process.join(3)

        if process.is_alive():
            process.terminate()
            process.join(3)

    def test_second_process_waits_for_owner(self):
        first, acquired, release = self.worker()
        self.assertTrue(acquired.wait(10))
        second, next_acquired, next_release = self.worker()
        self.assertFalse(next_acquired.wait(.2))
        release.set()
        self.assertTrue(next_acquired.wait(10))
        self.assertTrue(self.path.exists())

    def test_killed_owner_does_not_leave_a_stale_lock(self):
        first, acquired, release = self.worker()
        self.assertTrue(acquired.wait(10))
        second, next_acquired, next_release = self.worker()
        self.assertFalse(next_acquired.wait(.2))
        first.terminate()
        first.join(3)
        self.assertTrue(next_acquired.wait(10))

    def test_exception_releases_lock(self):
        with self.assertRaisesRegex(ValueError, "failure"):
            with locking.exclusive(self.path):
                raise ValueError("failure")

        process, acquired, release = self.worker()
        self.assertTrue(acquired.wait(10))
