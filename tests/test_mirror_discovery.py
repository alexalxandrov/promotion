"""Unit tests for mirror discovery and its local registry."""
from __future__ import annotations

from pathlib import Path
import logging
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from core.mirror_discovery import (
    MirrorRegistry,
    _icmp_ping,
    _resolve_public_host,
    _is_bongacams_candidate,
    _is_ukrainian_domain,
    _lookup_ip_country_code,
    MirrorDiscovery,
)


class MirrorRegistryTests(unittest.TestCase):
    def test_persists_search_provenance_and_ping_history(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "mirrors.sqlite3"
            registry = MirrorRegistry(database)

            registry.record_discovery(
                domain="bongacams4.com",
                source_type="search_engine:bing",
                source_url="https://www.bing.com/search?q=BongaCams",
                search_query='"BongaCams" mirror domain',
                official_reference=True,
            )
            registry.record_check(
                "bongacams4.com",
                {
                    "status_code": 200,
                    "latency_ms": 18.2,
                    "final_url": "https://bongacams4.com/",
                    "title": "BongaCams",
                    "error": None,
                    "icmp_ping_ms": 16.8,
                    "tcp_connect_ms": None,
                    "http_response_ms": 92.4,
                    "latency_source": "icmp_ping",
                    "ping_state": "reply",
                },
                "officially_referenced_brand_match",
            )

            summary = registry.summary()
            candidates = registry.candidate_domains()

            self.assertEqual(summary[0]["domain"], "bongacams4.com")
            self.assertAlmostEqual(summary[0]["icmp_ping_ms"], 16.8)
            self.assertEqual(summary[0]["latency_source"], "icmp_ping")
            self.assertEqual(candidates[0]["search_engine_count"], 1)


    def test_ukrainian_mirror_domains_are_excluded(self) -> None:
        for domain in (
            "bongacams.ua",
            "mirror.bongacams.xn--j1amh",
            "ua.bongacams.xxx",
            "bongacams-ua.xxx",
            "mirror.ukr.bongacams.xxx",
            "bongacams-ukraine.com",
        ):
            with self.subTest(domain=domain):
                self.assertTrue(_is_ukrainian_domain(domain))
                self.assertFalse(_is_bongacams_candidate(domain))

    def test_registry_is_capped_at_twenty_mirrors(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            registry = MirrorRegistry(Path(temporary) / "mirrors.sqlite3")
            for index in range(25):
                registry.record_discovery(
                    domain=f"bongacams{index}.com",
                    source_type="search_engine:bing",
                    source_url="https://www.bing.com/",
                )
            self.assertEqual(registry.mirror_count(), 20)
            self.assertEqual(len(registry.candidate_domains(100)), 20)

    def test_unhealthy_cleanup_stops_at_ten_mirrors(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            registry = MirrorRegistry(Path(temporary) / "mirrors.sqlite3")
            domains = [f"bongacams{index}.com" for index in range(15)]
            for domain in domains:
                registry.record_discovery(
                    domain=domain,
                    source_type="search_engine:bing",
                    source_url="https://www.bing.com/",
                )
            removed, remaining = registry.remove_unhealthy_to_floor(
                domains[:8], minimum_count=10
            )
            self.assertEqual(len(removed), 5)
            self.assertEqual(remaining, 10)
            self.assertEqual(registry.mirror_count(), 10)

    def test_primary_domain_is_not_counted_as_a_mirror(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            registry = MirrorRegistry(Path(temporary) / "mirrors.sqlite3")
            registry.record_discovery(
                "bongacams.com", "configured_primary", "https://bongacams.com/"
            )
            registry.record_discovery(
                "bongacams4.com", "search_engine:bing", "https://www.bing.com/"
            )
            self.assertEqual(registry.mirror_count(), 1)
            self.assertEqual(
                [item["domain"] for item in registry.candidate_domains(20)],
                ["bongacams4.com"],
            )


    def test_ip_country_cache_persists_country_code(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            registry = MirrorRegistry(Path(temporary) / "mirrors.sqlite3")
            registry.record_ip_country("8.8.8.8", "US")
            cached, country, error = registry.cached_ip_country("8.8.8.8")
            self.assertTrue(cached)
            self.assertEqual(country, "US")
            self.assertIsNone(error)

    def test_ukrainian_domains_are_removed_even_below_pool_floor(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            registry = MirrorRegistry(Path(temporary) / "mirrors.sqlite3")
            # Simulate records created by a pre-filter version of the application.
            with registry._connect() as connection:
                connection.execute(
                    """
                    INSERT INTO mirrors
                        (domain, first_seen, last_seen, classification)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        "bongacams-ua.com",
                        "2026-01-01T00:00:00+00:00",
                        "2026-01-01T00:00:00+00:00",
                        "discovered_unverified",
                    ),
                )
            removed = registry.remove_domains(["bongacams-ua.com"])
            self.assertEqual(removed, ["bongacams-ua.com"])
            self.assertEqual(registry.mirror_count(), 0)


class MirrorSearchScheduleTests(unittest.TestCase):
    def _discovery(self, path: Path) -> MirrorDiscovery:
        return MirrorDiscovery(
            {
                "database_path": str(path),
                "max_mirrors": 20,
                "min_mirrors": 10,
            },
            logging.getLogger("mirror-search-tests"),
        )

    def test_search_is_skipped_above_ten_saved_mirrors(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            discovery = self._discovery(Path(temporary) / "mirrors.sqlite3")
            for index in range(11):
                discovery.registry.record_discovery(
                    domain=f"bongacams{index}.com",
                    source_type="search_engine:bing",
                    source_url="https://www.bing.com/",
                )
            self.assertFalse(discovery.should_search_for_mirrors())

    def test_unknown_or_ukrainian_geography_cannot_be_selected(self) -> None:
        self.assertFalse(MirrorDiscovery.is_usable_mirror({
            "reachable": True, "brand_match": True, "directory_match": False,
            "latency_ms": 20, "country_lookup_unverified": True,
        }))
        self.assertFalse(MirrorDiscovery.is_usable_mirror({
            "reachable": True, "brand_match": True, "directory_match": False,
            "latency_ms": 20, "country_code": "UA",
        }))
        self.assertTrue(MirrorDiscovery.is_usable_mirror({
            "reachable": True, "brand_match": True, "directory_match": False,
            "latency_ms": 20, "country_codes": ["US"],
            "country_lookup_unverified": False,
        }))

    def test_yandex_search_provider_is_disabled(self) -> None:
        self.assertIsNone(MirrorDiscovery._search_url("yandex", "BongaCams"))
        self.assertIsNotNone(MirrorDiscovery._search_url("duckduckgo", "BongaCams"))
        self.assertIsNotNone(MirrorDiscovery._search_url("bing", "BongaCams"))

    def test_configured_yandex_is_filtered_out(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            discovery = MirrorDiscovery(
                {
                    "database_path": str(Path(temporary) / "mirrors.sqlite3"),
                    "search_engines": ["yandex", "bing", "duckduckgo"],
                },
                logging.getLogger("mirror-search-tests"),
            )
            configured = discovery.settings.get("search_engines", [])
            allowed = [
                str(engine).strip().lower()
                for engine in configured
                if str(engine).strip().lower() in {"duckduckgo", "bing"}
            ]
            self.assertEqual(allowed, ["bing", "duckduckgo"])

    def test_search_starts_at_ten_saved_mirrors(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            discovery = self._discovery(Path(temporary) / "mirrors.sqlite3")
            for index in range(10):
                discovery.registry.record_discovery(
                    domain=f"bongacams{index}.com",
                    source_type="search_engine:bing",
                    source_url="https://www.bing.com/",
                )
            self.assertTrue(discovery.should_search_for_mirrors())

    def test_ip_lookup_rejects_a_ukrainian_host(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            discovery = self._discovery(Path(temporary) / "mirrors.sqlite3")
            with patch(
                "core.mirror_discovery._resolve_public_host",
                return_value=(["203.0.113.10"], None),
            ), patch.object(
                discovery, "_country_code_for_ip", return_value=("UA", None)
            ):
                info, classification = discovery._probe("bongacams-example.com")
            self.assertEqual(classification, "ukrainian_hosting_excluded")
            self.assertEqual(info["country_code"], "UA")


class GeoIpClientTests(unittest.TestCase):
    def test_parses_country_code_from_geoip_response(self) -> None:
        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, traceback):
                return False

            def read(self, size):
                return b'{"success":true,"country_code":"UA"}'

        class FakeOpener:
            def open(self, request, timeout):
                self.request = request
                self.timeout = timeout
                return FakeResponse()

        fake_opener = FakeOpener()
        with patch("core.mirror_discovery.build_opener", return_value=fake_opener):
            country, error = _lookup_ip_country_code("203.0.113.10")
        self.assertEqual(country, "UA")
        self.assertIsNone(error)


class PublicDnsGuardTests(unittest.TestCase):
    def test_rejects_private_addresses(self) -> None:
        records = [
            (None, None, None, None, ("10.0.0.12", 0)),
        ]
        with patch("core.mirror_discovery.socket.getaddrinfo", return_value=records):
            addresses, error = _resolve_public_host("example.com")

        self.assertEqual(addresses, [])
        self.assertIn("non-public", error)

    def test_accepts_public_addresses(self) -> None:
        records = [
            (None, None, None, None, ("8.8.8.8", 0)),
        ]
        with patch("core.mirror_discovery.socket.getaddrinfo", return_value=records):
            addresses, error = _resolve_public_host("example.com")

        self.assertEqual(addresses, ["8.8.8.8"])
        self.assertIsNone(error)


class IcmpPingTests(unittest.TestCase):
    def test_parses_linux_ping_reply(self) -> None:
        completed = subprocess.CompletedProcess(
            args=["ping"],
            returncode=0,
            stdout="64 bytes from 192.0.2.1: icmp_seq=1 ttl=55 time=23.4 ms",
            stderr="",
        )
        with (
            patch("core.mirror_discovery.shutil.which", return_value="/usr/bin/ping"),
            patch("core.mirror_discovery.subprocess.run", return_value=completed),
        ):
            result = _icmp_ping("example.com", 1.5)

        self.assertEqual(result["state"], "reply")
        self.assertAlmostEqual(result["latency_ms"], 23.4)

    def test_reports_missing_ping_binary(self) -> None:
        with patch("core.mirror_discovery.shutil.which", return_value=None):
            result = _icmp_ping("example.com", 1.5)

        self.assertEqual(result["state"], "ping_binary_missing")
        self.assertIsNone(result["latency_ms"])


if __name__ == "__main__":
    unittest.main()
