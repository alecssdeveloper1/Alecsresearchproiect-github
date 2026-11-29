"""Read-only GitHub REST client.

Security rules this module enforces:
- Only https://api.github.com is ever contacted, and redirects are not
  followed, so the token can never be sent to another host.
- Nothing is cloned, downloaded or executed: we read JSON metadata and the
  README as text, nothing else. Release *assets* are never fetched.
- Response bodies are size-capped so a hostile README cannot exhaust memory.
- Repository names are validated before they are put into a URL path.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from datetime import date
from typing import Iterator, Optional

import httpx

API_BASE = "https://api.github.com"
MAX_README_BYTES = 200_000
MAX_JSON_BYTES = 5_000_000
_FULL_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")


class GitHubError(RuntimeError):
    pass


@dataclass(frozen=True)
class Repo:
    full_name: str
    description: str
    language: str
    stars: int
    forks: int
    open_issues: int
    topics: tuple
    created_at: str
    pushed_at: str
    license: str
    archived: bool

    @property
    def url(self) -> str:
        # Built from the validated name instead of trusting html_url.
        return f"https://github.com/{self.full_name}"

    @classmethod
    def from_api(cls, item: dict) -> "Repo":
        full_name = str(item.get("full_name", ""))
        validate_full_name(full_name)
        lic = item.get("license") or {}
        return cls(
            full_name=full_name,
            description=str(item.get("description") or ""),
            language=str(item.get("language") or ""),
            stars=int(item.get("stargazers_count") or 0),
            forks=int(item.get("forks_count") or 0),
            open_issues=int(item.get("open_issues_count") or 0),
            topics=tuple(str(t) for t in (item.get("topics") or [])),
            created_at=str(item.get("created_at") or "")[:10],
            pushed_at=str(item.get("pushed_at") or "")[:10],
            license=str(lic.get("spdx_id") or ""),
            archived=bool(item.get("archived")),
        )


def validate_full_name(full_name: str) -> str:
    if not _FULL_NAME_RE.match(full_name) or ".." in full_name:
        raise GitHubError(f"refusing suspicious repository name: {full_name!r}")
    return full_name


class GitHubClient:
    def __init__(self, token: Optional[str] = None, *, transport=None, sleep=time.sleep):
        token = token if token is not None else os.environ.get("GITHUB_TOKEN")
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "ghscout",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self.authenticated = bool(token)
        # Search API: 30 req/min with a token, 10 without.
        self.search_interval = 2.1 if token else 6.5
        self._sleep = sleep
        self._last_search = 0.0
        self._http = httpx.Client(
            base_url=API_BASE,
            headers=headers,
            timeout=httpx.Timeout(20.0),
            follow_redirects=False,
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # -- low level ---------------------------------------------------------

    def _request(self, path: str, *, params=None, accept=None, max_bytes=MAX_JSON_BYTES,
                 retries: int = 3) -> Optional[bytes]:
        """GET ``path``; returns the (size-capped) body, or None on 404."""
        headers = {"Accept": accept} if accept else None
        for attempt in range(retries + 1):
            try:
                with self._http.stream("GET", path, params=params, headers=headers) as resp:
                    body = _read_capped(resp, max_bytes)
            except httpx.TransportError as exc:
                if attempt == retries:
                    raise GitHubError(f"network error on {path}: {exc}") from exc
                self._sleep(2 ** attempt)
                continue

            if resp.status_code == 200:
                return body
            if resp.status_code == 404:
                return None
            if resp.status_code in (403, 429):
                wait = _rate_limit_wait(resp.headers)
                if wait is not None and attempt < retries:
                    if wait > 300:
                        raise GitHubError(
                            f"rate limit exhausted, resets in {int(wait)}s; set GITHUB_TOKEN"
                        )
                    self._sleep(wait)
                    continue
                raise GitHubError(f"GitHub refused {path}: HTTP {resp.status_code}")
            if 500 <= resp.status_code < 600 and attempt < retries:
                self._sleep(2 ** attempt)
                continue
            if 300 <= resp.status_code < 400:
                raise GitHubError(f"unexpected redirect on {path}; not following it")
            raise GitHubError(f"GitHub error on {path}: HTTP {resp.status_code}")
        raise GitHubError(f"giving up on {path}")

    # -- endpoints ---------------------------------------------------------

    def search_repos(self, created_since: date, *, min_stars: int = 20,
                     max_results: int = 500) -> Iterator[Repo]:
        """Most-starred non-fork repos created on or after ``created_since``.

        The Search API returns at most 1000 results per query.
        """
        query = f"created:>={created_since.isoformat()} fork:false stars:>={int(min_stars)}"
        per_page = 100
        pages = min(10, -(-max_results // per_page))
        yielded = 0
        for page in range(1, pages + 1):
            self._throttle_search()
            body = self._request(
                "/search/repositories",
                params={"q": query, "sort": "stars", "order": "desc",
                        "per_page": per_page, "page": page},
            )
            data = _json(body, "/search/repositories") if body else {}
            items = data.get("items") if isinstance(data, dict) else None
            items = items or []
            for item in items:
                try:
                    repo = Repo.from_api(item)
                except GitHubError:
                    continue
                yield repo
                yielded += 1
                if yielded >= max_results:
                    return
            if len(items) < per_page:
                return

    def readme(self, full_name: str) -> Optional[str]:
        validate_full_name(full_name)
        body = self._request(
            f"/repos/{full_name}/readme",
            accept="application/vnd.github.raw+json",
            max_bytes=MAX_README_BYTES,
        )
        if body is None:
            return None
        return body.decode("utf-8", errors="replace")

    def release_count(self, full_name: str) -> int:
        """Number of published releases (capped at 10). Metadata only."""
        validate_full_name(full_name)
        body = self._request(f"/repos/{full_name}/releases", params={"per_page": 10})
        if body is None:
            return 0
        data = _json(body, f"/repos/{full_name}/releases")
        return len(data) if isinstance(data, list) else 0

    def _throttle_search(self) -> None:
        elapsed = time.monotonic() - self._last_search
        if self._last_search and elapsed < self.search_interval:
            self._sleep(self.search_interval - elapsed)
        self._last_search = time.monotonic()


def _json(body: bytes, path: str):
    """Parse a response body; a broken or cut-off body becomes a GitHubError."""
    try:
        return json.loads(body)
    except ValueError as exc:  # JSONDecodeError and UnicodeDecodeError
        raise GitHubError(f"unreadable response from {path}") from exc


def _read_capped(resp: httpx.Response, max_bytes: int) -> bytes:
    chunks = []
    total = 0
    for chunk in resp.iter_bytes():
        total += len(chunk)
        if total > max_bytes:
            chunks.append(chunk[: max_bytes - (total - len(chunk))])
            break
        chunks.append(chunk)
    return b"".join(chunks)


def _rate_limit_wait(headers: httpx.Headers) -> Optional[float]:
    """Seconds to wait before retrying, or None if this is not a rate limit."""
    retry_after = headers.get("retry-after")
    if retry_after and retry_after.isdigit():
        return float(retry_after)
    if headers.get("x-ratelimit-remaining") == "0":
        reset = headers.get("x-ratelimit-reset")
        if reset and reset.isdigit():
            return max(1.0, float(reset) - time.time() + 1)
    return None
