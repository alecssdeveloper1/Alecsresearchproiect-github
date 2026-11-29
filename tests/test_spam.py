from ghscout.github import Repo
from ghscout.spam import classify, classify_all, find_clusters


def repo(name, desc="", lang="Python", stars=500, forks=40, topics=()):
    return Repo(full_name=name, description=desc, language=lang, stars=stars, forks=forks,
                open_issues=0, topics=tuple(topics), created_at="2026-11-01",
                pushed_at="2026-11-20", license="MIT", archived=False)


# Real examples seen in the November 2026 data.
def test_malware_lure_patterns_are_spam():
    for name, desc in [
        ("ryu61903/rpcs3-pro-patcher-installer", "RPCS3 — RPCS3 Portable & Windows Setup"),
        ("lindawu10389/cs2-cheat", "CS2 Cheat — CS2 Cheats"),
        ("RenNicolas/idm-trial-reset", "IDM Trial Reset"),
        ("sergeijang/windows-11-activator", "Windows 11 Activator"),
        ("young0601/macsploit-executor", "MacSploit Roblox Script Executor"),
    ]:
        assert classify(repo(name, desc)).category == "spam", name


def test_bought_stars_are_suspicious():
    v = classify(repo("peak85-sketch/stardew-valley-mod-manager", "Free mod manager",
                      stars=1413, forks=0))
    assert v.category == "suspicious"


def test_copy_paste_clusters_are_spam():
    repos = [repo(f"user{i}/Gemini-Config-Checker-", "scanner") for i in range(5)]
    repos.append(repo("someone/unique-tool", "a real tool"))
    clusters = find_clusters(repos)
    assert "gemini-config-checker" in clusters
    cats = {r.full_name: v.category for r, v in classify_all(repos)}
    assert cats["user0/Gemini-Config-Checker-"] == "spam"
    assert cats["someone/unique-tool"] == "ok"


def test_game_recompilation_is_grey_not_spam():
    v = classify(repo("valentderah/totk-pc-recomp", "Static recompilation of Zelda to PC"))
    assert v.category == "grey"


def test_lists_and_repos_without_code_are_grey():
    assert classify(repo("x/awesome-gta6", "Curated list of tools")).category == "grey"
    assert classify(repo("x/notes", "Some notes", lang="")).category == "grey"


def test_real_projects_pass():
    for name, desc in [
        ("harshsinghsv/swiftdl", "Fast, resumable download manager with a browser extension."),
        ("AlexSergey/fresher", "Free, open-source macOS disk cleaner made for developers."),
        ("shanselman/gputaskman", "A GPU task manager for Windows, Linux, and WSL"),
    ]:
        assert classify(repo(name, desc)).category == "ok", name
