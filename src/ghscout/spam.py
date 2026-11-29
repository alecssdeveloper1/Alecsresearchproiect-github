"""Cheap, explainable rules that drop junk before any money is spent on an LLM.

Categories:
- ``spam``:       malware lures, cheat/crack bundles, copy-paste clusters
- ``suspicious``: popularity that looks bought (stars without forks, etc.)
- ``grey``:       real projects that are a legal or ethical risk for a resume
                  (console game recompilation, jailbreaks, filter bypasses)
- ``ok``:         everything else
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Iterable

from .github import Repo

# Whole words only, and ambiguous words only in a cheat/crack context, so
# "GPT trainer", "cheat sheet", "task executor" or "AST patcher" stay clean.
_SPAM_TEXT = re.compile(
    r"\bcheats?\b(?![\s-]*sheets?\b)|"
    r"\b(?:game|cheat|mod)[\s-]?trainers?\b|\btrainers?[\s-]*(?:&|and)?[\s-]*mod[\s-]?menus?\b|"
    r"\bmod[\s-]?menus?\b|\baimbot\b|\besp\b|"
    r"\b(?:script|roblox|luau?|exploit)[\s-]?executors?\b|\bexecutor[\s-](?:hub|script)\b|"
    r"\bspoofers?\b|\bhwid\b|"
    r"\b(?:windows|office|kms|win)[\w\s-]{0,12}?activator\b|"
    r"\bcrack(?:ed)?\b|\bkeygen\b|\btrial[\s-]?reset\b|"
    r"\bpro[\s-]patcher\b|\bpatcher[\s-]installer\b|\bdesktop-suite\b|"
    r"portable & windows setup|\bauto[\s-]?farm\b|\broblox script\b|"
    r"\b(?:sniper|volume|bundler|mev|arbitrage)[\s-]bots?\b|\bfree robux\b|"
    r"\bunlock(?:er)? all\b|\bdlc unlocker\b",
    re.I,
)
_GREY_TEXT = re.compile(
    r"recomp|recompil|emulator|\bjailbreak|sandbox escape|0day|privilege escalation|"
    r"bypass|破甲|gta ?vi|switch 2|xbox series|ps5|credential|denial of service|"
    r"nsfw|uncensored|auto[- ]?registration|注册机|凭据|破解|外挂|white-?label vpn",
    re.I,
)
_NOT_CODE = re.compile(r"^awesome[-_]|\bawesome list\b|curated list|roadmap|interview[- ]prep", re.I)


def _norm(name: str) -> str:
    return name.lower().strip("-_.")


@dataclass
class Verdict:
    category: str
    reasons: list = field(default_factory=list)


def classify(repo: Repo, cluster_names: frozenset = frozenset()) -> Verdict:
    name = repo.full_name.split("/", 1)[1]
    text = f"{name} {repo.description} {' '.join(repo.topics)}"
    reasons = []

    m = _SPAM_TEXT.search(text)
    if m:
        reasons.append(f"spam keyword: {m.group(0).lower()}")
    if _norm(name) in cluster_names:
        reasons.append("same repo name published by many accounts")
    if reasons:
        return Verdict("spam", reasons)

    if repo.stars >= 300 and repo.forks <= 1:
        reasons.append(f"{repo.stars} stars but {repo.forks} forks")
    if repo.stars >= 100 and repo.forks > repo.stars:
        reasons.append(f"more forks ({repo.forks}) than stars ({repo.stars})")
    if not repo.language and not repo.description:
        reasons.append("no language and no description")
    if reasons:
        return Verdict("suspicious", reasons)

    m = _GREY_TEXT.search(text)
    if m:
        return Verdict("grey", [f"legal/ethical risk: {m.group(0).lower()}"])
    if _NOT_CODE.search(text) or not repo.language:
        return Verdict("grey", ["not a code project"])
    if repo.archived:
        return Verdict("grey", ["archived"])
    return Verdict("ok", [])


def find_clusters(repos: Iterable[Repo], min_owners: int = 3) -> frozenset:
    """Repo names that at least ``min_owners`` different accounts published.

    Campaigns push the same lure under dozens of throwaway accounts.
    """
    owners = defaultdict(set)
    for r in repos:
        owner, name = r.full_name.split("/", 1)
        owners[_norm(name)].add(owner.lower())
    return frozenset(n for n, o in owners.items() if len(o) >= min_owners)


def classify_all(repos: list) -> list:
    clusters = find_clusters(repos)
    return [(r, classify(r, clusters)) for r in repos]


def summarize(verdicts: list) -> Counter:
    return Counter(v.category for _, v in verdicts)
