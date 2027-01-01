"""Opt-in driver check for a single NVIDIA GPU with --no-loopback."""

import ctypes
import errno
import socket
from pathlib import Path


def check(status: int) -> None:
    if status:
        raise SystemExit(f"CUDA driver error: {status}")


with socket.socket() as sock:
    if sock.connect_ex(("127.0.0.1", 3128)) != errno.EACCES:
        raise SystemExit("expected --no-loopback to deny TCP connect")

for path in ["/dev/nvidia1", "/dev/nvidia-modeset", "/dev/nvidia-uvm-tools"]:
    if Path(path).exists():
        raise SystemExit(f"unexpected device: {path}")

cuda = ctypes.CDLL("libcuda.so.1")
check(cuda.cuInit(0))
count = ctypes.c_int()
check(cuda.cuDeviceGetCount(ctypes.byref(count)))
if count.value != 1:
    raise SystemExit(f"expected one CUDA device, got {count.value}")
print("ok: one CUDA device, loopback blocked")
