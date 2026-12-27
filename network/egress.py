"""Destination and routing policy for the per-command CONNECT proxy."""

import ipaddress
import json
import re
import select
import socket
import socketserver
import subprocess
import sys
import threading
import time
from pathlib import Path


def destination(client):
    deadline = time.monotonic() + 8
    data = bytearray()
    while b"\r\n\r\n" not in data:
        client.settimeout(deadline - time.monotonic())
        chunk = client.recv(8192 - len(data))
        if not chunk:
            raise ValueError("incomplete CONNECT")
        data.extend(chunk)
    # Only the CONNECT authority determines the destination. Discard all
    # headers, and require the client to wait for 200 before sending data.
    block, _, extra = data.partition(b"\r\n\r\n")
    if extra:
        raise ValueError("unexpected data before CONNECT response")
    match = re.fullmatch(
        rb"CONNECT ([a-zA-Z0-9.-]{1,253}):443 HTTP/1\.[01]", block.split(b"\r\n", 1)[0]
    )
    if not match:
        raise ValueError("expected CONNECT to port 443")
    host = match[1].decode("ascii").lower().removesuffix(".")
    if (
        "." not in host
        or host.endswith((".localhost", ".local", ".internal", ".lan", ".home", ".arpa", ".ts.net"))
        or any(
            not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", s) for s in host.split(".")
        )
    ):
        raise ValueError("invalid or local name")
    return host


def resolve(host):
    # Absolute names avoid search domains. Never pass the name to connect().
    if re.fullmatch(r"[0-9.]+", host):
        addresses = [ipaddress.IPv4Address(host)]
    else:
        answers = socket.getaddrinfo(host + ".", 443, socket.AF_INET, socket.SOCK_STREAM)
        addresses = [ipaddress.IPv4Address(item[4][0]) for item in answers]
    if not addresses or any(not ip.is_global or ip.is_multicast for ip in addresses):
        raise ValueError("non-public address")
    return str(addresses[0])


def route(*args):
    data = subprocess.check_output(
        [sys.argv[1], "-j", "-4", "route", *args], timeout=3, stderr=subprocess.DEVNULL
    )
    (result,) = json.loads(data)
    return result


def uplink(address):
    # Reject local, on-link, container and VPN routes, even for public addresses.
    default = route("show", "default")
    dev = default["dev"]
    if (
        not dev.startswith("en")
        or not Path("/sys/class/net", dev, "device").exists()
        or not default.get("gateway")
    ):
        raise ValueError("expected a physical Ethernet default route")
    # Policy routing can change when a socket is bound to an interface.
    for constraint in ((), ("oif", dev)):
        target = route("get", address, "ipproto", "tcp", "dport", "443", *constraint)
        if (
            target.get("dev") != dev
            or target.get("gateway") != default["gateway"]
            or target.get("type", "unicast") != "unicast"
        ):
            raise ValueError("destination does not use the default gateway")
    return dev


def tunnel(client, upstream):
    client.settimeout(30)
    upstream.settimeout(30)
    client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
    while ready := select.select([client, upstream], [], [], 90)[0]:
        for source in ready:
            data = source.recv(65536)
            if not data:
                return
            (upstream if source is client else client).sendall(data)


class Connect(socketserver.BaseRequestHandler):
    def handle(self):
        client = self.request
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as upstream:
            try:
                address = resolve(destination(client))
                dev = uplink(address)
                upstream.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, dev.encode() + b"\0")
                upstream.settimeout(10)
                upstream.connect((address, 443))
            except (ValueError, KeyError, OSError, subprocess.SubprocessError):
                client.sendall(b"HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n")
                return
            tunnel(client, upstream)


class Proxy(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    slots = threading.BoundedSemaphore(32)

    def verify_request(self, request, client_address):
        return self.slots.acquire(blocking=False)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # Disconnects are routine. Never log guest-supplied headers or names.
        if not isinstance(sys.exception(), OSError):
            super().handle_error(request, client_address)
