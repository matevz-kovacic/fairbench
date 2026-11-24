"""Opt-in Docker lifecycle test using disposable, uniquely named volumes only."""

import json
import os
import subprocess
import time
import unittest
from uuid import uuid4


WORKER = '''import json, os, sqlite3, subprocess, time
from pathlib import Path
assert os.getuid() == 1000
assert os.access('/app/data/exomiser', os.W_OK)
try:
    Path('/app/data/patients/forbidden').write_text('bad')
except OSError:
    pass
else:
    raise AssertionError('Shared patients must be read-only')
root = Path('/app/results/exomiser/test')
root.mkdir(parents=True, exist_ok=True)
with sqlite3.connect(root / 'results.sqlite') as connection:
    connection.execute('CREATE TABLE IF NOT EXISTS results (patient TEXT PRIMARY KEY, rank INT)')
    connection.execute("INSERT OR IGNORE INTO results VALUES ('patient', 3)")
filesystem = subprocess.check_output(['stat', '-f', '-c', '%T', str(root)], text=True).strip()
assert filesystem != 'v9fs'
(root / 'records.csv').write_text('patient,rank\\npatient,3\\n')
(root / 'check.json').write_text(json.dumps({'uid': os.getuid(), 'filesystem': filesystem}))
if os.environ.get('SMOKE_WAIT') == '1':
    Path('/tmp/committed').touch()
    time.sleep(300)
'''


@unittest.skipUnless(os.environ.get("FAIRBENCH_DOCKER_TESTS") == "1", "Opt-in isolated Docker test")
class DockerTests(unittest.TestCase):
    def command(self, *arguments):
        result = subprocess.run(["docker", *arguments], capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

        return result.stdout.strip()

    def setUp(self):
        self.prefix = "fairbench-storage-test-" + uuid4().hex[:12]
        self.volumes = {name: self.prefix + "-" + name for name in ("control", "patients", "data", "results", "exports", "legacy", "project")}
        self.container = self.prefix + "-worker"
        self.addCleanup(self.cleanup)
        self.arguments = ["run", "--rm", "--entrypoint", "python3"]
        mounts = {"control": "/storage", "patients": "/app/data/patients", "data": "/app/data/exomiser",
                  "results": "/app/results/exomiser", "exports": "/host/results", "legacy": "/host/data", "project": "/host/project"}

        for name, path in mounts.items():
            self.arguments += ["-v", self.volumes[name] + ":" + path]

        setup = '''from pathlib import Path
from container_storage.coordinator import manage
for name in ('patients', 'exomiser'):
    path = Path('/host/data') / name
    path.mkdir(parents=True)
    (path / 'input.txt').write_text('retained input')
manage('migrate', 'patients')
manage('migrate', 'exomiser')
'''
        self.command(*self.arguments, "fairbench-common:local", "-B", "-c", setup)
        self.arguments = [value + ":ro" if value.endswith(":/app/data/patients") else value for value in self.arguments]

    def cleanup(self):
        subprocess.run(["docker", "rm", "-f", self.container], capture_output=True, timeout=30)

        for volume in self.volumes.values():
            subprocess.run(["docker", "volume", "rm", volume], capture_output=True, timeout=30)

    def runner(self):
        return ("from pathlib import Path\n"
                "from container_storage.coordinator import run\n"
                "Path('/app/run_exomiser.py').write_text(" + repr(WORKER) + ")\n"
                "raise SystemExit(run('exomiser', []))\n")

    def test_killed_worker_resumes_committed_cells_and_exports_then_resets_cleanly(self):
        self.command(*self.arguments, "-d", "--name", self.container, "-e", "SMOKE_WAIT=1",
                     "fairbench-common:local", "-B", "-c", self.runner())
        ready = False

        for attempt in range(40):
            probe = subprocess.run(["docker", "exec", self.container, "test", "-f", "/tmp/committed"], capture_output=True)

            if probe.returncode == 0:
                ready = True
                break

            time.sleep(.25)

        self.assertTrue(ready, "Synthetic worker did not commit before kill")
        self.command("kill", "--signal", "KILL", self.container)

        for attempt in range(40):
            probe = subprocess.run(["docker", "inspect", self.container], capture_output=True)

            if probe.returncode:
                break

            time.sleep(.25)

        self.command(*self.arguments, "fairbench-common:local", "-B", "-c", self.runner())
        check = '''import json, sqlite3
from pathlib import Path
from container_storage.coordinator import manage
with sqlite3.connect('/host/results/exomiser/test/results.sqlite') as connection:
    assert connection.execute('SELECT count(*) FROM results').fetchone()[0] == 1
record = json.loads(Path('/host/results/exomiser/test/check.json').read_text())
manage('reset', 'exomiser')
manage('migrate', 'exomiser')
assert not list(Path('/app/data/exomiser').iterdir())
assert not list(Path('/app/results/exomiser').iterdir())
assert not list(Path('/host/results/exomiser').iterdir())
assert Path('/app/data/patients/input.txt').read_text() == 'retained input'
print(json.dumps(record))
'''
        output = self.command(*self.arguments, "fairbench-common:local", "-B", "-c", check)
        record = json.loads(output.splitlines()[-1])
        self.assertEqual(record["uid"], 1000)
        self.assertNotEqual(record["filesystem"], "v9fs")


if __name__ == "__main__":
    unittest.main()
