"""Markdown digest. Every untrusted string goes through ``safe_inline``."""

from __future__ import annotations

from datetime import date

from .sanitize import safe_inline

_LABELS = {
    "en": {
        "title": "ghscout: digest for",
        "seen": "Repositories seen",
        "spam": "Spam and malware",
        "suspicious": "Suspicious popularity",
        "grey": "Grey zone or non-code",
        "ok": "Passed filter",
        "triaged": "LLM-triaged",
        "warning": "Do not download or run anything blindly; links point to GitHub.",
        "warning2": "Verify in an isolated VM or container first.",
        "value": "value",
        "forks": "forks",
        "complexity": "complexity",
        "confidence": "confidence",
        "what": "What it does",
        "pain": "Pain",
        "audience": "Audience",
        "arch": "Architecture",
        "stack": "Stack",
        "verify": "How to verify original",
        "differentiate": "How to rebuild differently",
        "risks": "Risks",
        "injection": "README contains AI-targeted instructions (prompt injection)",
        "complexity_map": {"low": "low", "medium": "medium", "high": "high"},
        "confidence_map": {"low": "low", "medium": "medium", "high": "high"},
    },
    "ro": {
        "title": "ghscout: digest pentru",
        "seen": "Repo-uri analizate",
        "spam": "Spam si malware",
        "suspicious": "Popularitate suspecta",
        "grey": "Zona gri sau non-cod",
        "ok": "Au trecut filtrul",
        "triaged": "Evaluate de LLM",
        "warning": "Nu descarca si nu rula nimic orbeste; linkurile duc spre GitHub.",
        "warning2": "Verifica inainte intr-un VM sau container izolat.",
        "value": "valoare",
        "forks": "forkuri",
        "complexity": "complexitate",
        "confidence": "incredere",
        "what": "Ce face",
        "pain": "Problema rezolvata",
        "audience": "Pentru cine",
        "arch": "Arhitectura",
        "stack": "Stack",
        "verify": "Cum verifici originalul",
        "differentiate": "Cum il reconstruiesti diferit",
        "risks": "Riscuri",
        "injection": "README contine instructiuni pentru AI (prompt injection)",
        "complexity_map": {"low": "redusa", "medium": "medie", "high": "ridicata"},
        "confidence_map": {"low": "scazuta", "medium": "medie", "high": "ridicata"},
    },
}


def render(items: list, counts: dict, *, top: int = 15, lang: str = "en") -> str:
    """``items`` is a list of (Repo, Triage)."""
    labels = _LABELS.get(lang, _LABELS["en"])
    items = sorted(items, key=lambda it: (int(it[1].resume_value), it[0].stars), reverse=True)
    total = sum(counts.values())
    lines = [
        f"# {labels['title']} {date.today().isoformat()}",
        "",
        f"{labels['seen']}: **{total}**. "
        f"{labels['spam']}: {counts.get('spam', 0)}, "
        f"{labels['suspicious']}: {counts.get('suspicious', 0)}, "
        f"{labels['grey']}: {counts.get('grey', 0)}, "
        f"{labels['ok']}: {counts.get('ok', 0)}, {labels['triaged']}: {len(items)}.",
        "",
        f"> {labels['warning']} {labels['warning2']}",
        "",
    ]
    for i, (repo, t) in enumerate(items[:top], 1):
        flags = list(t.red_flags)
        if t.injection_suspected:
            flags.insert(0, labels["injection"])
        lines += [
            f"## {i}. {safe_inline(repo.full_name, 120)} · {labels['value']} {t.resume_value}/5",
            "",
            f"<{repo.url}> · {repo.stars}★ / {repo.forks} {labels['forks']} · "
            f"{safe_inline(repo.language or '—', 40)} · {labels['complexity']} "
            f"{labels['complexity_map'][t.complexity]} · "
            f"{labels['confidence']} {labels['confidence_map'][t.confidence]}",
            "",
            f"- **{labels['what']}:** {safe_inline(t.what_it_does)}",
            f"- **{labels['pain']}:** {safe_inline(t.pain)}",
            f"- **{labels['audience']}:** {safe_inline(t.audience)}",
            f"- **{labels['arch']}:** {safe_inline(t.architecture, 500)}",
            f"- **{labels['stack']}:** {safe_inline(', '.join(t.stack), 200) or '—'}",
            f"- **{labels['verify']}:** {safe_inline(t.how_to_verify)}",
        ]
        if t.differentiation_ideas:
            lines.append(f"- **{labels['differentiate']}:**")
            lines += [f"  - {safe_inline(x, 200)}" for x in t.differentiation_ideas]
        if flags:
            lines.append(f"- **⚠ {labels['risks']}:**")
            lines += [f"  - {safe_inline(x, 200)}" for x in flags]
        lines.append("")
    return "\n".join(lines)
