import json
from datetime import date

import httpx
import pytest

from ghscout.github import MAX_README_BYTES, GitHubClient, GitHubError, validate_full_name


def client(handler, token="secret-token"):
    return GitHubClient(token=token, transport=httpx.MockTransport(handler), sleep=lambda s: None)


def test_redirects_are_not_followed_so_the_token_stays_on_github():
    seen = []

    def handler(request):
        seen.append(request.url.host)
        return httpx.Response(302, headers={"location": "https://evil.example/steal"})

    with client(handler) as gh, pytest.raises(GitHubError, match="redirect"):
        gh.readme("owner/repo")
    assert seen == ["api.github.com"]


def test_token_is_sent_only_as_a_header_to_api_github_com():
    def handler(request):
        assert request.url.host == "api.github.com"
        assert request.headers["authorization"] == "Bearer secret-token"
        assert "secret-token" not in str(request.url)
        return httpx.Response(200, content=b"# readme")

    with client(handler) as gh:
        assert gh.readme("owner/repo") == "# readme"


def test_readme_size_is_capped():
    def handler(request):
        return httpx.Response(200, content=b"x" * (MAX_README_BYTES * 3))

    with client(handler) as gh:
        assert len(gh.readme("owner/repo")) == MAX_README_BYTES


def test_missing_readme_returns_none():
    with client(lambda r: httpx.Response(404)) as gh:
        assert gh.readme("owner/repo") is None


@pytest.mark.parametrize("name", ["../etc", "owner/../x", "a/b/c", "owner/repo?x=1", "", "owner/"])
def test_suspicious_repo_names_are_rejected(name):
    with pytest.raises(GitHubError):
        validate_full_name(name)


def test_rate_limit_waits_then_retries():
    calls = []
    slept = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(403, headers={"retry-after": "7"})
        return httpx.Response(200, content=b"[]")

    gh = GitHubClient(token="t", transport=httpx.MockTransport(handler), sleep=slept.append)
    assert gh.release_count("owner/repo") == 0
    assert slept == [7.0]


def test_search_parses_items_and_skips_bad_names():
    page = {"items": [
        {"full_name": "good/repo", "stargazers_count": 10, "forks_count": 2,
         "description": "d", "language": "Go", "created_at": "2026-11-01T00:00:00Z"},
        {"full_name": "../bad", "stargazers_count": 99},
    ]}

    def handler(request):
        assert "fork:false" in request.url.params["q"]
        return httpx.Response(200, content=json.dumps(page).encode())

    with client(handler) as gh:
        repos = list(gh.search_repos(date(2026, 11, 1), max_results=50))
    assert [r.full_name for r in repos] == ["good/repo"]
    assert repos[0].url == "https://github.com/good/repo"
