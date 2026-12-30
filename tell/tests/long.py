"""Runs the pi extension's test (test_inbox.mjs) with node, which a machine that only installs the kit may lack: so in `make test`
alone, not in the self-test. Without a node that can run it, it says that it did not run."""
from pathlib import Path
import shutil
import subprocess
import sys

node = shutil.which('node')
# the extension is TypeScript, which node reads as it is from 22.19 (pi's own minimum) on; Debian 13's node 20 can't
if not node or not subprocess.run([node, '-p', "process.features.typescript || ''"], capture_output=True, text=True, timeout=120).stdout.strip():
    print('NOT CHECKED: no node on PATH that reads TypeScript (22.19 or newer), so the pi extension was not tested')
    sys.exit()
# 120 s only against a hang: the test takes under a second.
sys.exit(subprocess.run([node, str(Path(__file__).with_name('test_inbox.mjs'))], timeout=120).returncode)
