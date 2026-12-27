"""Offline proxy policy checks: no DNS or external connections."""

import socket
import subprocess
import unittest
from unittest.mock import patch

import egress


class Policy(unittest.TestCase):
    def test_mixed_answers(self):
        answers = [(0, 0, 0, "", (ip, 443)) for ip in ("1.1.1.1", "10.1.2.3")]
        with patch.object(socket, "getaddrinfo", return_value=answers) as lookup:
            with self.assertRaises(ValueError):
                egress.resolve("example.org")
            lookup.assert_called_once_with("example.org.", 443, socket.AF_INET, socket.SOCK_STREAM)

    @patch.object(egress.Path, "exists", return_value=True)
    def test_both_routes_must_use_uplink(self, _exists):
        default = {"dev": "en0", "gateway": "192.168.1.1"}
        for bad in (
            {"dev": "tailscale0"},
            {"dev": "lo", "type": "local"},
            {"dev": "en0"},
            {"dev": "en0", "gateway": "192.168.1.2"},
        ):
            for routes in ([default, bad], [default, default, bad]):
                with (
                    self.subTest(routes=routes),
                    patch.object(egress, "route", side_effect=routes),
                    self.assertRaises(ValueError),
                ):
                    egress.uplink("1.1.1.1")

    def test_no_fallback_on_route_or_bind_failure(self):
        for failure in ("route", "bind"):
            client, server = socket.socketpair()
            with (
                self.subTest(failure=failure),
                client,
                server,
                patch.object(egress, "uplink", return_value="en0") as uplink,
                patch.object(socket, "socket") as create,
            ):
                upstream = create.return_value.__enter__.return_value
                if failure == "route":
                    uplink.side_effect = subprocess.TimeoutExpired("ip", 3)
                else:
                    upstream.setsockopt.side_effect = PermissionError()
                client.sendall(b"CONNECT 1.1.1.1:443 HTTP/1.1\r\n\r\n")
                egress.Connect(server, None, None)
                client.settimeout(1)
                self.assertIn(b"403", client.recv(256))
                upstream.connect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
