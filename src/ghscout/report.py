"""Markdown digest. Every untrusted string goes through ``safe_inline``."""

from __future__ import annotations

from datetime import date

from .sanitize import safe_inline

_COMPLEXITY = {"low": "низкая", "medium": "средняя", "high": "высокая"}
_CONF = {"low": "низкая", "medium": "средняя", "high": "высокая"}


def render(items: list, counts: dict, *, top: int = 15) -> str:
    """``items`` is a list of (Repo, Triage)."""
    items = sorted(items, key=lambda it: (int(it[1].resume_value), it[0].stars), reverse=True)
    total = sum(counts.values())
    lines = [
        f"# ghscout: дайджест за {date.today().isoformat()}",
        "",
        f"Просмотрено репозиториев: **{total}**. "
        f"Спам и вредоносы: {counts.get('spam', 0)}, "
        f"подозрительная популярность: {counts.get('suspicious', 0)}, "
        f"серая зона или не код: {counts.get('grey', 0)}, "
        f"прошли фильтр: {counts.get('ok', 0)}, оценено LLM: {len(items)}.",
        "",
        "> Ничего из этого не скачивай и не запускай вслепую: ссылки ведут на GitHub, "
        "а проверять оригинал лучше в отдельной VM или контейнере.",
        "",
    ]
    for i, (repo, t) in enumerate(items[:top], 1):
        flags = list(t.red_flags)
        if t.injection_suspected:
            flags.insert(0, "в README найдены инструкции для ИИ (prompt injection)")
        lines += [
            f"## {i}. {safe_inline(repo.full_name, 120)} · ценность {t.resume_value}/5",
            "",
            f"<{repo.url}> · {repo.stars}★ / {repo.forks} форков · "
            f"{safe_inline(repo.language or '—', 40)} · сложность "
            f"{_COMPLEXITY[t.complexity]} · уверенность {_CONF[t.confidence]}",
            "",
            f"- **Что делает:** {safe_inline(t.what_it_does)}",
            f"- **Боль:** {safe_inline(t.pain)}",
            f"- **Для кого:** {safe_inline(t.audience)}",
            f"- **Архитектура:** {safe_inline(t.architecture, 500)}",
            f"- **Стек:** {safe_inline(', '.join(t.stack), 200) or '—'}",
            f"- **Как проверить оригинал:** {safe_inline(t.how_to_verify)}",
        ]
        if t.differentiation_ideas:
            lines.append("- **Как сделать по-своему:**")
            lines += [f"  - {safe_inline(x, 200)}" for x in t.differentiation_ideas]
        if flags:
            lines.append("- **⚠ Риски:**")
            lines += [f"  - {safe_inline(x, 200)}" for x in flags]
        lines.append("")
    return "\n".join(lines)
