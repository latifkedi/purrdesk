"""Job Object: daemon zorla öldürülünce alt süreçleri de ölür."""

import subprocess
import sys
import time

from conftest import DAEMON_SRC

SCRIPT = """
import subprocess, sys, time
from masa_daemon import runtime
assert runtime.attach_job_object()
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
print(child.pid, flush=True)
time.sleep(120)
"""


def _alive(pid: int) -> bool:
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
    return str(pid) in out


def test_ebeveyn_olunce_cocuk_olur():
    parent = subprocess.Popen([sys.executable, "-c", SCRIPT], cwd=DAEMON_SRC,
                              stdout=subprocess.PIPE, text=True)
    child_pid = int(parent.stdout.readline())
    assert _alive(child_pid)
    parent.kill()
    parent.wait()
    deadline = time.monotonic() + 10
    while _alive(child_pid) and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not _alive(child_pid)
