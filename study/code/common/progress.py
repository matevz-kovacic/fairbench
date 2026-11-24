"""One live terminal line with best-effort atomic status persistence."""

from datetime import datetime, timezone
import os
from pathlib import Path
from time import monotonic

from rich.console import Console
from rich.constrain import Constrain
from rich.progress import Progress, SpinnerColumn, TextColumn, TimeElapsedColumn
from rich.table import Column

from . import files, http


STATUS_RETRY_SECONDS = 5


class _ProgressLine:
    def __init__(self, table):
        self.table = table

    def __rich_console__(self, console, options):
        # Leave the terminal's right edge unused. Docker's Windows terminal
        # bridge can otherwise wrap a full-width row before Rich clears it.
        width = max(1, options.max_width - 2)

        yield Constrain(self.table, width=width)


class _SingleLineProgress(Progress):
    def get_renderables(self):
        yield _ProgressLine(self.make_tasks_table(self.tasks))


class Reporter:
    def __init__(self, directory, *, console=None):
        self.path = Path(directory) / "status.json"
        self.state = {"phase": "starting", "status": "running"}
        self.status_error = None
        self.retry_after = 0
        self.display = _SingleLineProgress(
            SpinnerColumn(),
            TextColumn("{task.description}", markup=False,
                       table_column=Column(no_wrap=True, overflow="ellipsis", ratio=1)),
            TimeElapsedColumn(table_column=Column(no_wrap=True)), console=console or Console(), expand=True,
            refresh_per_second=4, redirect_stdout=False, redirect_stderr=False,
        )
        self.task = self.display.add_task("Starting", total=None)

    def __enter__(self):
        self.display.start()
        self.transfers = http.observe_transfers(self.transfer)
        self.transfers.__enter__()

        return self

    def __exit__(self, kind, error, traceback):
        try:
            if error is not None:
                self.failed(error)

            elif self.status_error is not None:
                self._publish(force=True)

        finally:
            self.transfers.__exit__(kind, error, traceback)
            self.display.stop()

    def update(self, phase, *, stage="", snapshot=None, patient=None, completed=None, total=None):
        self.state = {"status": "complete" if phase == "complete" else "running", "phase": phase,
                      "stage": stage, "snapshot": snapshot, "patient": patient,
                      "completed": completed, "total": total}
        self._publish(force=phase == "complete")

    def failed(self, error):
        self.state.update(status="interrupted" if isinstance(error, KeyboardInterrupt) else "failed",
                          error_type=type(error).__name__, error=str(error))

        try:
            self._publish(force=True)

            if self.status_error is not None:
                error.add_note("Could not record progress failure: " + str(self.status_error))

        except Exception as diagnostic_error:
            error.add_note("Could not record progress failure: " + str(diagnostic_error))

    def transfer(self, event):
        if event["status"] == "complete":
            self.state.pop("transfer", None)

        else:
            self.state["transfer"] = event

        self._publish()

    def _publish(self, *, force=False):
        self.state["process_id"] = os.getpid()
        self.state["updated_utc"] = datetime.now(timezone.utc).isoformat()
        self._save_status(force=force)
        self._render()

    def _save_status(self, *, force):
        # Status is diagnostic; a locked status file must not abort measurements.
        if not force and monotonic() < self.retry_after:
            return

        try:
            files.write_json(self.path, self.state)

        except OSError as error:
            self.status_error = error
            self.retry_after = monotonic() + STATUS_RETRY_SECONDS

        else:
            self.status_error = None
            self.retry_after = 0

    def _render(self):
        parts = [self.state["phase"].replace("_", " ").capitalize()]

        if self.status_error is not None:
            parts.append("STATUS FILE UNAVAILABLE")

        for key in ("stage", "snapshot", "patient"):
            if self.state.get(key):
                parts.append(self.state[key].replace("_", " ") if key == "stage" else self.state[key])

        if self.state.get("total") is not None:
            parts.append(f'{self.state["completed"]}/{self.state["total"]}')

        transfer = self.state.get("transfer")

        if transfer:
            received = transfer["received_bytes"] / 2**30
            amount = f"{received:.2f} GiB"

            if transfer["total_bytes"] is not None:
                amount = f'{received:.2f}/{transfer["total_bytes"] / 2**30:.2f} GiB'

            speed = transfer["bytes_per_second"] / 2**20
            parts.append(f'{transfer["file"]} {amount} {speed:.1f} MiB/s '
                         f'{transfer["status"]} (attempt {transfer["attempt"]})')

        if self.state["status"] in ("failed", "interrupted"):
            parts.append(self.state["status"].upper())

        description = " ".join(" | ".join(parts).split())
        self.display.update(self.task, description=description,
                            total=1 if self.state["status"] == "complete" else None,
                            completed=1 if self.state["status"] == "complete" else 0,
                            refresh=self.state["status"] != "running")


def update(reporter, phase, **details):
    if reporter is not None:
        reporter.update(phase, **details)
