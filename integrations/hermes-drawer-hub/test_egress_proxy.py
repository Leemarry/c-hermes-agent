"""Unit tests for PublicEgressProxyServer (public-internet-only, strict anti-SSRF/anti-LAN)."""
import http.client
import socket
import sys
import unittest
from pathlib import Path

HUB_DIR = Path(__file__).resolve().parent
if str(HUB_DIR) not in sys.path:
    sys.path.insert(0, str(HUB_DIR))

from egress_proxy import EgressBlockedError, PublicEgressProxyServer, is_public_ip, resolve_public_target


class EgressPolicyTests(unittest.TestCase):
    def test_is_public_ip_rejects_all_private_and_special_ranges(self):
        blocked = [
            "127.0.0.1", "127.0.1.1", "0.0.0.0",
            "10.0.0.1", "10.255.255.254",
            "172.16.0.1", "172.18.0.2", "172.31.255.254",
            "192.168.0.1", "192.168.1.100",
            "169.254.169.254", "100.64.0.1", "100.127.255.254",
            "::1", "fc00::1", "fd12:3456::1", "fe80::1",
            "::ffff:127.0.0.1", "::ffff:10.0.0.5", "::ffff:169.254.169.254",
            "not-an-ip", "",
        ]
        for addr in blocked:
            with self.subTest(addr=addr):
                self.assertFalse(is_public_ip(addr))
        for pub in ("1.1.1.1", "8.8.8.8", "93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946"):
            with self.subTest(pub=pub):
                self.assertTrue(is_public_ip(pub))

    def test_resolve_public_target_blocks_internal_hosts_ports_and_split_dns(self):
        def fake_public_resolver(host, port, type=0):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

        def fake_mixed_resolver(host, port, type=0):
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.9", port)),
            ]

        for bad_host, bad_port in [
            ("127.0.0.1", 80),
            ("127.0.0.1", 443),
            ("localhost", 80),
            ("redis", 80),
            ("db", 443),
            ("api", 80),
            ("minio", 80),
            ("local-inference", 80),
            ("redis.local", 80),
            ("metadata.google.internal", 80),
            ("169.254.169.254", 80),
            ("172.18.0.2", 80),
            ("10.0.0.1", 443),
            ("192.168.1.1", 443),
            ("100.64.0.10", 443),
            ("93.184.216.34", 6379),
            ("93.184.216.34", 5432),
            ("93.184.216.34", 8000),
            ("93.184.216.34", 22),
            ("example.com", 8080),
        ]:
            with self.subTest(host=bad_host, port=bad_port):
                with self.assertRaises(EgressBlockedError):
                    resolve_public_target(bad_host, bad_port, resolver=fake_public_resolver)

        # Dual-homed DNS returning even one private IP must be rejected
        with self.assertRaises(EgressBlockedError):
            resolve_public_target("dual.example.com", 443, resolver=fake_mixed_resolver)

        # Public domain resolving solely to public IP on port 443 succeeds
        ip, port, family = resolve_public_target("example.com", 443, resolver=fake_public_resolver)
        self.assertEqual((ip, port, family), ("93.184.216.34", 443, socket.AF_INET))


class LiveEgressProxyServerTests(unittest.TestCase):
    def setUp(self):
        def fake_resolver(host, port, type=0):
            if host == "rebind.example.com":
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.8", port))]
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

        self.proxy = PublicEgressProxyServer(tcp_address=("127.0.0.1", 0), resolver=fake_resolver).start()
        self.host, self.port = self.proxy.server_address

    def tearDown(self):
        self.proxy.close()

    def _raw_request(self, raw: bytes) -> bytes:
        with socket.create_connection((self.host, self.port), timeout=5) as sock:
            sock.sendall(raw)
            sock.shutdown(socket.SHUT_WR)
            chunks = []
            while True:
                data = sock.recv(4096)
                if not data:
                    break
                chunks.append(data)
            return b"".join(chunks)

    def test_connect_blocks_redis_postgres_loopback_metadata_and_private_dns(self):
        for target in (
            "127.0.0.1:6379",
            "127.0.0.1:8000",
            "redis:6379",
            "db:5432",
            "169.254.169.254:80",
            "172.18.0.2:80",
            "rebind.example.com:443",
        ):
            with self.subTest(target=target):
                resp = self._raw_request(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode())
                self.assertTrue(resp.startswith(b"HTTP/1.1 403"), resp[:120])

    def test_http_get_blocks_internal_urls(self):
        for url in (
            "http://127.0.0.1:8000/healthz",
            "http://localhost/api/v1/system/capabilities",
            "http://169.254.169.254/latest/meta-data/",
            "http://172.18.0.2/",
            "http://redis:6379/",
            "http://rebind.example.com/",
        ):
            with self.subTest(url=url):
                conn = http.client.HTTPConnection(self.host, self.port, timeout=5)
                try:
                    conn.request("GET", url)
                    resp = conn.getresponse()
                    self.assertEqual(resp.status, 403)
                finally:
                    conn.close()


if __name__ == "__main__":
    unittest.main()
