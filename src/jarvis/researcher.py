"""Small local-first web researcher with bounded, source-aware HTTP reads."""

from __future__ import annotations

import ipaddress
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import ClassVar
from urllib.parse import parse_qs, urlsplit

SEARCH_ENDPOINTS = (
    "https://html.duckduckgo.com/html/",
    "https://lite.duckduckgo.com/lite/",
)
MAX_SEARCH_BYTES = 300_000
MAX_PAGE_BYTES = 1_000_000
MAX_EXTRACTED_CHARS = 4_000
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class ResearchError(ValueError):
    """Search or page retrieval failed or was rejected by safety limits."""


@dataclass(frozen=True, slots=True)
class SearchResult:
    title: str
    url: str
    snippet: str


@dataclass(frozen=True, slots=True)
class ResearchPage:
    title: str
    url: str
    retrieved_at: str
    content: str


class _SearchParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[SearchResult] = []
        self._in_result = False
        self._result_depth = 0
        self._in_title = False
        self._in_snippet = False
        self._current_title: list[str] = []
        self._current_snippet: list[str] = []
        self._current_url = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        classes = set((attributes.get("class") or "").split())
        if tag == "a" and "result-link" in classes:
            self._finish_result()
            self._in_result = True
            self._current_url = self._unwrap_url(attributes.get("href") or "")
            self._in_title = True
            return
        if tag == "div" and "result" in classes and not self._in_result:
            self._in_result = True
            self._result_depth = 1
            self._current_title = []
            self._current_snippet = []
            self._current_url = ""
        elif self._in_result and classes.intersection({"result__snippet", "result-snippet"}):
            self._in_snippet = True
            if tag == "div":
                self._result_depth += 1
        elif tag == "div" and self._in_result:
            self._result_depth += 1
        elif self._in_result and tag == "a" and "result__a" in classes:
            self._in_title = True
            self._current_url = self._unwrap_url(attributes.get("href") or "")

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._in_title = False
        if tag in {"div", "td"} and self._in_snippet:
            self._in_snippet = False
        if tag == "div" and self._in_result:
            self._result_depth -= 1
        if tag == "div" and self._in_result and self._result_depth == 0:
            self._finish_result()

    def close(self) -> None:
        super().close()
        self._finish_result()

    def _finish_result(self) -> None:
        title = " ".join("".join(self._current_title).split())
        snippet = " ".join("".join(self._current_snippet).split())
        if title and self._current_url:
            self.items.append(SearchResult(title, self._current_url, snippet[:1000]))
        self._in_result = False
        self._result_depth = 0
        self._in_title = False
        self._in_snippet = False
        self._current_title = []
        self._current_snippet = []
        self._current_url = ""

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._current_title.append(data)
        elif self._in_snippet:
            self._current_snippet.append(data)

    @staticmethod
    def _unwrap_url(value: str) -> str:
        if value.startswith("//"):
            value = "https:" + value
        parsed = urlsplit(value)
        if parsed.hostname and parsed.hostname.endswith("duckduckgo.com"):
            redirected = parse_qs(parsed.query).get("uddg", [""])[0]
            if redirected:
                value = redirected
        return value


class _PageTextParser(HTMLParser):
    _SKIP: ClassVar[set[str]] = {"script", "style", "noscript", "svg", "nav", "header", "footer"}
    _BLOCK: ClassVar[set[str]] = {"p", "div", "section", "article", "main", "li", "h1", "h2", "h3", "br"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self.parts: list[str] = []
        self.title_parts: list[str] = []
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._SKIP:
            self._skip_depth += 1
        elif tag == "title":
            self._in_title = True
        elif tag in self._BLOCK and not self._skip_depth:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP and self._skip_depth:
            self._skip_depth -= 1
        elif tag == "title":
            self._in_title = False
        elif tag in self._BLOCK and not self._skip_depth:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        cleaned = " ".join(data.split())
        if not cleaned:
            return
        self.parts.append(cleaned)
        if self._in_title:
            self.title_parts.append(cleaned)


class WebResearcher:
    def __init__(self, timeout_seconds: float = 8.0) -> None:
        if not 1 <= timeout_seconds <= 30:
            raise ValueError("timeout_seconds must be between 1 and 30")
        self.timeout_seconds = timeout_seconds

    def search(self, query: str, limit: int = 5) -> list[SearchResult]:
        clean_query = " ".join(query.split())
        if not clean_query or len(clean_query) > 500:
            raise ResearchError("Search query must contain 1 to 500 characters")
        if not 1 <= limit <= 10:
            raise ResearchError("limit must be between 1 and 10")
        body = b""
        last_error = "Search provider unavailable"
        for endpoint in SEARCH_ENDPOINTS:
            url = endpoint + "?" + urllib.parse.urlencode({"q": clean_query})
            request = urllib.request.Request(
                url,
                headers={"User-Agent": USER_AGENT, "Accept": "text/html"},
            )
            try:
                with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                    if response.status != 200:
                        last_error = f"Search provider returned HTTP {response.status}"
                        continue
                    if response.headers.get_content_type() != "text/html":
                        last_error = "Search provider did not return HTML"
                        continue
                    body = response.read(MAX_SEARCH_BYTES + 1)
                    break
            except (OSError, urllib.error.URLError, TimeoutError) as exc:
                last_error = f"Search provider unavailable: {exc}"
        else:
            raise ResearchError(last_error)
        if len(body) > MAX_SEARCH_BYTES:
            raise ResearchError("Search response exceeded the size limit")
        parser = _SearchParser()
        parser.feed(body.decode("utf-8", errors="replace"))
        unique: list[SearchResult] = []
        seen: set[str] = set()
        for item in parser.items:
            if item.url not in seen and self._is_public_url(item.url):
                unique.append(item)
                seen.add(item.url)
            if len(unique) >= limit:
                break
        return unique

    def fetch(self, url: str) -> ResearchPage:
        current_url = url
        if not self._is_public_url(current_url):
            raise ResearchError("Only public HTTP(S) pages can be fetched")
        opener = urllib.request.build_opener(_NoRedirectHandler())
        body = b""
        final_url = current_url
        for redirect_count in range(6):
            if not self._is_public_url(current_url):
                raise ResearchError("Redirect target is not a public HTTP(S) URL")
            self._require_public_dns(current_url)
            request = urllib.request.Request(
                current_url,
                headers={"User-Agent": USER_AGENT,
                         "Accept": "text/html,text/plain,application/json,application/xhtml+xml,text/markdown"},
            )
            try:
                response = opener.open(request, timeout=self.timeout_seconds)
            except urllib.error.HTTPError as exc:
                location = exc.headers.get("Location", "")
                if exc.code in {301, 302, 303, 307, 308} and location:
                    exc.close()
                    if redirect_count == 5:
                        raise ResearchError("Page exceeded the redirect limit")
                    current_url = self._redirect_target(current_url, location)
                    continue
                raise ResearchError(f"Page returned HTTP {exc.code}") from exc
            except (OSError, urllib.error.URLError, TimeoutError) as exc:
                raise ResearchError(f"Page could not be read: {exc}") from exc
            with response:
                if response.status != 200:
                    raise ResearchError(f"Page returned HTTP {response.status}")
                content_type = response.headers.get_content_type()
                if content_type not in {
                    "text/html", "text/plain", "application/json",
                    "application/xhtml+xml", "text/markdown",
                }:
                    raise ResearchError("Unsupported page content type")
                body = response.read(MAX_PAGE_BYTES + 1)
                final_url = response.geturl()
            break
        else:
            raise ResearchError("Page exceeded the redirect limit")
        if len(body) > MAX_PAGE_BYTES:
            raise ResearchError("Page exceeded the 1 MB read limit")
        parser = _PageTextParser()
        parser.feed(body.decode("utf-8", errors="replace"))
        content = " ".join(" ".join(parser.parts).split())[:MAX_EXTRACTED_CHARS]
        if not content:
            raise ResearchError("Page did not contain readable text")
        return ResearchPage(
            title=" ".join(parser.title_parts)[:300] or final_url,
            url=final_url,
            retrieved_at=datetime.now(UTC).isoformat(timespec="seconds"),
            content=content,
        )

    @classmethod
    def _redirect_target(cls, current_url: str, location: str) -> str:
        target = urllib.parse.urljoin(current_url, location)
        if not cls._is_public_url(target):
            raise ResearchError("Redirect target is not a public HTTP(S) URL")
        return target

    def research(self, query: str, limit: int = 5) -> tuple[list[SearchResult], list[ResearchPage]]:
        results = self.search(query, limit)
        pages: list[ResearchPage] = []
        for result in results[:3]:
            try:
                pages.append(self.fetch(result.url))
            except ResearchError:
                continue
        return results, pages

    @staticmethod
    def _is_public_url(url: str) -> bool:
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return False
        hostname = parsed.hostname.casefold().rstrip(".")
        if hostname in {"localhost", "localhost.localdomain"} or hostname.endswith(".localhost"):
            return False
        if parsed.username or parsed.password:
            return False
        try:
            address = ipaddress.ip_address(hostname)
        except ValueError:
            return True
        return address.is_global

    @staticmethod
    def _require_public_dns(url: str) -> None:
        host = urlsplit(url).hostname
        if not host:
            raise ResearchError("URL has no hostname")
        try:
            addresses = {ipaddress.ip_address(item[4][0]) for item in socket.getaddrinfo(host, None)}
        except OSError as exc:
            raise ResearchError("Page host could not be resolved") from exc
        if not addresses or any(not address.is_global for address in addresses):
            raise ResearchError("Page host resolved to a non-public address")


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def search_result_dict(item: SearchResult) -> dict[str, str]:
    return asdict(item)
