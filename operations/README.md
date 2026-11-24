# How the main experiment was launched

These three files started and ran the main experiment of the paper on one
machine. `REPRODUCE.md`, section 2, shows how to use them.

| File | SHA-256 | Role |
| --- | --- | --- |
| `bootstrap-run.sh` | `4b27e42040848e7d27a544de988903c2c0472cf44e876f1c4bfc1365819da72c` | prepares one run directory from a source archive and starts the scheduler |
| `run_queue_v3.py` | `3a1269d1651b53961ed960469e7716d6b2dfbfea1fc7b26a61f10a3eb341b6b9` | the scheduler |
| `plan-as-launched.json` | `410d7cd7d666774f6af52055c0af7f8e8a440b1035110c94ec1869f24d83de96` | the 24 jobs, their order, their resources and the download-retry policy |

They are byte for byte the files of the reported run. The scheduler does no
scientific computation: each job is one command of `study/`, started once as
its own systemd unit, with its output in a log and its exit code in a
receipt. A failed job stays failed and blocks the jobs that depend on it;
the scheduler never restarts one.

The plan contains one piece of logic of its own. Three jobs fetch from the
mirror that serves the Exomiser data releases. The plan runs each of them
through a small wrapper, written into the plan itself, that repeats the
unchanged job if, and only if, the job's own status record shows a failed
transfer: at most eight times, after waits of 1, 2, 5, 15, 30, 60, 60 and 60
minutes, each attempt recorded. A checksum mismatch is not a failed
transfer and is never retried. In the reported run every job ended on its
first start.

The bootstrap script takes its paths from the environment, so the same file
served a bounded pilot and the reported run.
