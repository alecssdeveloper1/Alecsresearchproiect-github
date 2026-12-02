# Alecsresearchproiect github

[![ci](https://github.com/alecssdeveloper1/Alecsresearchproiect-github/actions/workflows/ci.yml/badge.svg)](https://github.com/alecssdeveloper1/Alecsresearchproiect-github/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Provider](https://img.shields.io/badge/LLM-Claude%2FGemini%2FGrok-7B61FF)](#)
[![License](https://img.shields.io/badge/License-MIT-22C55E)](./LICENSE)
[![GitHub stars](https://img.shields.io/github/stars/alecssdeveloper1/Alecsresearchproiect-github?style=social)](https://github.com/alecssdeveloper1/Alecsresearchproiect-github)

![typing](https://readme-typing-svg.herokuapp.com?font=Fira+Code&duration=2800&pause=600&color=7B61FF&width=900&lines=Discover+real+GitHub+ideas%2C+skip+spam;Score+projects+with+Claude%2C+Gemini%2C+or+Grok;Build+a+clean+digest+for+your+next+pet+project)

[![Security](https://img.shields.io/badge/Security-Prompt%20Injection%20Defense-F43F5E?style=for-the-badge)](#security)
[![Cost Control](https://img.shields.io/badge/Cost-Control%20Built%20In-0EA5E9?style=for-the-badge)](#usage)
[![Output](https://img.shields.io/badge/Output-SQLite%20%2B%20Markdown-22C55E?style=for-the-badge)](#usage)
[![Language](https://img.shields.io/badge/Language-EN%20%7C%20RO-F59E0B?style=for-the-badge)](#usage)

---

## English

`ghscout` helps you find high-signal GitHub projects and filter out spam, fake popularity, and low-value noise.

### How It Works

```text
GitHub Search API             500 repos
  -> rule filter              ~340 (free)
  -> stage 1 (cheap LLM)      ~20
  -> stage 2 (deep LLM)       final digest
  -> SQLite + Markdown report
```

Models never receive tools. They return JSON constrained by schema, then output is validated again in code.

### Security

- No cloning or executing unknown code
- No release downloads
- Reads only metadata + README text
- Strong prompt-injection defenses
- Output escaping to avoid markdown/terminal tricks
- Cost guards (`--limit`, `--max-batches`)

### Install

Python 3.9+

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev,gemini]"
cp .env.example .env && chmod 600 .env
```

Supported keys in `.env`:
- `GITHUB_TOKEN`
- `ANTHROPIC_API_KEY`
- `GEMINI_API_KEY`
- `GOOGLE_API_KEY`
- `XAI_API_KEY`
- `DEEPSEEK_API_KEY` (recommended: cheapest / recomandat: cel mai ieftin)

### Usage

```bash
.venv/bin/ghscout fetch --days 30 --min-stars 50 --max 500
.venv/bin/ghscout screen
.venv/bin/ghscout triage --min-score 4 --limit 20
.venv/bin/ghscout report --out digest.md
.venv/bin/ghscout run
```

Provider examples:

```bash
.venv/bin/ghscout --provider grok screen
.venv/bin/ghscout --provider grok triage --limit 20
.venv/bin/ghscout --provider deepseek run
```

Language examples:

```bash
.venv/bin/ghscout --lang en report --out digest-en.md
.venv/bin/ghscout --lang ro report --out digest-ro.md
```

### GitHub Automation (Daily + Telegram/Email)

Workflow file: `.github/workflows/digest.yml`

- Runs every morning via GitHub Actions (multiple cron slots ~07:00–10:00 RO) + manual **Actions → daily-digest → Run workflow**
- Same-day dedupe: if digest already succeeded today (Europe/Bucharest), later slots skip
- An empty digest (LLM out of credits / API down) fails the run, sends a Telegram alert, and a later slot retries
- Generates `out/digest.md`
- Uploads digest as workflow artifact
- Sends digest to Telegram and/or email when secrets are set

Required repository secrets:

- `DEEPSEEK_API_KEY` (default provider in CI; or `XAI_API_KEY` / `ANTHROPIC_API_KEY` / `GEMINI_API_KEY`)
- `GITHUB_TOKEN_PUBLIC_READ` (optional but recommended for higher GitHub API rate limit)

Telegram (optional):

- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`

Email (optional):

- `SMTP_CONNECTION_URL` (example: `smtp://user:pass@smtp.gmail.com:587`)
- `MAIL_TO`
- `MAIL_FROM` (optional)

---

## Romana

`ghscout` te ajuta sa gasesti proiecte GitHub bune si sa elimini spam-ul, popularitatea falsa si repo-urile cu valoare mica.

### Cum Functioneaza

```text
GitHub Search API             500 repo-uri
  -> filtru reguli            ~340 (gratis)
  -> etapa 1 (LLM ieftin)     ~20
  -> etapa 2 (LLM detaliat)   digest final
  -> SQLite + raport Markdown
```

Modelele nu primesc tools. Raspunsul este JSON pe schema stricta, apoi validat din nou in cod.

### Securitate

- Nu cloneaza si nu ruleaza cod necunoscut
- Nu descarca fisiere de release
- Citeste doar metadata + README text
- Protectii puternice la prompt injection
- Escape pe output ca sa evite trucuri markdown/terminal
- Limite de cost (`--limit`, `--max-batches`)

### Instalare

Python 3.9+

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev,gemini]"
cp .env.example .env && chmod 600 .env
```

Chei suportate in `.env`:
- `GITHUB_TOKEN`
- `ANTHROPIC_API_KEY`
- `GEMINI_API_KEY`
- `GOOGLE_API_KEY`
- `XAI_API_KEY`
- `DEEPSEEK_API_KEY` (recommended: cheapest / recomandat: cel mai ieftin)

### Utilizare

```bash
.venv/bin/ghscout fetch --days 30 --min-stars 50 --max 500
.venv/bin/ghscout screen
.venv/bin/ghscout triage --min-score 4 --limit 20
.venv/bin/ghscout report --out digest.md
.venv/bin/ghscout run
```

Exemple provider:

```bash
.venv/bin/ghscout --provider grok screen
.venv/bin/ghscout --provider grok triage --limit 20
.venv/bin/ghscout --provider deepseek run
```

Exemple limba output:

```bash
.venv/bin/ghscout --lang en report --out digest-en.md
.venv/bin/ghscout --lang ro report --out digest-ro.md
```

---

## Contact

[![WhatsApp](https://img.shields.io/badge/WhatsApp-+40_732_159_658-25D366?style=for-the-badge&logo=whatsapp&logoColor=white)](https://wa.me/40732159658)
[![Telegram](https://img.shields.io/badge/Telegram-@alecss12-26A5E4?style=for-the-badge&logo=telegram&logoColor=white)](https://t.me/alecss12)
[![GitHub](https://img.shields.io/badge/GitHub-@alecssdeveloper1-181717?style=for-the-badge&logo=github&logoColor=white)](https://github.com/alecssdeveloper1)
[![Email](https://img.shields.io/badge/Email-alecssdeveloper@gmail.com-EA4335?style=for-the-badge&logo=gmail&logoColor=white)](mailto:alecssdeveloper@gmail.com)

## Donate

If this project helps you, you can support development:

[![Wise](https://img.shields.io/badge/Wise-Donează-9FE870?style=for-the-badge&logo=wise&logoColor=black)](https://wise.com/pay/me/alexandrup104)
- [![Revolut](https://img.shields.io/badge/Revolut-Donează-0075EB?style=for-the-badge&logo=revolut&logoColor=white)](https://revolut.me/alecss12)
- GitHub Sponsors: [github.com/sponsors/alecssdeveloper1](https://github.com/sponsors/alecssdeveloper1)

