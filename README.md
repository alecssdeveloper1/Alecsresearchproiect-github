# ghscout

[![ci](https://github.com/alecssdeveloper1/ghscout/actions/workflows/ci.yml/badge.svg)](https://github.com/alecssdeveloper1/ghscout/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Provider](https://img.shields.io/badge/LLM-Claud%2FGemini%2FGrok-7B61FF)](#)
[![License](https://img.shields.io/badge/License-MIT-22C55E)](./LICENSE)
[![GitHub stars](https://img.shields.io/github/stars/alecssdeveloper1/ghscout?style=social)](https://github.com/alecssdeveloper1/ghscout)

![typing](https://readme-typing-svg.herokuapp.com?font=Fira+Code&duration=2800&pause=600&color=7B61FF&width=760&lines=Discover+real+GitHub+ideas%2C+skip+spam;Score+projects+with+Claude%2C+Gemini%2C+or+Grok;Build+a+clean+digest+for+your+next+pet+project)

Каждый день на GitHub появляются тысячи «трендовых» репозиториев, и почти половина из них — мусор: приманки со стилерами, накрученные звёзды, копии одного и того же под десятками аккаунтов. ghscout отсеивает этот мусор дешёвыми правилами, а оставшееся оценивает через LLM: какую реальную проблему решает проект, как он устроен и стоит ли его пересобрать с нуля как пет-проект.

Это воронка: каждый следующий этап дороже, но получает меньше репозиториев.

```
GitHub Search API                 500 репозиториев
  ─► правила                      ─► ~340   бесплатно
  ─► этап 1: Haiku 5.5            ─► ~20    однострочники пачками по 100, центы за прогон
  ─► этап 2: Sonnet 5.5           ─► отчёт  полный README каждого финалиста
  ─► SQLite ─► digest.md
```

Модели ни на одном этапе не получают инструментов и отвечают только JSON по схеме.

## Результаты на реальных данных

Выборка за ноябрь 2026, топ-943 репозитория по звёздам, созданных за последний месяц:

| Категория | Кол-во | Как выглядит |
|---|---|---|
| Спам и вредоносы | 388 | «Photoshop 2026 — Portable & Windows Setup», «Cheats, Trainer & Mod Menu», 20 одинаковых `Gemini-Config-Checker-` |
| Подозрительная популярность | 53 | 1400★ и 0 форков |
| Серая зона или не код | 100 | рекомпиляции консольных игр, джейлбрейки, awesome-списки |
| Прошли фильтр | 402 | идут в LLM |

Фильтр отбрасывает 57% выборки ещё до LLM, то есть не тратит на неё ни цента. Насколько он точен, измеряется на ручной разметке (см. «Оценка качества»).

## Безопасность

Инструмент читает контент от незнакомых людей и держит два секрета, поэтому:

- **Ничего не запускается.** Код не клонируется, файлы релизов не скачиваются, зависимости не ставятся. Читаются только JSON-метаданные и README как текст.
- **Токен не уходит с GitHub.** Клиент ходит только на `api.github.com`, не следует редиректам и проверяет имена репозиториев перед подстановкой в URL (защита от path traversal).
- **Ограничение размера.** README обрезается до 200 КБ, чтобы огромный файл не съел память.
- **Защита от prompt injection:**
  1. у модели **нет инструментов**: худшее, что может сделать вредоносный README, — исказить резюме;
  2. из README вырезаются HTML-комментарии, невидимые Unicode-символы (zero-width, bidi, tag characters), ANSI-последовательности;
  3. README передаётся в явном блоке данных, и его нельзя «закрыть» изнутри;
  4. ответ ограничен JSON-схемой и повторно проверяется с ограничением длины полей;
  5. модель сообщает о попытках инъекции, и в отчёте это показывается как риск.
- **Вывод безопасен.** Весь текст от GitHub и от LLM экранируется: он не может стать ссылкой (в том числе голым адресом `https://…`, который GitHub сам превращает в ссылку), картинкой-трекером или HTML в отчёте и не может отправить управляющие последовательности в терминал.
- **Контроль стоимости.** `--limit` жёстко ограничивает число вызовов LLM за запуск. При ошибке ключа или лимита запуск останавливается, а не перебирает весь список.
- Зависимости зафиксированы точными версиями, в CI у workflow права только на чтение, тесты не используют секретов.

## Установка

Python 3.9+.

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev,gemini]"
cp .env.example .env && chmod 600 .env   # впиши ключи
```

ghscout сам читает `.env` из текущей папки, но только эти переменные: `GITHUB_TOKEN`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `XAI_API_KEY`. Остальное игнорируется, чтобы подложенный `.env` не мог, например, перенаправить запросы с твоим ключом на чужой сервер. Переменные, уже заданные в окружении, он не перезаписывает. На Unix файл, который могут читать другие пользователи, игнорируется (нужен `chmod 600`).

Провайдер LLM выбирается флагом `--provider`. По умолчанию (`auto`) берётся тот, чей ключ задан: сначала Claude (`ANTHROPIC_API_KEY`), потом Grok/xAI (`XAI_API_KEY`), потом Gemini (`GEMINI_API_KEY`).

GitHub-токен лучше сделать fine-grained, с доступом только «Public repositories (read-only)». Без токена всё работает, но медленнее (10 поисковых запросов в минуту).

## Использование

```bash
.venv/bin/ghscout fetch --days 30 --min-stars 50 --max 500   # поиск + фильтр, бесплатно
.venv/bin/ghscout screen                                      # этап 1: Haiku по однострочникам
.venv/bin/ghscout triage --min-score 4 --limit 20             # этап 2: Sonnet по README
.venv/bin/ghscout report --out digest.md
.venv/bin/ghscout run                                         # всё сразу
```

После каждого этапа печатается, сколько токенов ушло и примерная стоимость.

| Этап | Claude | Gemini | Grok (xAI) | Флаг | Ограничение стоимости |
|---|---|---|---|---|---|
| screen | `claude-haiku-5-5`, effort `low` | `gemini-3.5-flash-lite` | `grok-4.20-0309-non-reasoning` | `--screen-model` | `--batch 100`, `--max-batches 10` |
| triage | `claude-sonnet-5-5`, effort `medium` | `gemini-3.5-flash-lite` | `grok-4.20-0309-non-reasoning` | `--model` | `--limit 20` |

Если `screen` ещё не запускался, `triage` берёт репозитории с наибольшим числом звёзд. Если Sonnet отказывается оценивать репозиторий, запрос автоматически повторяется на резервной модели (server-side fallbacks).

`gemini-4-hydrogen` на бесплатном тарифе в ноябре 2026 часто отвечал 503 (перегрузка), поэтому по умолчанию стоит `gemini-3.5-flash-lite`: на нём первая пачка из 100 репозиториев прошла за один запрос (10,6 тыс. токенов на вход, 4,3 тыс. на выход). Модель можно сменить флагами `--screen-model` и `--model`.

С Gemini ghscout делает не больше 5 запросов в минуту, чтобы уложиться в бесплатный тариф Google AI Studio. При ответе 429 он ждёт минуту, при перегрузке (503) повторяет запрос с паузой, а если перегрузка не проходит, останавливает прогон. Grok идёт через OpenAI-compatible API xAI (`XAI_API_KEY`), тоже без tools, с `response_format=json_schema`. Все провайдеры вызываются одинаково: без инструментов, с JSON по схеме, и ответ ещё раз проверяется pydantic.

```bash
.venv/bin/ghscout --provider grok screen
.venv/bin/ghscout --provider grok triage --limit 20
```

## Оценка качества

```bash
.venv/bin/ghscout label --sample 100     # размечаешь вручную: junk / grey / ok
.venv/bin/ghscout eval-spam labels.csv   # precision / recall фильтра + матрица ошибок
```

## Разработка

```bash
.venv/bin/pytest -q
```

Тесты не ходят в сеть: GitHub и Anthropic подменены. Отдельно проверяется, что токен не уходит по редиректу, README не может сломать разметку промпта, а вывод модели не превращается в ссылку.

## Что дальше

- Оценка воронки: ручная разметка «стоит ли делать» для 50 репозиториев. Сколько хороших проектов этап 1 теряет при пороге 4, и совпадает ли оценка Sonnet с ручной.
- Message Batches API для ночного прогона (дешевле в 2 раза).
- Ежедневный запуск через GitHub Actions по cron.

## Contact

- GitHub: [@alecssdeveloper1](https://github.com/alecssdeveloper1)
- Email: [alecssdeveloper@gmail.com](mailto:alecssdeveloper@gmail.com)

## Donate

If this project helps you save research time, you can support development:

- GitHub Sponsors: [github.com/sponsors/alecssdeveloper1](https://github.com/sponsors/alecssdeveloper1)
