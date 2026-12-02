"""Command line: fetch → filter → triage → report, plus labeling and eval."""

from __future__ import annotations

import argparse
import csv
import os
import random
import sys
from datetime import date, timedelta

from .github import GitHubClient, GitHubError
from .sanitize import clean_readme, safe_line
from .spam import classify_all, summarize
from .store import Store
from .llm import DEFAULTS, LLMError, Usage, detect_provider, make_llm

LABELS = ("junk", "grey", "ok")
# Only these may come from .env. Anything else (base URLs, proxies, Python
# settings) could redirect API keys or change behavior, so it is ignored.
ENV_KEYS = frozenset({
    "GITHUB_TOKEN", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "XAI_API_KEY",
    "DEEPSEEK_API_KEY",
})


def cmd_fetch(args, store: Store) -> None:
    since = date.today() - timedelta(days=args.days)
    with GitHubClient() as gh:
        if not gh.authenticated:
            print("note: no GITHUB_TOKEN, using the slow anonymous rate limit", file=sys.stderr)
        repos = []
        try:
            for repo in gh.search_repos(since, min_stars=args.min_stars, max_results=args.max):
                repos.append(repo)
        except GitHubError as exc:
            # Keep what was fetched; a later run picks up the rest.
            print(f"warning: search stopped early ({exc}); keeping {len(repos)} repos",
                  file=sys.stderr)
    verdicts = classify_all(repos)
    for repo, verdict in verdicts:
        store.upsert_repo(repo, verdict)
    store.commit()
    counts = summarize(verdicts)
    print(f"fetched {len(repos)} repos created since {since}: " +
          ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))


def _llm(args, stage: str):
    """Build the LLM for a stage; None (with a message) when that is impossible."""
    model = args.screen_model if stage == "screen" else args.model
    model = model or DEFAULTS[args.provider][0 if stage == "screen" else 1]
    try:
        return make_llm(args.provider, model)
    except LLMError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return None


def cmd_triage(args, store: Store) -> None:
    todo = store.untriaged(args.limit, args.min_score)
    if not todo:
        print("nothing to triage: run `ghscout fetch` (and `ghscout screen`) first")
        return
    source = (f"prescreen score >= {args.min_score}" if store.has_prescreen()
              else "most stars (no prescreen yet)")
    llm = _llm(args, "triage")
    if llm is None:
        return
    print(f"triaging {len(todo)} repos by {source} with {llm.provider}/{llm.model} "
          f"(max {args.limit} LLM calls)")
    from .triage import triage_repo

    ok = failed = 0
    total = Usage()
    with GitHubClient() as gh:
        for repo in todo:
            try:
                raw = gh.readme(repo.full_name) or ""
                releases = gh.release_count(repo.full_name)
            except GitHubError as exc:
                print(f"  skip {repo.full_name}: {exc}", file=sys.stderr)
                continue
            readme, truncated, hidden = clean_readme(raw)
            try:
                result, usage = triage_repo(llm, repo, readme, releases=releases,
                                            readme_truncated=truncated, hidden_chars=hidden,
                                            lang=args.lang)
            except LLMError as exc:
                print(f"  fail {repo.full_name}: {exc}", file=sys.stderr)
                failed += 1
                if exc.fatal:
                    break  # bad key or rate limit: stop instead of burning through the list
                store.save_triage(repo.full_name, llm.model, None, str(exc))
                continue
            store.save_triage(repo.full_name, llm.model, result)
            total = total + usage
            ok += 1
            flag = "  ⚠ injection" if result.injection_suspected else ""
            print(f"  {result.resume_value}/5  {repo.full_name}{flag}")
    print(f"done: {ok} triaged, {failed} failed; {_cost(total, llm.model)}")


def cmd_report(args, store: Store) -> None:
    from .report import render

    text = render(list(store.triaged()), store.counts(), top=args.top, lang=args.lang)
    if args.out == "-":
        print(text)
    else:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"wrote {args.out}")


def cmd_screen(args, store: Store) -> None:
    from .prescreen import screen_batch

    todo = store.unscreened()
    if not todo:
        print("nothing to screen: run `ghscout fetch` first")
        return
    batches = [todo[i:i + args.batch] for i in range(0, len(todo), args.batch)]
    batches = batches[: args.max_batches]
    llm = _llm(args, "screen")
    if llm is None:
        return
    print(f"screening {sum(map(len, batches))} repos in {len(batches)} batch(es) "
          f"with {llm.provider}/{llm.model}")
    total = Usage()
    for n, batch in enumerate(batches, 1):
        try:
            result = screen_batch(llm, batch)
        except LLMError as exc:
            print(f"  batch {n} failed: {exc}", file=sys.stderr)
            if exc.fatal:
                break
            continue
        store.save_prescreen(result.scores, llm.model)
        total = total + result.usage
        note = f", {result.missing} unscored" if result.missing else ""
        print(f"  batch {n}: {len(result.scores)} scored{note}")
    counts = store.prescreen_counts()
    if counts:
        print("scores: " + ", ".join(f"{k}={counts[k]}" for k in sorted(counts, reverse=True)))
    print(_cost(total, llm.model))


def _cost(u: Usage, model: str = "") -> str:
    from .llm import PRICES

    tokens = f"{u.input_tokens:,} input + {u.output_tokens:,} output tokens"
    if model and model not in PRICES:
        return f"{tokens} (no price on file for {model})"
    return f"{tokens}, about ${u.cost_usd:.3f}"


def cmd_run(args, store: Store) -> None:
    cmd_fetch(args, store)
    cmd_screen(args, store)
    cmd_triage(args, store)
    cmd_report(args, store)


def cmd_label(args, store: Store) -> None:
    """Hand-label a random sample, to measure the spam filter honestly."""
    repos = [r for r, _ in store.all_repos()]
    done = _read_labels(args.out) if os.path.exists(args.out) else {}
    pool = [r for r in repos if r.full_name not in done]
    random.Random(args.seed).shuffle(pool)
    pool = pool[: max(0, args.sample - len(done))]
    print(f"{len(done)} already labeled; {len(pool)} to go. "
          "Answer j = junk/spam, g = grey zone, o = ok, s = skip, q = quit.")
    with open(args.out, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if not done:
            w.writerow(["full_name", "label"])
        for i, r in enumerate(pool, 1):
            print(f"\n[{i}/{len(pool)}] {r.full_name}  {r.stars}★ / {r.forks} forks  "
                  f"{safe_line(r.language or '-', 30)}")
            print(f"    {safe_line(r.description, 200)}")
            try:
                ans = input("    label [j/g/o/s/q]: ").strip().lower()[:1]
            except EOFError:  # Ctrl-D or end of piped input: same as quit
                print()
                break
            if ans == "q":
                break
            label = {"j": "junk", "g": "grey", "o": "ok"}.get(ans)
            if label:
                w.writerow([r.full_name, label])
                f.flush()


def cmd_eval_spam(args, store: Store) -> None:
    labels = _read_labels(args.labels)
    predicted = {r.full_name: v.category for r, v in store.all_repos()}
    pairs = [(labels[n], _to_label(predicted[n])) for n in labels if n in predicted]
    if not pairs:
        print("no labeled repos found in the database")
        return
    tp = sum(1 for g, p in pairs if g == "junk" and p == "junk")
    fp = sum(1 for g, p in pairs if g != "junk" and p == "junk")
    fn = sum(1 for g, p in pairs if g == "junk" and p != "junk")
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    print(f"labeled repos: {len(pairs)}")
    print(f"junk detection: precision {precision:.2f}, recall {recall:.2f} "
          f"(tp={tp}, fp={fp}, fn={fn})")
    print("\nconfusion matrix (rows = your label, columns = filter):")
    print("        " + "".join(f"{p:>7}" for p in LABELS))
    for g in LABELS:
        print(f"{g:>7} " + "".join(
            f"{sum(1 for a, b in pairs if a == g and b == p):>7}" for p in LABELS))


def _to_label(category: str) -> str:
    return {"spam": "junk", "suspicious": "junk"}.get(category, category)


def _read_labels(path: str) -> dict:
    with open(path, newline="", encoding="utf-8") as f:
        return {row["full_name"]: row["label"] for row in csv.DictReader(f)
                if row.get("label") in LABELS}


def positive_int(text: str) -> int:
    """argparse type: an integer >= 1 (limits are cost caps; 0 or less is a mistake)."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}")
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, got {value}")
    return value


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ghscout", description=__doc__)
    p.add_argument("--db", default="ghscout.db", help="SQLite file (default: ghscout.db)")
    p.add_argument("--provider", choices=["auto", "claude", "gemini", "grok", "deepseek"],
                   default="auto",
                   help="LLM provider; auto picks the one whose key is set")
    p.add_argument("--lang", choices=["en", "ro"], default="en",
                   help="output language for triage/report text")
    sub = p.add_subparsers(dest="command", required=True)

    def add_fetch(sp):
        sp.add_argument("--days", type=positive_int, default=30, help="look back this many days")
        sp.add_argument("--min-stars", type=positive_int, default=20)
        sp.add_argument("--max", type=positive_int, default=500, help="max repos to fetch (<=1000)")

    def add_screen(sp):
        sp.add_argument("--screen-model", default=None,
                        help="default: haiku / gemini-flash-lite / grok-fast / deepseek-flash")
        sp.add_argument("--batch", type=positive_int, default=100, help="repos per request")
        sp.add_argument("--max-batches", type=positive_int, default=10, help="cost cap")

    def add_triage(sp):
        sp.add_argument("--limit", type=positive_int, default=20, help="max LLM calls (cost cap)")
        sp.add_argument("--model", default=None,
                        help="default: sonnet / gemini-flash-lite / grok-fast / deepseek-flash")
        sp.add_argument("--min-score", type=int, choices=range(1, 6), default=4,
                        help="only triage repos the prescreen scored at least this")

    def add_report(sp):
        sp.add_argument("--out", default="digest.md", help="output file, or - for stdout")
        sp.add_argument("--top", type=positive_int, default=15)

    sp = sub.add_parser("fetch", help="search GitHub and filter spam")
    add_fetch(sp)
    sp.set_defaults(func=cmd_fetch)
    sp = sub.add_parser("screen", help="stage 1: cheap batch scoring from one-line metadata")
    add_screen(sp)
    sp.set_defaults(func=cmd_screen)
    sp = sub.add_parser("triage", help="stage 2: read the README of the best candidates")
    add_triage(sp)
    sp.set_defaults(func=cmd_triage)
    sp = sub.add_parser("report", help="write the Markdown digest")
    add_report(sp)
    sp.set_defaults(func=cmd_report)
    sp = sub.add_parser("run", help="fetch + screen + triage + report")
    add_fetch(sp)
    add_screen(sp)
    add_triage(sp)
    add_report(sp)
    sp.set_defaults(func=cmd_run)
    sp = sub.add_parser("label", help="hand-label a sample for evaluation")
    sp.add_argument("--sample", type=positive_int, default=100)
    sp.add_argument("--seed", type=int, default=42)
    sp.add_argument("--out", default="labels.csv")
    sp.set_defaults(func=cmd_label)
    sp = sub.add_parser("eval-spam", help="measure the spam filter against your labels")
    sp.add_argument("labels", nargs="?", default="labels.csv")
    sp.set_defaults(func=cmd_eval_spam)
    return p


def load_env_file(path: str = ".env") -> None:
    """Read KEY=VALUE lines from .env without overriding the real environment.

    Only the API keys in ENV_KEYS are read. On Unix, refuses a file other users
    can read so keys do not sit world-readable. Windows uses ACLs, not Unix
    mode bits, so the mode check is skipped there.
    """
    if not os.path.isfile(path):
        return
    if os.name != "nt" and os.stat(path).st_mode & 0o077:
        print(f"warning: {path} is readable by other users; run: chmod 600 {path}",
              file=sys.stderr)
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key, value = key.strip(), value.strip().strip('"').strip("'")
            if key not in ENV_KEYS:
                print(f"warning: ignoring {key} in {path}: only API keys are read there",
                      file=sys.stderr)
                continue
            if value and not os.environ.get(key):
                os.environ[key] = value


def main(argv=None) -> int:
    load_env_file()
    args = build_parser().parse_args(argv)
    if args.provider == "auto":
        args.provider = detect_provider()
    if getattr(args, "max", 0) > 1000:
        args.max = 1000
    if hasattr(args, "batch"):
        args.batch = max(1, min(args.batch, 200))
    store = Store(args.db)
    try:
        args.func(args, store)
    except GitHubError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
