"""Discover BongaCams mirror candidates and keep a local history.

Search-engine results are treated as unverified leads. Automatic browser fallback is
limited to HTTPS domains explicitly referenced by the BongaCash affiliate site and
whose fetched page contains BongaCams branding.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
import re
import sqlite3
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
    '"BongaCams" new domain Russia',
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


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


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


def _is_bongacams_candidate(domain: str) -> bool:
    domain = domain.lower()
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
            raw = response.read(1_500_000)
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

    def record_discovery(
        self,
        domain: str,
        source_type: str,
        source_url: str,
        search_query: str = "",
        official_reference: bool = False,
    ) -> None:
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

    def record_check(self, domain: str, info: dict[str, Any], classification: str) -> None:
        now = utc_now()
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE mirrors SET
                    last_checked=?, status_code=?, latency_ms=?, final_url=?, page_title=?,
                    classification=?, check_count=check_count+1, last_error=?
                WHERE domain=?
                """,
                (
                    now, info.get("status_code"), info.get("latency_ms"),
                    info.get("final_url"), info.get("title"), classification,
                    info.get("error"), domain,
                ),
            )
            connection.execute(
                """
                INSERT INTO mirror_checks
                    (domain, checked_at, status_code, latency_ms, final_url,
                     page_title, classification, error)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    domain, now, info.get("status_code"), info.get("latency_ms"),
                    info.get("final_url"), info.get("title"), classification,
                    info.get("error"),
                ),
            )

    def candidate_domains(self, limit: int = 100) -> list[dict[str, Any]]:
        """Return recent domains found by current or previous searches."""
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT domain, official_reference, last_seen, classification
                FROM mirrors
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
                       check_count, last_error
                FROM mirrors
                ORDER BY official_reference DESC, last_seen DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]


class MirrorDiscovery:
    """Search for changing mirror domains and safely select an official-source lead."""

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
        self.max_candidates = max(1, int(self.settings.get("max_candidates", 40)))
        self.max_probe_candidates = max(
            1, int(self.settings.get("max_probe_candidates", 24))
        )
        self.max_latency_ms = max(
            100, float(self.settings.get("max_latency_ms", 2500))
        )

    @staticmethod
    def _search_url(engine: str, query: str) -> str | None:
        if engine == "duckduckgo":
            return f"https://html.duckduckgo.com/html/?{urlencode({'q': query})}"
        if engine == "bing":
            return f"https://www.bing.com/search?{urlencode({'q': query})}"
        if engine == "yandex":
            return f"https://yandex.ru/search/?{urlencode({'text': query})}"
        return None

    @staticmethod
    def _unwrap_search_link(href: str, engine: str) -> str:
        base_url = {
            "duckduckgo": "https://html.duckduckgo.com/",
            "yandex": "https://yandex.ru/",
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
            return []
        response = _fetch_html(search_url, self.timeout)
        if not response.get("body"):
            self.logger.debug(
                "Mirror search provider %s failed for query %r: %s",
                engine, query, response.get("error"),
            )
            return []

        parser = _AnchorParser()
        try:
            parser.feed(response["body"])
        except Exception:
            pass

        found: dict[str, str] = {}
        for href, label in parser.links:
            target = self._unwrap_search_link(href, engine)
            parsed_target = urlsplit(target)
            if parsed_target.scheme not in {"http", "https"}:
                continue
            host = _normalize_domain(parsed_target.hostname or "")
            if host and _is_bongacams_candidate(host):
                found.setdefault(host, target)
            for domain in _domains_in_text(label):
                found.setdefault(domain, target)

        for domain in _domains_in_text(response["body"]):
            found.setdefault(domain, search_url)

        return list(found.items())[: self.max_search_results]

    def _fetch_official_references(self) -> list[tuple[str, str]]:
        sources = self.settings.get("official_sources", DEFAULT_OFFICIAL_SOURCES)
        found: dict[str, str] = {}
        for source_url in sources:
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
            for domain in _domains_in_text(response["body"]):
                found.setdefault(domain, str(source_url))
        return list(found.items())

    def _probe(self, domain: str) -> tuple[dict[str, Any], str]:
        allowed_hosts = {
            domain,
            "bongacams.com",
        }
        response = _fetch_html(
            f"https://{domain}/",
            self.timeout,
            allowed_hosts,
        )
        title, page_text = _page_metadata(response.get("body") or "")
        visible_text = f"{title} {page_text}".lower()
        brand_match = bool(re.search(r"bonga\s*cams", visible_text))
        directory_match = any(
            marker in visible_text[:12000] for marker in DIRECTORY_MARKERS
        )
        status = response.get("status_code")
        reachable = status is not None and 200 <= int(status) < 400

        if directory_match:
            classification = "directory_not_mirror"
        elif reachable and brand_match:
            classification = "brand_match_unverified"
        elif reachable:
            classification = "reachable_unverified"
        else:
            classification = "unavailable"

        info = {
            "status_code": status,
            "final_url": response.get("final_url"),
            "title": title,
            "brand_match": brand_match,
            "directory_match": directory_match,
            "reachable": reachable,
            "latency_ms": response.get("elapsed_ms"),
            "error": response.get("error"),
        }
        return info, classification

    def discover(self, primary_url: str) -> dict[str, Any]:
        """Search on each run, persist every candidate, then choose a safe entry."""
        self.logger.info(
            "Searching for current BongaCams mirror domains over a direct connection "
            "(Tor and HTTP proxies are not configured)"
        )
        primary = urlsplit(primary_url)
        primary_domain = _normalize_domain(primary.hostname or "")
        if not primary_domain:
            raise ValueError("Primary BongaCams URL has an invalid hostname")

        queries = self.settings.get("search_queries", DEFAULT_SEARCH_QUERIES)
        engines = self.settings.get(
            "search_engines", ["yandex", "duckduckgo", "bing"]
        )
        jobs = [(str(engine), str(query)) for engine in engines for query in queries]

        discovered: dict[str, dict[str, Any]] = {}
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

        with ThreadPoolExecutor(max_workers=min(6, max(1, len(jobs)))) as pool:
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
                        "source_type": "search_result",
                        "source_url": source_url,
                        "query": query,
                    })

        discovered.pop(primary_domain, None)
        for domain, item in list(discovered.items())[: self.max_candidates]:
            for source in item["sources"]:
                self.registry.record_discovery(
                    domain=domain,
                    source_type=source["source_type"],
                    source_url=source["source_url"],
                    search_query=source["query"],
                    official_reference=item["official_reference"],
                )

        primary_info, primary_classification = self._probe(primary_domain)
        self.registry.record_discovery(
            primary_domain, "configured_primary", primary_url, ""
        )
        self.registry.record_check(
            primary_domain, primary_info, primary_classification
        )

        # Probe the configured domain plus domains found in THIS run's search
        # results. Previously discovered domains are retained as a fallback pool.
        candidate_rows: dict[str, dict[str, Any]] = {
            item["domain"]: item for item in self.registry.candidate_domains(
                max(self.max_candidates * 3, self.max_probe_candidates)
            )
        }
        for domain, item in discovered.items():
            candidate_rows[domain] = {
                "domain": domain,
                "official_reference": bool(item["official_reference"]),
                "last_seen": utc_now(),
                "classification": "new_search_result",
            }
        candidate_rows.pop(primary_domain, None)

        probe_targets = list(candidate_rows.values())[: self.max_probe_candidates]
        probe_results: list[tuple[str, dict[str, Any], str, bool]] = []
        primary_usable = (
            primary_info.get("reachable")
            and primary_info.get("brand_match")
            and not primary_info.get("directory_match")
            and primary_info.get("latency_ms") is not None
            and float(primary_info["latency_ms"]) <= self.max_latency_ms
        )
        probe_results.append((
            primary_domain, primary_info, primary_classification, primary_usable
        ))

        self.logger.info(
            "Latency threshold: %.0f ms; checking up to %d mirror candidates",
            self.max_latency_ms, len(probe_targets),
        )
        with ThreadPoolExecutor(max_workers=min(8, max(1, len(probe_targets)))) as pool:
            futures = {
                pool.submit(self._probe, item["domain"]): item
                for item in probe_targets
            }
            for future in as_completed(futures):
                item = futures[future]
                domain = item["domain"]
                try:
                    info, classification = future.result()
                except Exception as exc:
                    info = {
                        "status_code": None, "final_url": None, "title": "",
                        "latency_ms": None, "reachable": False,
                        "brand_match": False, "directory_match": False,
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                    classification = "unavailable"
                self.registry.record_check(domain, info, classification)
                usable = (
                    info.get("reachable")
                    and info.get("brand_match")
                    and not info.get("directory_match")
                    and info.get("latency_ms") is not None
                    and float(info["latency_ms"]) <= self.max_latency_ms
                )
                probe_results.append((domain, info, classification, bool(usable)))

        usable_results = [item for item in probe_results if item[3]]
        usable_results.sort(key=lambda item: float(item[1]["latency_ms"]))
        if usable_results:
            best_domain, best_info, best_classification, _ = usable_results[0]
            selected_url = f"https://{best_domain}/"
            selected_reason = (
                "lowest_https_response_latency_with_bongacams_brand_match"
            )
        else:
            selected_url = primary_url.rstrip("/") + "/"
            selected_reason = "no_verified_brand_match_below_latency_threshold"

        latency_report = [
            {
                "domain": domain,
                "status_code": info.get("status_code"),
                "latency_ms": info.get("latency_ms"),
                "classification": classification,
                "usable": usable,
                "error": info.get("error"),
            }
            for domain, info, classification, usable in sorted(
                probe_results,
                key=lambda item: (
                    item[1].get("latency_ms") is None,
                    item[1].get("latency_ms") or float("inf"),
                ),
            )
        ]

        history = self.registry.summary(self.max_candidates)
        self.logger.info(
            "Mirror discovery completed: found=%d official_references=%d "
            "primary_status=%s primary_latency_ms=%s selected=%s selected_reason=%s",
            len(discovered),
            len(official_refs),
            primary_info.get("status_code"),
            primary_info.get("latency_ms"),
            selected_url,
            selected_reason,
        )
        if discovered:
            self.logger.info(
                "Mirror candidates (unverified search results are stored but never "
                "opened automatically): %s",
                ", ".join(
                    f"{domain}[{'+'.join(sorted({s['source_type'] for s in item['sources']}))}]"
                    for domain, item in list(discovered.items())[: self.max_candidates]
                ),
            )

        return {
            "enabled": True,
            "database_path": str(self.registry.database_path),
            "searched_at": utc_now(),
            "primary_url": primary_url,
            "primary_status_code": primary_info.get("status_code"),
            "primary_latency_ms": primary_info.get("latency_ms"),
            "primary_classification": primary_classification,
            "latency_threshold_ms": self.max_latency_ms,
            "latency_report": latency_report,
            "selected_url": selected_url,
            "selected_reason": selected_reason,
            "candidate_count": len(discovered),
            "official_reference_count": len(official_refs),
            "candidates": history,
            "automatic_fallback_policy": (
                "Search-engine and BongaCash candidates are probed on every run. "
                "A candidate is eligible only when HTTPS responds, its page contains "
                "BongaCams branding, it is not a mirror directory, and measured "
                "response latency is at or below the configured threshold. The "
                "fastest eligible host is selected. Branding is not cryptographic "
                "proof of ownership; do not enter credentials on mirror domains."
            ),
        }
