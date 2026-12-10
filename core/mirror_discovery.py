"""Discover current BongaCams mirror candidates, measure HTTPS latency, and persist history.

Search-engine results are actively probed. Automatic selection requires an HTTPS
response, BongaCams branding, no mirror-directory markers, and acceptable latency.
Branding is only a heuristic and does not prove domain ownership.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
import ipaddress
import json
import math
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from urllib.request import (
    HTTPRedirectHandler,
    ProxyHandler,
    Request,
    build_opener,
)

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DATABASE = ROOT_DIR / "data" / "mirrors.sqlite3"
DEFAULT_OFFICIAL_SOURCES = [
    "https://bongacash.com/news",
    "https://bongacash.com/news?page=3",
]
DEFAULT_SEARCH_QUERIES = [
    '"BongaCams" mirror domain',
    '"BongaCams" зеркало сайт',
    '"BongaCams" new domain Russia',
    '"BongaCams4.com" OR "BongaCams" mirror',
    'site:bongacash.com "BongaCams" domain',
]
DOMAIN_RE = re.compile(
    r"(?<![A-Za-z0-9.-])"
    r"((?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+"
    r"[A-Za-z]{2,63})"
    r"(?![A-Za-z0-9-])",
    re.IGNORECASE,
)
DIRECTORY_MARKERS = (
    "зеркал", "mirror list", "mirror directory", "available mirrors",
    "каталог зеркал", "список зеркал",
)
UKRAINIAN_TLDS = (".ua", ".xn--j1amh")  # .ua and .укр


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _normalize_domain(value: str) -> str | None:
    value = (value or "").strip().lower().rstrip(".")
    if value.startswith("www."):
        value = value[4:]
    if not value or len(value) > 253 or "/" in value or ":" in value:
        return None
    try:
        value = value.encode("idna").decode("ascii")
    except UnicodeError:
        return None
    if not DOMAIN_RE.fullmatch(value):
        return None
    return value


def _is_ukrainian_domain(domain: str) -> bool:
    """Reject Ukrainian TLDs and explicit UA/UKR country labels anywhere in a host."""
    normalized = (domain or "").strip().lower().rstrip(".")
    if any(normalized.endswith(suffix) for suffix in UKRAINIAN_TLDS):
        return True
    # Treat country/region labels as Ukrainian indicators too:
    # ua.bongacams.example, bongacams-ua.example, mirror.ukr.example.
    labels = re.split(r"[.-]", normalized)
    return any(label in {"ua", "ukr", "ukraine", "ukrainian"} for label in labels)


def _is_bongacams_candidate(domain: str) -> bool:
    domain = domain.lower()
    if _is_ukrainian_domain(domain):
        return False
    if domain == "bongacams.com" or domain.endswith(".bongacams.com"):
        return False
    if domain == "bongacash.com" or domain.endswith(".bongacash.com"):
        return False
    return "bonga" in domain and "cam" in domain


def _host_allowed(host: str, allowed_hosts: set[str]) -> bool:
    host = (host or "").lower().rstrip(".")
    return any(host == allowed or host.endswith("." + allowed) for allowed in allowed_hosts)


class _AnchorParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag.lower() == "a":
            self._href = dict(attrs).get("href")
            self._parts = []

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._href is not None:
            self.links.append((self._href, " ".join(self._parts).strip()))
            self._href = None
            self._parts = []


class _PageTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.text_parts: list[str] = []
        self._in_title = False

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag.lower() == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        normalized = " ".join(data.split())
        if normalized:
            self.text_parts.append(normalized)
            if self._in_title:
                self.title_parts.append(normalized)


class _RedirectGuard(HTTPRedirectHandler):
    def __init__(self, allowed_hosts: set[str]) -> None:
        super().__init__()
        self.allowed_hosts = allowed_hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(urljoin(req.full_url, newurl))
        if target.scheme.lower() != "https" or not _host_allowed(
            target.hostname or "", self.allowed_hosts
        ):
            raise HTTPError(
                req.full_url, code, "Redirect outside the allowed HTTPS hosts blocked",
                headers, fp,
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch_html(
    url: str,
    timeout: float,
    allowed_redirect_hosts: set[str] | None = None,
    max_bytes: int = 1_500_000,
) -> dict[str, Any]:
    """Fetch a small HTML response directly, ignoring configured HTTP proxies."""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
        "Accept-Language": "en-US,en;q=0.8,ru;q=0.6",
    }
    opener_parts = [ProxyHandler({})]
    if allowed_redirect_hosts is not None:
        opener_parts.append(_RedirectGuard(allowed_redirect_hosts))
    opener = build_opener(*opener_parts)
    request = Request(url, headers=headers, method="GET")
    started = time.perf_counter()
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(max(16_384, int(max_bytes)))
            elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
            charset = response.headers.get_content_charset() or "utf-8"
            return {
                "status_code": int(response.status),
                "elapsed_ms": elapsed_ms,
                "final_url": response.geturl(),
                "body": raw.decode(charset, errors="replace"),
                "error": None,
            }
    except HTTPError as exc:
        try:
            raw = exc.read(500_000)
        except Exception:
            raw = b""
        charset = exc.headers.get_content_charset() if exc.headers else None
        return {
            "status_code": int(exc.code),
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
            "final_url": exc.geturl(),
            "body": raw.decode(charset or "utf-8", errors="replace"),
            "error": str(exc.reason or exc),
        }
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        return {
            "status_code": None,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
            "final_url": None,
            "body": "",
            "error": f"{type(exc).__name__}: {exc}",
        }


def _resolve_public_host(host: str) -> tuple[list[str], str | None]:
    """Reject unresolved or private/internal destinations before network probes."""
    try:
        records = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError as exc:
        return [], f"{type(exc).__name__}: {exc}"

    addresses = sorted({record[4][0].split("%", 1)[0] for record in records})
    if not addresses:
        return [], "DNS returned no addresses"

    for address in addresses:
        try:
            if not ipaddress.ip_address(address).is_global:
                return [], f"DNS returned a non-public address for {host}"
        except ValueError:
            return [], f"DNS returned an invalid address for {host}"
    return addresses, None


def _icmp_ping(host: str, timeout_seconds: float) -> dict[str, Any]:
    """Measure ICMP echo latency where the local OS permits it."""
    ping_binary = shutil.which("ping")
    if not ping_binary:
        return {
            "latency_ms": None,
            "state": "ping_binary_missing",
            "error": "ping executable is not installed",
        }

    timeout_seconds = max(0.5, float(timeout_seconds))
    if sys.platform.startswith("win"):
        command = [ping_binary, "-n", "1", "-w", str(int(timeout_seconds * 1000)), host]
    elif sys.platform == "darwin":
        command = [ping_binary, "-n", "-c", "1", "-W", str(int(timeout_seconds * 1000)), host]
    else:
        command = [
            ping_binary, "-n", "-c", "1", "-W",
            str(max(1, int(math.ceil(timeout_seconds)))), host,
        ]

    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout_seconds + 1.5,
            check=False,
        )
        output = (completed.stdout or "") + "\n" + (completed.stderr or "")
    except subprocess.TimeoutExpired:
        return {
            "latency_ms": None,
            "state": "timeout",
            "error": f"ICMP ping exceeded {timeout_seconds:.1f}s",
        }
    except OSError as exc:
        return {
            "latency_ms": None,
            "state": "error",
            "error": f"{type(exc).__name__}: {exc}",
        }

    match = re.search(r"time[=<]\s*([\d]+(?:[.,][\d]+)?)\s*ms", output, re.IGNORECASE)
    if match:
        return {
            "latency_ms": float(match.group(1).replace(",", ".")),
            "state": "reply",
            "error": None,
        }

    summary = re.search(
        r"=\s*[\d.]+/([\d.]+)/[\d.]+(?:/[\d.]+)?\s*ms",
        output,
        re.IGNORECASE,
    )
    if completed.returncode == 0 and summary:
        return {
            "latency_ms": float(summary.group(1)),
            "state": "reply",
            "error": None,
        }

    detail = " ".join(output.split())[:240]
    return {
        "latency_ms": None,
        "state": "no_reply" if completed.returncode else "unparsed_reply",
        "error": detail or f"ping exit code {completed.returncode}",
    }


def _lookup_ip_country_code(
    ip: str, timeout_seconds: float = 4.0
) -> tuple[str | None, str | None]:
    """Resolve an IP's ISO country code using the HTTPS ipwho.is endpoint."""
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return None, "invalid IP address"
    request = Request(
        f"https://ipwho.is/{address.compressed}",
        headers={
            "User-Agent": "promotion-mirror-check/1.0",
            "Accept": "application/json",
        },
        method="GET",
    )
    opener = build_opener(ProxyHandler({}))
    try:
        with opener.open(request, timeout=max(1.0, float(timeout_seconds))) as response:
            payload = json.loads(response.read(128_000).decode("utf-8", errors="replace"))
        if not payload.get("success"):
            return None, str(payload.get("message") or "GeoIP lookup was unsuccessful")
        country_code = str(payload.get("country_code") or "").strip().upper()
        if not re.fullmatch(r"[A-Z]{2}", country_code):
            return None, "GeoIP response did not include a valid country_code"
        return country_code, None
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"


def _tcp_connect_latency_ms(host: str, timeout_seconds: float) -> tuple[float | None, str | None]:
    """Measure TCP connect time to HTTPS when ICMP is filtered."""
    started = time.perf_counter()
    try:
        with socket.create_connection((host, 443), timeout=max(0.5, timeout_seconds)):
            return round((time.perf_counter() - started) * 1000, 1), None
    except OSError as exc:
        return None, f"{type(exc).__name__}: {exc}"


def _page_metadata(body: str) -> tuple[str, str]:
    parser = _PageTextParser()
    try:
        parser.feed(body)
    except Exception:
        pass
    title = " ".join(parser.title_parts)[:300]
    text = " ".join(parser.text_parts)[:50000]
    return title, text


def _domains_in_text(value: str) -> set[str]:
    domains: set[str] = set()
    for match in DOMAIN_RE.findall(value or ""):
        domain = _normalize_domain(match)
        if domain and _is_bongacams_candidate(domain):
            domains.add(domain)
    return domains


class MirrorRegistry:
    """SQLite-backed history of discovered domains, sources, and health checks."""

    def __init__(self, database_path: Path) -> None:
        self.database_path = database_path
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS mirrors (
                    domain TEXT PRIMARY KEY,
                    first_seen TEXT NOT NULL,
                    last_seen TEXT NOT NULL,
                    last_checked TEXT,
                    status_code INTEGER,
                    latency_ms REAL,
                    final_url TEXT,
                    page_title TEXT,
                    classification TEXT NOT NULL DEFAULT 'discovered_unverified',
                    official_reference INTEGER NOT NULL DEFAULT 0,
                    check_count INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT
                );
                CREATE TABLE IF NOT EXISTS mirror_sources (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    domain TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    search_query TEXT NOT NULL DEFAULT '',
                    first_seen TEXT NOT NULL,
                    last_seen TEXT NOT NULL,
                    UNIQUE(domain, source_type, source_url, search_query)
                );
                CREATE TABLE IF NOT EXISTS mirror_checks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    domain TEXT NOT NULL,
                    checked_at TEXT NOT NULL,
                    status_code INTEGER,
                    latency_ms REAL,
                    final_url TEXT,
                    page_title TEXT,
                    classification TEXT NOT NULL,
                    error TEXT
                );
                CREATE TABLE IF NOT EXISTS ip_country_cache (
                    ip TEXT PRIMARY KEY,
                    country_code TEXT,
                    checked_at TEXT NOT NULL,
                    error TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_mirror_sources_domain
                    ON mirror_sources(domain);
                CREATE INDEX IF NOT EXISTS idx_mirror_checks_domain
                    ON mirror_checks(domain);
                """
            )
            # Upgrade databases created by earlier versions without losing history.
            for table in ("mirrors", "mirror_checks"):
                columns = {
                    row[1] for row in connection.execute(
                        f"PRAGMA table_info({table})"
                    ).fetchall()
                }
                if "latency_ms" not in columns:
                    connection.execute(
                        f"ALTER TABLE {table} ADD COLUMN latency_ms REAL"
                    )

            extra_columns = {
                "mirrors": {
                    "icmp_ping_ms": "REAL",
                    "tcp_connect_ms": "REAL",
                    "http_response_ms": "REAL",
                    "latency_source": "TEXT",
                    "ping_state": "TEXT",
                },
                "mirror_checks": {
                    "icmp_ping_ms": "REAL",
                    "tcp_connect_ms": "REAL",
                    "http_response_ms": "REAL",
                    "latency_source": "TEXT",
                    "ping_state": "TEXT",
                },
            }
            for table, columns_to_add in extra_columns.items():
                existing_columns = {
                    row[1]
                    for row in connection.execute(
                        f"PRAGMA table_info({table})"
                    ).fetchall()
                }
                for column, definition in columns_to_add.items():
                    if column not in existing_columns:
                        connection.execute(
                            f"ALTER TABLE {table} ADD COLUMN {column} {definition}"
                        )

        self.remove_ukrainian_domains()
        self.prune_to_limit(20)

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(self.database_path, timeout=15)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def mirror_count(self) -> int:
        """Count saved mirror candidates, excluding the configured primary host."""
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT COUNT(*) FROM mirrors m
                WHERE NOT EXISTS (
                    SELECT 1 FROM mirror_sources s
                    WHERE s.domain=m.domain AND s.source_type='configured_primary'
                )
                """
            ).fetchone()
        return int(row[0])

    def _delete_domain(self, connection, domain: str) -> None:
        connection.execute("DELETE FROM mirror_checks WHERE domain=?", (domain,))
        connection.execute("DELETE FROM mirror_sources WHERE domain=?", (domain,))
        connection.execute("DELETE FROM mirrors WHERE domain=?", (domain,))

    def cached_ip_country(
        self, ip: str, max_age_days: float = 30
    ) -> tuple[bool, str | None, str | None]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT country_code, checked_at, error FROM ip_country_cache WHERE ip=?",
                (ip,),
            ).fetchone()
        if not row:
            return False, None, None
        try:
            checked_at = datetime.fromisoformat(row["checked_at"])
            age_days = (datetime.now(timezone.utc) - checked_at).total_seconds() / 86400
        except (TypeError, ValueError):
            return False, None, None
        # Failed lookups are retried after one hour; successful country results
        # are reused for the configured cache lifetime (default 30 days).
        max_cached_days = (
            min(float(max_age_days), 1.0 / 24.0)
            if row["error"]
            else max(0, float(max_age_days))
        )
        if age_days > max_cached_days:
            return False, None, None
        return True, row["country_code"], row["error"]

    def record_ip_country(
        self, ip: str, country_code: str | None, error: str | None = None
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO ip_country_cache(ip, country_code, checked_at, error)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(ip) DO UPDATE SET
                    country_code=excluded.country_code,
                    checked_at=excluded.checked_at,
                    error=excluded.error
                """,
                (ip, (country_code or "").upper() or None, utc_now(), error),
            )

    def remove_domains(self, domains: list[str]) -> list[str]:
        removed: list[str] = []
        with self._connect() as connection:
            for domain in dict.fromkeys(domains):
                exists = connection.execute(
                    "SELECT 1 FROM mirrors WHERE domain=?", (domain,)
                ).fetchone()
                if exists:
                    self._delete_domain(connection, domain)
                    removed.append(domain)
        return removed

    def remove_ukrainian_domains(self) -> list[str]:
        """Remove legacy Ukrainian mirror entries from all local registry tables."""
        with self._connect() as connection:
            rows = connection.execute("SELECT domain FROM mirrors").fetchall()
            removed = [row["domain"] for row in rows if _is_ukrainian_domain(row["domain"])]
            for domain in removed:
                self._delete_domain(connection, domain)
        return removed

    def prune_to_limit(self, limit: int = 20) -> list[str]:
        """Keep no more than the specified number of non-primary mirror entries."""
        limit = max(1, int(limit))
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT m.domain FROM mirrors m
                WHERE NOT EXISTS (
                    SELECT 1 FROM mirror_sources s
                    WHERE s.domain=m.domain AND s.source_type='configured_primary'
                )
                ORDER BY m.last_seen ASC, m.official_reference ASC, m.domain ASC
                """
            ).fetchall()
            excess = max(0, len(rows) - limit)
            removed = [row["domain"] for row in rows[:excess]]
            for domain in removed:
                self._delete_domain(connection, domain)
        return removed

    def remove_unhealthy_to_floor(
        self, domains: list[str], minimum_count: int = 10
    ) -> tuple[list[str], int]:
        """Remove the worst unhealthy mirrors, but never shrink the pool below its floor."""
        minimum_count = max(0, int(minimum_count))
        removed: list[str] = []
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT COUNT(*) FROM mirrors m
                WHERE NOT EXISTS (
                    SELECT 1 FROM mirror_sources s
                    WHERE s.domain=m.domain AND s.source_type='configured_primary'
                )
                """
            ).fetchone()
            count = int(row[0])
            for domain in domains:
                if count <= minimum_count:
                    break
                primary = connection.execute(
                    "SELECT 1 FROM mirror_sources WHERE domain=? AND source_type='configured_primary'",
                    (domain,),
                ).fetchone()
                if primary:
                    continue
                exists = connection.execute(
                    "SELECT 1 FROM mirrors WHERE domain=?", (domain,)
                ).fetchone()
                if not exists:
                    continue
                self._delete_domain(connection, domain)
                removed.append(domain)
                count -= 1
        return removed, count

    def record_discovery(
        self,
        domain: str,
        source_type: str,
        source_url: str,
        search_query: str = "",
        official_reference: bool = False,
    ) -> None:
        if _is_ukrainian_domain(domain):
            return
        now = utc_now()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO mirrors
                    (domain, first_seen, last_seen, official_reference, classification)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(domain) DO UPDATE SET
                    last_seen=excluded.last_seen,
                    official_reference=MAX(
                        mirrors.official_reference, excluded.official_reference
                    ),
                    classification=CASE
                        WHEN excluded.official_reference=1
                        THEN 'officially_referenced_unverified'
                        ELSE mirrors.classification
                    END
                """,
                (
                    domain, now, now, int(official_reference),
                    "officially_referenced_unverified"
                    if official_reference else "discovered_unverified",
                ),
            )
            connection.execute(
                """
                INSERT INTO mirror_sources
                    (domain, source_type, source_url, search_query, first_seen, last_seen)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(domain, source_type, source_url, search_query)
                DO UPDATE SET last_seen=excluded.last_seen
                """,
                (domain, source_type, source_url, search_query, now, now),
            )
        self.prune_to_limit(20)

    def record_check(self, domain: str, info: dict[str, Any], classification: str) -> None:
        now = utc_now()
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE mirrors SET
                    last_checked=?, status_code=?, latency_ms=?, final_url=?, page_title=?,
                    classification=?, check_count=check_count+1, last_error=?,
                    icmp_ping_ms=?, tcp_connect_ms=?, http_response_ms=?,
                    latency_source=?, ping_state=?
                WHERE domain=?
                """,
                (
                    now, info.get("status_code"), info.get("latency_ms"),
                    info.get("final_url"), info.get("title"), classification,
                    info.get("error"), info.get("icmp_ping_ms"),
                    info.get("tcp_connect_ms"), info.get("http_response_ms"),
                    info.get("latency_source"), info.get("ping_state"), domain,
                ),
            )
            connection.execute(
                """
                INSERT INTO mirror_checks
                    (domain, checked_at, status_code, latency_ms, final_url,
                     page_title, classification, error, icmp_ping_ms,
                     tcp_connect_ms, http_response_ms, latency_source, ping_state)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    domain, now, info.get("status_code"), info.get("latency_ms"),
                    info.get("final_url"), info.get("title"), classification,
                    info.get("error"), info.get("icmp_ping_ms"),
                    info.get("tcp_connect_ms"), info.get("http_response_ms"),
                    info.get("latency_source"), info.get("ping_state"),
                ),
            )

    def candidate_domains(self, limit: int = 100) -> list[dict[str, Any]]:
        """Return recent domains found by current or previous searches."""
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT domain, official_reference, last_seen, classification,
                       (SELECT COUNT(DISTINCT source_type)
                        FROM mirror_sources
                        WHERE mirror_sources.domain=mirrors.domain
                          AND source_type LIKE 'search_engine:%') AS search_engine_count,
                       latency_ms, icmp_ping_ms, latency_source
                FROM mirrors
                WHERE NOT EXISTS (
                    SELECT 1 FROM mirror_sources s
                    WHERE s.domain=mirrors.domain AND s.source_type='configured_primary'
                )
                ORDER BY last_seen DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def official_candidates(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT domain, official_reference, last_seen, classification
                FROM mirrors
                WHERE official_reference=1
                ORDER BY last_seen DESC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def summary(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT domain, first_seen, last_seen, last_checked, status_code,
                       latency_ms, final_url, page_title, classification, official_reference,
                       check_count, last_error, icmp_ping_ms, tcp_connect_ms,
                       http_response_ms, latency_source, ping_state
                FROM mirrors
                ORDER BY official_reference DESC, last_seen DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]


class MirrorDiscovery:
    """Maintain a persistent mirror pool and refresh searches at its low-water mark."""

    def __init__(self, settings: dict[str, Any] | None, logger) -> None:
        self.settings = settings or {}
        self.logger = logger
        configured_path = Path(
            str(self.settings.get("database_path", DEFAULT_DATABASE))
        ).expanduser()
        if not configured_path.is_absolute():
            configured_path = ROOT_DIR / configured_path
        self.registry = MirrorRegistry(configured_path)
        self.timeout = max(3.0, float(self.settings.get("request_timeout", 8)))
        self.max_search_results = max(
            1, int(self.settings.get("max_search_results", 12))
        )
        self.max_mirrors = min(20, max(1, int(self.settings.get("max_mirrors", 20))))
        self.min_mirrors = min(
            self.max_mirrors,
            max(0, int(self.settings.get("min_mirrors", 10))),
        )
        self.max_candidates = min(
            self.max_mirrors, max(1, int(self.settings.get("max_candidates", 20)))
        )
        self.max_probe_candidates = min(
            self.max_mirrors,
            max(1, int(self.settings.get("max_probe_candidates", self.max_mirrors))),
        )
        self.max_latency_ms = max(
            100, float(self.settings.get("max_latency_ms", 1500))
        )
        self.ping_timeout_seconds = max(
            0.5, float(self.settings.get("ping_timeout_seconds", 1.5))
        )
        self.geoip_timeout_seconds = max(
            1.0, float(self.settings.get("geoip_timeout_seconds", 4.0))
        )
        self.geoip_cache_days = max(
            1.0, float(self.settings.get("geoip_cache_days", 30))
        )

    def should_search_for_mirrors(self) -> bool:
        """Search only when the persistent pool has reached its low-water mark."""
        return self.registry.mirror_count() <= self.min_mirrors

    @staticmethod
    def is_usable_mirror(info: dict[str, Any]) -> bool:
        """Only accept responsive branded mirrors with confirmed non-UA IP geography."""
        return bool(
            info.get("country_code") != "UA"
            and "UA" not in (info.get("country_codes") or [])
            and not info.get("country_lookup_unverified")
            and info.get("reachable")
            and info.get("brand_match")
            and not info.get("directory_match")
            and info.get("latency_ms") is not None
        )

    @staticmethod
    def _search_url(engine: str, query: str) -> str | None:
        if engine == "duckduckgo":
            return f"https://html.duckduckgo.com/html/?{urlencode({'q': query})}"
        if engine == "bing":
            return f"https://www.bing.com/search?{urlencode({'q': query})}"
        return None

    @staticmethod
    def _unwrap_search_link(href: str, engine: str) -> str:
        base_url = {
            "duckduckgo": "https://html.duckduckgo.com/",
            "bing": "https://www.bing.com/",
        }.get(engine, "https://www.bing.com/")
        absolute = urljoin(base_url, href or "")
        parsed = urlsplit(absolute)
        query = parse_qs(parsed.query)
        if engine == "duckduckgo":
            target = query.get("uddg", [None])[0]
            return target or absolute
        for key in ("url", "u", "target"):
            target = query.get(key, [None])[0]
            if target and target.startswith(("https://", "http://")):
                return target
        return absolute

    def _run_search(self, engine: str, query: str) -> list[tuple[str, str]]:
        search_url = self._search_url(engine, query)
        if not search_url:
            self.logger.warning("[SEARCH] Unsupported provider: %s", engine)
            return []
        started = time.perf_counter()
        self.logger.info(
            "[SEARCH] Starting provider=%s query=%r url=%s",
            engine, query, search_url,
        )
        response = _fetch_html(search_url, self.timeout)
        if not response.get("body"):
            elapsed_ms = (time.perf_counter() - started) * 1000
            self.logger.warning(
                "[SEARCH] Provider=%s failed after %.1f ms: %s",
                engine, elapsed_ms, response.get("error"),
            )
            return []

        parser = _AnchorParser()
        try:
            parser.feed(response["body"])
        except Exception:
            pass

        found: dict[str, str] = {}
        search_hosts = {
            "bing.com", "www.bing.com",
            "duckduckgo.com", "html.duckduckgo.com", "bongacash.com",
        }
        mirror_terms = ("mirror", "mirrors", "зеркал", "зеркало", "зеркала")
        for href, label in parser.links:
            target = self._unwrap_search_link(href, engine)
            parsed_target = urlsplit(target)
            if parsed_target.scheme not in {"http", "https"}:
                continue
            host = _normalize_domain(parsed_target.hostname or "")
            if (
                not host or _is_ukrainian_domain(host)
                or host in search_hosts or host.endswith(".bongacash.com")
            ):
                continue

            label_lower = " ".join((label or "").lower().split())
            has_brand_label = "bongacam" in label_lower or "бонгакам" in label_lower
            has_mirror_label = any(term in label_lower for term in mirror_terms)
            # Keep generic hostnames too when the search-result title explicitly
            # identifies the destination as a BongaCams mirror.
            if _is_bongacams_candidate(host) or (
                has_brand_label and has_mirror_label
            ):
                found.setdefault(host, target)

            for domain in _domains_in_text(label):
                found.setdefault(domain, target)

        for domain in _domains_in_text(response["body"]):
            found.setdefault(domain, search_url)

        results = list(found.items())[: self.max_search_results]
        elapsed_ms = (time.perf_counter() - started) * 1000
        self.logger.info(
            "[SEARCH] Completed provider=%s query=%r results=%d elapsed=%.1f ms",
            engine, query, len(results), elapsed_ms,
        )
        for domain, source_url in results:
            self.logger.debug(
                "[SEARCH RESULT] provider=%s domain=%s source=%s",
                engine, domain, source_url,
            )
        return results

    def _fetch_official_references(self) -> list[tuple[str, str]]:
        sources = self.settings.get("official_sources", DEFAULT_OFFICIAL_SOURCES)
        found: dict[str, str] = {}
        self.logger.info(
            "[OFFICIAL SOURCES] Checking %d BongaCash page(s)", len(sources)
        )
        for index, source_url in enumerate(sources, start=1):
            source_started = time.perf_counter()
            self.logger.info(
                "[OFFICIAL SOURCES] (%d/%d) Fetching %s",
                index, len(sources), source_url,
            )
            parsed_source = urlsplit(str(source_url))
            source_host = (parsed_source.hostname or "").lower()
            if parsed_source.scheme != "https" or not (
                source_host == "bongacash.com"
                or source_host.endswith(".bongacash.com")
            ):
                self.logger.warning(
                    "Ignoring non-BongaCash official-source URL: %s", source_url
                )
                continue
            response = _fetch_html(
                str(source_url),
                self.timeout,
                {"bongacash.com"},
            )
            if not response.get("body"):
                self.logger.warning(
                    "Could not read official BongaCash source %s: %s",
                    source_url, response.get("error"),
                )
                continue
            page_domains = _domains_in_text(response["body"])
            self.logger.info(
                "[OFFICIAL SOURCES] (%d/%d) Complete: domains=%d elapsed=%.1f ms",
                index, len(sources), len(page_domains),
                (time.perf_counter() - source_started) * 1000,
            )
            for domain in page_domains:
                found.setdefault(domain, str(source_url))
        self.logger.info(
            "[OFFICIAL SOURCES] Finished: %d unique candidate(s)", len(found)
        )
        return list(found.items())

    def _country_code_for_ip(self, ip: str) -> tuple[str | None, str | None]:
        cached, country_code, cached_error = self.registry.cached_ip_country(
            ip, self.geoip_cache_days
        )
        if cached:
            return country_code, cached_error
        country_code, error = _lookup_ip_country_code(
            ip, self.geoip_timeout_seconds
        )
        self.registry.record_ip_country(ip, country_code, error)
        if country_code:
            self.logger.info("[GEOIP] ip=%s country=%s", ip, country_code)
        else:
            self.logger.warning("[GEOIP] ip=%s country=unknown error=%s", ip, error)
        return country_code, error

    def _probe(
        self, domain: str, metadata: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any], str]:
        metadata = metadata or {}
        source_label = (
            "current search result" if metadata.get("current_search_result")
            else "official/configured source" if metadata.get("official_reference")
            else "saved history"
        )
        self.logger.info("[PROBE] Starting domain=%s source=%s", domain, source_label)
        if _is_ukrainian_domain(domain):
            self.logger.warning("[GEOIP] REJECTED Ukrainian country-code domain: %s", domain)
            return {
                "status_code": None, "final_url": None, "title": "",
                "brand_match": False, "directory_match": False, "reachable": False,
                "icmp_ping_ms": None, "ping_state": "ukrainian_domain",
                "tcp_connect_ms": None, "http_response_ms": None, "latency_ms": None,
                "latency_source": None, "country_code": "UA", "country_codes": ["UA"],
                "error": "Ukrainian mirror domain excluded",
                "official_reference": bool(metadata.get("official_reference")),
                "search_engine_count": int(metadata.get("search_engine_count") or 0),
                "current_search_result": bool(metadata.get("current_search_result")),
                "configured_primary": bool(metadata.get("configured_primary")),
            }, "ukrainian_mirror_excluded"
        dns_started = time.perf_counter()
        resolved_addresses, dns_error = _resolve_public_host(domain)
        if not resolved_addresses:
            self.logger.warning(
                "[DNS] REJECTED domain=%s reason=%s elapsed=%.1f ms",
                domain, dns_error, (time.perf_counter() - dns_started) * 1000,
            )
            return {
                "status_code": None,
                "final_url": None,
                "title": "",
                "brand_match": False,
                "directory_match": False,
                "reachable": False,
                "icmp_ping_ms": None,
                "ping_state": "dns_rejected",
                "tcp_connect_ms": None,
                "http_response_ms": None,
                "latency_ms": None,
                "latency_source": None,
                "official_reference": bool(metadata.get("official_reference")),
                "search_engine_count": int(metadata.get("search_engine_count") or 0),
                "current_search_result": bool(metadata.get("current_search_result")),
                "configured_primary": bool(metadata.get("configured_primary")),
                "error": f"Candidate skipped by public-DNS guard: {dns_error}",
            }, "unresolved_or_non_public_dns"

        self.logger.info(
            "[DNS] OK domain=%s addresses=%s elapsed=%.1f ms",
            domain, ", ".join(resolved_addresses),
            (time.perf_counter() - dns_started) * 1000,
        )
        country_codes: list[str] = []
        geo_errors: list[str] = []
        for address in resolved_addresses:
            country_code, geo_error = self._country_code_for_ip(address)
            if country_code:
                country_codes.append(country_code)
            elif geo_error:
                geo_errors.append(f"{address}: {geo_error}")
        unique_country_codes = sorted(set(country_codes))
        if "UA" in unique_country_codes:
            self.logger.warning(
                "[GEOIP] REJECTED mirror=%s resolved_country_codes=%s",
                domain, ",".join(unique_country_codes),
            )
            return {
                "status_code": None, "final_url": None, "title": "",
                "brand_match": False, "directory_match": False, "reachable": False,
                "icmp_ping_ms": None, "ping_state": "ukrainian_ip",
                "tcp_connect_ms": None, "http_response_ms": None, "latency_ms": None,
                "latency_source": None, "country_code": "UA",
                "country_codes": unique_country_codes, "resolved_addresses": resolved_addresses,
                "error": "At least one resolved mirror IP is geolocated to Ukraine",
                "official_reference": bool(metadata.get("official_reference")),
                "search_engine_count": int(metadata.get("search_engine_count") or 0),
                "current_search_result": bool(metadata.get("current_search_result")),
                "configured_primary": bool(metadata.get("configured_primary")),
            }, "ukrainian_hosting_excluded"
        if geo_errors:
            self.logger.warning(
                "[GEOIP] Country lookup incomplete for domain=%s: %s",
                domain, "; ".join(geo_errors),
            )
        self.logger.info(
            "[PING] Sending ICMP echo domain=%s timeout=%.1f s",
            domain, self.ping_timeout_seconds,
        )
        ping = _icmp_ping(domain, self.ping_timeout_seconds)
        tcp_latency_ms = None
        tcp_error = None
        if ping.get("latency_ms") is not None:
            self.logger.info(
                "[PING] REPLY domain=%s latency=%.1f ms",
                domain, ping["latency_ms"],
            )
        else:
            self.logger.warning(
                "[PING] No ICMP reply domain=%s state=%s detail=%s",
                domain, ping.get("state"), ping.get("error"),
            )
            self.logger.info("[PING] Falling back to TCP/443 domain=%s", domain)
            tcp_latency_ms, tcp_error = _tcp_connect_latency_ms(
                domain, self.timeout
            )
            if tcp_latency_ms is not None:
                self.logger.info(
                    "[TCP] CONNECTED domain=%s latency=%.1f ms",
                    domain, tcp_latency_ms,
                )
            else:
                self.logger.warning("[TCP] Failed domain=%s error=%s", domain, tcp_error)

        allowed_hosts = {domain, "bongacams.com"}
        self.logger.info("[HTTPS] Checking public landing page https://%s/", domain)
        response = _fetch_html(
            f"https://{domain}/",
            self.timeout,
            allowed_hosts,
            max_bytes=350_000,
        )
        title, page_text = _page_metadata(response.get("body") or "")
        visible_text = f"{title} {page_text}".lower()
        brand_match = bool(re.search(r"bonga\s*cams", visible_text))
        directory_match = any(
            marker in visible_text[:12000] for marker in DIRECTORY_MARKERS
        )
        status = response.get("status_code")
        reachable = status is not None and 200 <= int(status) < 400

        if ping.get("latency_ms") is not None:
            latency_ms = float(ping["latency_ms"])
            latency_source = "icmp_ping"
        elif tcp_latency_ms is not None:
            latency_ms = float(tcp_latency_ms)
            latency_source = "tcp_connect_443"
        else:
            latency_ms = response.get("elapsed_ms")
            latency_source = "https_response"

        official_reference = bool(metadata.get("official_reference"))
        search_engine_count = int(metadata.get("search_engine_count") or 0)
        if directory_match:
            classification = "directory_not_mirror"
        elif reachable and brand_match and official_reference:
            classification = "officially_referenced_brand_match"
        elif reachable and brand_match and search_engine_count >= 2:
            classification = "multi_engine_brand_match_unverified"
        elif reachable and brand_match:
            classification = "single_source_brand_match_unverified"
        elif reachable:
            classification = "reachable_unverified"
        else:
            classification = "unavailable"

        self.logger.info(
            "[HTTPS] domain=%s status=%s elapsed=%s ms brand_match=%s directory=%s",
            domain, status, response.get("elapsed_ms"), brand_match, directory_match,
        )
        self.logger.info(
            "[PROBE] Finished domain=%s classification=%s effective_latency=%s ms via=%s",
            domain, classification, latency_ms, latency_source,
        )
        self.logger.debug(
            "[PROBE DEBUG] domain=%s title=%r final_url=%s icmp=%s tcp=%s https=%s "
            "official_reference=%s search_engine_count=%s dns=%s ping_error=%s "
            "tcp_error=%s http_error=%s",
            domain, title, response.get("final_url"), ping.get("latency_ms"),
            tcp_latency_ms, response.get("elapsed_ms"), official_reference,
            search_engine_count, resolved_addresses, ping.get("error"),
            tcp_error, response.get("error"),
        )

        info = {
            "status_code": status,
            "final_url": response.get("final_url"),
            "title": title,
            "country_code": unique_country_codes[0] if len(unique_country_codes) == 1 else None,
            "country_codes": unique_country_codes,
            "resolved_addresses": resolved_addresses,
            "country_lookup_unverified": bool(geo_errors),
            "brand_match": brand_match,
            "directory_match": directory_match,
            "reachable": reachable,
            "icmp_ping_ms": ping.get("latency_ms"),
            "ping_state": ping.get("state"),
            "ping_error": ping.get("error"),
            "tcp_connect_ms": tcp_latency_ms,
            "tcp_connect_error": tcp_error,
            "http_response_ms": response.get("elapsed_ms"),
            "latency_ms": latency_ms,
            "latency_source": latency_source,
            "official_reference": official_reference,
            "search_engine_count": search_engine_count,
            "current_search_result": bool(metadata.get("current_search_result")),
            "configured_primary": bool(metadata.get("configured_primary")),
            "error": response.get("error"),
        }
        return info, classification

    def discover(self, primary_url: str) -> dict[str, Any]:
        """Reuse saved mirrors and search again only when the pool reaches its low-water mark."""
        self.logger.info(
            "[DISCOVERY] Checking the persistent BongaCams mirror pool over a direct connection "
            "(Tor and HTTP proxies are disabled)"
        )
        primary = urlsplit(primary_url)
        primary_domain = _normalize_domain(primary.hostname or "")
        if not primary_domain:
            raise ValueError("Primary BongaCams URL has an invalid hostname")

        saved_pool_before_search = self.registry.mirror_count()
        search_required = self.should_search_for_mirrors()
        discovered: dict[str, dict[str, Any]] = {}
        official_refs: list[tuple[str, str]] = []
        queries = self.settings.get("search_queries", DEFAULT_SEARCH_QUERIES)
        # Yandex is disabled at code level: stale configuration cannot re-enable it.
        configured_engines = self.settings.get(
            "search_engines", ["duckduckgo", "bing"]
        )
        engines = [
            str(engine).strip().lower()
            for engine in configured_engines
            if str(engine).strip().lower() in {"duckduckgo", "bing"}
        ]

        if search_required:
            jobs = [(str(engine), str(query)) for engine in engines for query in queries]
            self.logger.info(
                "[DISCOVERY] Pool=%d/%d reached low-water mark=%d; searching providers=%s "
                "queries=%d requests=%d",
                saved_pool_before_search, self.max_mirrors, self.min_mirrors,
                ", ".join(str(engine) for engine in engines),
                len(queries), len(jobs),
            )
            official_refs = self._fetch_official_references()
            for domain, source_url in official_refs:
                discovered[domain] = {
                    "official_reference": True,
                    "sources": [{
                        "source_type": "official_affiliate_reference",
                        "source_url": source_url,
                        "query": "",
                    }],
                }

            with ThreadPoolExecutor(max_workers=min(8, max(1, len(jobs)))) as pool:
                futures = {
                    pool.submit(self._run_search, engine, query): (engine, query)
                    for engine, query in jobs
                }
                for future in as_completed(futures):
                    engine, query = futures[future]
                    try:
                        results = future.result()
                    except Exception as exc:
                        self.logger.debug(
                            "Search failed (%s, %r): %s", engine, query, exc
                        )
                        continue
                    for domain, source_url in results:
                        current = discovered.setdefault(
                            domain,
                            {"official_reference": False, "sources": []},
                        )
                        current["sources"].append({
                            "source_type": f"search_engine:{engine}",
                            "source_url": source_url,
                            "query": query,
                        })
        else:
            self.logger.info(
                "[DISCOVERY] Saved pool=%d/%d is above low-water mark=%d; "
                "search engines and official sources are skipped",
                saved_pool_before_search, self.max_mirrors, self.min_mirrors,
            )

        discovered = {
            domain: item for domain, item in discovered.items()
            if not _is_ukrainian_domain(domain)
        }
        discovered.pop(primary_domain, None)
        self.logger.info(
            "[DISCOVERY] Candidate collection complete: %d unique non-primary candidate(s)",
            len(discovered),
        )
        for domain, item in sorted(discovered.items()):
            engines_found = sorted({
                str(source["source_type"]).split(":", 1)[1]
                for source in item["sources"]
                if str(source["source_type"]).startswith("search_engine:")
            })
            self.logger.info(
                "[CANDIDATE] domain=%s providers=%s official_reference=%s sources=%d",
                domain, ",".join(engines_found) or "official-source",
                item["official_reference"], len(item["sources"]),
            )

        def source_engine_names(item: dict[str, Any]) -> set[str]:
            return {
                str(source.get("source_type", "")).split(":", 1)[1]
                for source in item.get("sources", [])
                if str(source.get("source_type", "")).startswith("search_engine:")
            }

        sorted_discovered = sorted(
            discovered.items(),
            key=lambda pair: (
                not bool(pair[1].get("official_reference")),
                -len(source_engine_names(pair[1])),
                -len(pair[1].get("sources", [])),
                pair[0],
            ),
        )
        # Save every current lead and its provenance, including candidates outside
        # this run's network-probe budget.
        for domain, item in sorted_discovered:
            self.logger.debug("[REGISTRY] Saving domain=%s", domain)
            for source in item["sources"]:
                self.registry.record_discovery(
                    domain=domain,
                    source_type=source["source_type"],
                    source_url=source["source_url"],
                    search_query=source["query"],
                    official_reference=item["official_reference"],
                )
        removed_for_capacity = self.registry.prune_to_limit(self.max_mirrors)
        if removed_for_capacity:
            self.logger.info(
                "[REGISTRY] Capacity=%d; evicted oldest mirror(s): %s",
                self.max_mirrors, ", ".join(removed_for_capacity),
            )
        self.logger.info(
            "[PING] Checking configured primary domain first: %s", primary_domain
        )
        primary_info, primary_classification = self._probe(
            primary_domain,
            {
                "configured_primary": True,
                "official_reference": True,
                "current_search_result": False,
            },
        )
        self.registry.record_discovery(
            primary_domain, "configured_primary", primary_url, ""
        )
        self.registry.record_check(
            primary_domain, primary_info, primary_classification
        )

        current_targets: list[dict[str, Any]] = []
        for domain, item in sorted_discovered:
            engines_for_domain = source_engine_names(item)
            current_targets.append({
                "domain": domain,
                "official_reference": bool(item.get("official_reference")),
                "search_engine_count": len(engines_for_domain),
                "current_search_result": True,
                "source_engines": sorted(engines_for_domain),
            })

        registered_domains = {
            item["domain"] for item in self.registry.candidate_domains(self.max_mirrors)
        }
        current_targets = [
            item for item in current_targets if item["domain"] in registered_domains
        ]
        current_domains = {item["domain"] for item in current_targets}
        history_targets = [
            {
                **item,
                "current_search_result": False,
                "source_engines": [],
            }
            for item in self.registry.candidate_domains(
                max(self.max_candidates * 4, self.max_probe_candidates)
            )
            if item["domain"] not in current_domains
            and item["domain"] != primary_domain
        ]
        # Fresh search results are always probed before older stored candidates.
        probe_targets = (
            current_targets + history_targets
        )[: min(self.max_probe_candidates, self.max_mirrors)]

        usable = self.is_usable_mirror

        probe_results: list[tuple[str, dict[str, Any], str, bool]] = [
            (
                primary_domain,
                primary_info,
                primary_classification,
                usable(primary_info),
            )
        ]

        self.logger.info(
            "[PING QUEUE] Threshold=%.0f ms timeout=%.1f s candidates=%d "
            "(fresh search results first)",
            self.max_latency_ms,
            self.ping_timeout_seconds,
            len(probe_targets),
        )
        with ThreadPoolExecutor(max_workers=min(12, max(1, len(probe_targets)))) as pool:
            futures = {
                pool.submit(self._probe, item["domain"], item): item
                for item in probe_targets
            }
            for future in as_completed(futures):
                item = futures[future]
                domain = item["domain"]
                try:
                    info, classification = future.result()
                except Exception as exc:
                    info = {
                        "status_code": None,
                        "final_url": None,
                        "title": "",
                        "reachable": False,
                        "brand_match": False,
                        "directory_match": False,
                        "icmp_ping_ms": None,
                        "ping_state": "probe_error",
                        "tcp_connect_ms": None,
                        "http_response_ms": None,
                        "latency_ms": None,
                        "latency_source": None,
                        "official_reference": bool(item.get("official_reference")),
                        "search_engine_count": int(item.get("search_engine_count") or 0),
                        "current_search_result": bool(item.get("current_search_result")),
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                    classification = "unavailable"
                self.registry.record_check(domain, info, classification)
                probe_results.append((domain, info, classification, usable(info)))

        ukrainian_host_domains = [
            domain
            for domain, info, classification, _ in probe_results
            if domain != primary_domain and (
                info.get("country_code") == "UA"
                or "UA" in (info.get("country_codes") or [])
                or classification in {
                    "ukrainian_hosting_excluded", "ukrainian_mirror_excluded"
                }
            )
        ]
        removed_ukrainian = self.registry.remove_domains(ukrainian_host_domains)
        if removed_ukrainian:
            self.logger.warning(
                "[REGISTRY] Permanently removed Ukrainian mirror(s), ignoring the 10-entry floor: %s",
                ", ".join(removed_ukrainian),
            )

        bad_mirrors = [
            (domain, info)
            for domain, info, classification, is_usable in probe_results
            if domain != primary_domain and (
                not is_usable
                or info.get("latency_ms") is None
                or float(info.get("latency_ms") or 0) > self.max_latency_ms
            )
        ]
        bad_mirrors.sort(
            key=lambda item: (
                item[1].get("latency_ms") is None,
                float(item[1].get("latency_ms") or 0),
            ),
            reverse=True,
        )
        removed_unhealthy, pool_count = self.registry.remove_unhealthy_to_floor(
            [domain for domain, _ in bad_mirrors],
            self.min_mirrors,
        )
        if removed_unhealthy:
            self.logger.warning(
                "[REGISTRY] Removed %d unhealthy/slow mirror(s); pool=%d/%d: %s",
                len(removed_unhealthy), pool_count, self.max_mirrors,
                ", ".join(removed_unhealthy),
            )
        else:
            self.logger.info(
                "[REGISTRY] Mirror pool health pass complete: %d/%d saved "
                "(minimum floor=%d); fresh search runs on every startup",
                pool_count, self.max_mirrors, self.min_mirrors,
            )
        if pool_count <= self.min_mirrors:
            self.logger.info(
                "[REGISTRY] Pool reached %d mirrors; the next discovery cycle "
                "will search and refill toward %d",
                self.min_mirrors, self.max_mirrors,
            )

        latency_sorted = sorted(
            (item for item in probe_results if item[3]),
            key=lambda item: float(item[1]["latency_ms"]),
        )
        below_threshold = [
            item for item in latency_sorted
            if float(item[1]["latency_ms"]) <= self.max_latency_ms
        ]
        if below_threshold:
            selected = below_threshold[0]
            selected_reason = "fastest_valid_host_below_latency_threshold"
        elif latency_sorted:
            selected = latency_sorted[0]
            selected_reason = "fastest_valid_host_all_hosts_above_latency_threshold"
        else:
            selected = None
            selected_reason = "no_reachable_brand_match"

        if selected:
            selected_domain, selected_info, _, _ = selected
            selected_url = (
                primary_url.rstrip("/") + "/"
                if selected_domain == primary_domain
                else f"https://{selected_domain}/"
            )
        else:
            selected_domain = primary_domain
            selected_info = primary_info
            selected_url = primary_url.rstrip("/") + "/"

        latency_report = [
            {
                "domain": domain,
                "status_code": info.get("status_code"),
                "icmp_ping_ms": info.get("icmp_ping_ms"),
                "ping_state": info.get("ping_state"),
                "tcp_connect_ms": info.get("tcp_connect_ms"),
                "http_response_ms": info.get("http_response_ms"),
                "latency_ms": info.get("latency_ms"),
                "latency_source": info.get("latency_source"),
                "classification": classification,
                "country_code": info.get("country_code"),
                "country_codes": info.get("country_codes", []),
                "country_lookup_unverified": info.get("country_lookup_unverified", False),
                "official_reference": info.get("official_reference", False),
                "search_engine_count": info.get("search_engine_count", 0),
                "current_search_result": info.get("current_search_result", False),
                "usable": is_usable,
                "error": info.get("error"),
            }
            for domain, info, classification, is_usable in sorted(
                probe_results,
                key=lambda item: (
                    item[1].get("latency_ms") is None,
                    item[1].get("latency_ms") or float("inf"),
                ),
            )
        ]

        history = self.registry.summary(self.max_candidates)
        self.logger.info(
            "[SELECTION] Search results=%d official references=%d "
            "primary_ping=%s ms via=%s selected=%s latency=%s ms reason=%s",
            len(discovered),
            len(official_refs),
            primary_info.get("icmp_ping_ms"),
            primary_info.get("latency_source"),
            selected_url,
            selected_info.get("latency_ms"),
            selected_reason,
        )
        for item in latency_report:
            self.logger.info(
                "[PING SUMMARY] domain=%s ICMP=%sms (%s) TCP443=%sms HTTPS=%sms "
                "effective=%sms via=%s HTTP=%s usable=%s",
                item["domain"],
                item["icmp_ping_ms"],
                item["ping_state"],
                item["tcp_connect_ms"],
                item["http_response_ms"],
                item["latency_ms"],
                item["latency_source"],
                item["status_code"],
                item["usable"],
            )

        return {
            "enabled": True,
            "database_path": str(self.registry.database_path),
            "searched_at": utc_now(),
            "primary_url": primary_url,
            "primary_status_code": primary_info.get("status_code"),
            "primary_icmp_ping_ms": primary_info.get("icmp_ping_ms"),
            "primary_ping_state": primary_info.get("ping_state"),
            "primary_tcp_connect_ms": primary_info.get("tcp_connect_ms"),
            "primary_http_response_ms": primary_info.get("http_response_ms"),
            "primary_latency_ms": primary_info.get("latency_ms"),
            "primary_latency_source": primary_info.get("latency_source"),
            "primary_classification": primary_classification,
            "latency_threshold_ms": self.max_latency_ms,
            "ping_timeout_seconds": self.ping_timeout_seconds,
            "search_performed": search_required,
            "saved_pool_before_search": saved_pool_before_search,
            "geoip_cache_days": self.geoip_cache_days,
            "removed_ukrainian_mirrors": removed_ukrainian,
            "latency_report": latency_report,
            "ranked_candidate_urls": [
                {
                    "domain": domain,
                    "url": "https://" + domain + "/",
                    "latency_ms": info.get("latency_ms"),
                    "latency_source": info.get("latency_source"),
                }
                for domain, info, _, _ in latency_sorted
            ],
            "mirror_pool_count": self.registry.mirror_count(),
            "mirror_pool_minimum": self.min_mirrors,
            "mirror_pool_maximum": self.max_mirrors,
            "removed_unhealthy_mirrors": removed_unhealthy,
            "selected_url": selected_url,
            "selected_domain": selected_domain,
            "selected_latency_ms": selected_info.get("latency_ms"),
            "selected_latency_source": selected_info.get("latency_source"),
            "selected_reason": selected_reason,
            "candidate_count": len(discovered),
            "probed_candidate_count": len(probe_targets),
            "official_reference_count": len(official_refs),
            "current_search_results": [
                {
                    "domain": domain,
                    "official_reference": bool(item.get("official_reference")),
                    "source_engines": sorted(source_engine_names(item)),
                    "source_urls": sorted({
                        str(source.get("source_url") or "")
                        for source in item.get("sources", [])
                    }),
                }
                for domain, item in sorted_discovered
            ],
            "candidates": history,
            "automatic_fallback_policy": (
                "The SQLite mirror pool is retained between runs and capped at 20. "
                "Saved mirrors are re-probed on every run without search. Search engines "
                "and official sources are contacted only when the saved pool reaches "
                "the configured low-water mark of 10. Ukrainian country-code domains "
                "and hosts whose resolved IPs are geolocated to UA are excluded. "
                "IP country results are cached locally for the configured TTL. ICMP is "
                "preferred; TCP 443 and HTTPS response time are fallbacks. A mirror "
                "must be reachable over HTTPS and return BongaCams branding."
            ),
        }
