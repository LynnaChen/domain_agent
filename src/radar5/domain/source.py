"""Radar source contracts and public-network admission, relocated from demo_4."""
import hashlib
import ipaddress
import json
import re
import socket
from datetime import datetime, timezone
from dataclasses import dataclass
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
import httpx
from pydantic import AwareDatetime, Field
from radar5.domain.contracts import StrictModel

def canonical_url(url: str) -> str:
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query) if not k.lower().startswith('utm_') and k.lower() not in {'fbclid', 'gclid'}]
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip('/'), urlencode(sorted(query)), ''))


def public_destination(url: str) -> tuple[str, str]:
    """校验并锁定公网IP；重定向逐跳重新校验，防止访问内网。"""
    parsed = urlsplit(url)
    if parsed.scheme not in {'https', 'http'} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError('只允许无凭据的公开HTTP/HTTPS网址')
    port = parsed.port or (443 if parsed.scheme == 'https' else 80)
    if port not in {80, 443}:
        raise ValueError('只允许标准网页端口')
    addresses = socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError('拒绝本机、内网或其他非公网地址')
    return str(httpx.URL(url).copy_with(host=addresses[0][4][0])), parsed.hostname


class SourceDocument(StrictModel):
    source_id: str
    title: str
    url: str
    text: str = Field(min_length=1)
    origin: Literal["CURRENT", "DATABASE", "WEB", "BUSINESS_POLICY", "DECISION_POLICY"]
    published_at: AwareDatetime | None = None
    updated_at: AwareDatetime | None = None
    observed_at: AwareDatetime | None = None
    is_excerpt: bool = False


def paragraphs(text: str) -> list[dict]:
    blocks = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    if len(blocks) <= 1:
        blocks = [p.strip() for p in text.splitlines() if p.strip()]
    return [{"paragraph_id": f"P{i:03d}", "text": p} for i, p in enumerate(blocks, 1)]


def safe_public_url(url: str) -> str:
    """Syntax/IP check without DNS. Actual reader also checks every DNS/redirect hop."""
    import ipaddress
    from urllib.parse import urlsplit
    parsed = urlsplit(url)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username
            or parsed.password or parsed.port not in {None, 80, 443}):
        raise ValueError("Only public HTTP(S) page URLs without credentials are permitted")
    if parsed.hostname.lower() == "localhost" or parsed.hostname.lower().endswith(".localhost"):
        raise ValueError("Local destinations are not permitted")
    try:
        address = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        raise ValueError("Non-public IP addresses are not permitted")
    return canonical_url(url)


@dataclass(frozen=True)
class SearchResult:
    items: list[dict]
    request_id: str | None = None
    credits: float | None = None


class TavilySearch:
    def __init__(self, api_key: str, *, max_results: int = 5, client: httpx.Client | None = None):
        self._api_key = api_key
        self.max_results = max_results
        self._client = client

    def search(self, query: str, cutoff: datetime, timeout: float) -> SearchResult:
        if not self._api_key:
            raise ValueError("TAVILY_API_KEY is missing")
        payload = {"query": query, "topic": "general", "search_depth": "basic",
                   "max_results": self.max_results, "auto_parameters": False,
                   "include_answer": False, "include_raw_content": False, "include_usage": True,
                   "end_date": cutoff.date().isoformat()}
        owned = self._client is None
        client = self._client or httpx.Client(trust_env=False, follow_redirects=False)
        try:
            response = client.post("https://api.tavily.com/search", json=payload,
                                   headers={"Authorization": "Bearer " + self._api_key}, timeout=timeout)
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict) or not isinstance(data.get("results"), list):
                raise ValueError("Malformed Tavily response")
            items, seen = [], set()
            for row in data["results"]:
                if not isinstance(row, dict):
                    continue
                try:
                    url = safe_public_url(row.get("url", ""))
                except (ValueError, TypeError):
                    continue
                if url in seen:
                    continue
                seen.add(url)
                items.append({"url": url, "title": str(row.get("title") or "")[:500],
                              "snippet": str(row.get("content") or "")[:1500],
                              "published_date_hint": str(row.get("published_date") or "")[:100]})
                if len(items) == self.max_results:
                    break
            credits = (data.get("usage") or {}).get("credits")
            if isinstance(credits, bool) or not isinstance(credits, (int, float)) or credits < 0:
                credits = None
            return SearchResult(items, data.get("request_id"), credits)
        finally:
            if owned:
                client.close()



def read_public(url, timeout=15):
    """Read public HTML or a bounded PDF; pin each hop to the verified destination."""
    from bs4 import BeautifulSoup
    from io import BytesIO
    from time import monotonic
    from pypdf import PdfReader
    deadline = monotonic() + timeout
    with httpx.Client(trust_env=False, follow_redirects=False) as client:
        for _ in range(5):
            destination, host = public_destination(safe_public_url(url))
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError("SOURCE_TIMEOUT")
            with client.stream("GET", destination, timeout=remaining, headers={
                    "Host": urlsplit(url).netloc, "User-Agent": "TechnologyRadar/1.0"},
                    extensions={"sni_hostname": host}) as response:
                if response.is_redirect:
                    url = urljoin(url, response.headers["location"])
                    continue
                response.raise_for_status()
                body = bytearray()
                for chunk in response.iter_bytes(65536):
                    body.extend(chunk)
                    if len(body) > 8_000_000 or monotonic() > deadline:
                        raise ValueError("SOURCE_READ_LIMIT")
                media = response.headers.get("content-type", "").lower()
                date = None
                if body[:5] == b"%PDF-":
                    pdf = PdfReader(BytesIO(body))
                    if pdf.is_encrypted or len(pdf.pages) > 150:
                        raise ValueError("PDF_UNREADABLE")
                    text = "\n\n".join(page.extract_text() or "" for page in pdf.pages)
                    title = str((pdf.metadata or {}).get("/Title") or url)
                elif "html" in media:
                    soup = BeautifulSoup(bytes(body), "html.parser")
                    stamp = soup.find("meta", property="article:published_time")
                    if stamp and stamp.get("content"):
                        try:
                            date = datetime.fromisoformat(stamp["content"])
                            if date.tzinfo is None:
                                date = None
                        except ValueError:
                            pass
                    title = soup.title.get_text(strip=True) if soup.title else url
                    for tag in soup.select("script,style,nav,footer"):
                        tag.decompose()
                    content = soup.find("article") or soup.find("main") or soup
                    text = content.get_text("\n", strip=True)
                else:
                    raise ValueError("UNSUPPORTED_SOURCE_FORMAT")
                if not text.strip() or len(text) > 600000:
                    raise ValueError("UNREADABLE_SOURCE")
                return SourceDocument(source_id=url, title=title, text=text, url=url, origin="WEB",
                                      published_at=date, observed_at=datetime.now(timezone.utc))
    raise ValueError("REDIRECT_LIMIT")
