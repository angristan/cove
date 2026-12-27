"""Serve CONNECT requests until the launcher closes its pipe."""

import runpy
import select
import signal
import sys
import tempfile
from pathlib import Path

# The parent owns the sole writer. Let EOF clean up even on group cancellation.
signal.signal(signal.SIGTERM, signal.SIG_IGN)
signal.signal(signal.SIGINT, signal.SIG_IGN)
policy = runpy.run_path(sys.argv.pop(1))  # leave ip as argv[1] for route checks
with tempfile.TemporaryDirectory(dir=".", prefix="proxy-") as directory:
    # Bind relative to the private state directory even when its absolute
    # path exceeds the Unix socket pathname limit.
    path = Path(directory).name + "/connect"
    with policy["Proxy"](path, policy["Connect"]) as server:
        print(path, flush=True)
        while sys.stdin not in select.select([sys.stdin, server], [], [])[0]:
            server.handle_request()
