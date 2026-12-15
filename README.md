# Steam Game Notes Sync

Python-скрипт обновления заметок об играх на основе данных Steam API. Читает список игр из аккаунта и для существующих markdown-заметок (репо сайта `mrlionalex.github.io`) обновляет playtime, last_played и рейтинг, скачивает обложки и коммитит изменения через git.

Архитектура **update-only**: один проход по опубликованным заметкам (`draft: false`), без создания новых — создание заметок остаётся ручным.

## Что делает

```
git pull --rebase origin main          # актуализация репо перед синком
  → GetOwnedGames(steam_id)             # один запрос → карта {app_id: игра}
  → collect_updatable_notes(GAMES_DIR)  # сбор заметок: draft:false + steamId
  → для каждой заметки:
      playtime / last_played             # из карты по app_id
      positive / negative                # точечный запрос SteamSpy (рейтинг)
      cover                              # скачивание с CDN если нет .jpg
  → git add + commit + push              # одним коммитом в конце
```

## Структура репозитория

```
services.GameNotesSync/
├── src/updater.py                # основной скрипт (~426 строк)
├── tests/test_updater.py         # unit-тесты (DTO, frontmatter)
├── tests/test_updater_extended.py# тесты обложек, SteamSpy, notify
├── pyproject.toml               # зависимости и настройки pytest/ruff
└── .env                         # чувствительные данные (в .gitignore)
```

## Конфигурация

| Переменная | Описание |
|---|---|
| `GAMES_DIR` | Папка игровых заметок, поддерживает `~` |
| `COVERS_DIR` | Папка обложек, `{app_id}.jpg`, поддерживает `~` |
| `STEAM_TOKEN` | Токен Steam Web API |
| `STEAM_ID` | 64-bit Steam ID аккаунта |
| `REQUEST_DELAY` | Задержка между запросами к API, сек (по умолчанию 2.0) |

## Зависимости

- **Python** ≥ 3.12
- **requests** — HTTP к Steam API и SteamSpy
- **python-dotenv** — загрузка `.env` (`load_dotenv()`)
- Dev: `pytest`, `ruff`

## Использование

Скрипт использует `requests` и `dotenv`, поэтому нужен venv с установленными зависимостями:

```bash
# Установка зависимостей (один раз)
python3 -m venv .venv
.venv/bin/pip install requests python-dotenv pytest

# Запуск (с логом) — из src/, т.к. там лежит updater.py
cd src && ../.venv/bin/python -u updater.py 2>&1 | tee sync.log

# Тесты — из корня репозитория
env -u PIP_TARGET -u PYTHONPATH .venv/bin/python -m pytest tests/ -q
```

## Как это работает

| Шаг | Действие | Источник данных |
|---|---|---|
| 1 | `git pull --rebase origin main` | локальный git |
| 2 | Загрузка библиотеки игр (один запрос) | `GetOwnedGames/v0001` |
| 3 | Сбор заметок `draft: false` + непустой `steamId` | обход `GAMES_DIR/*.md` |
| 4 | Обновление `playtime`, `last_played` | карта из шага 2 |
| 5 | Обновление `positive`, `negative` (рейтинг) | SteamSpy appdetails |
| 6 | Скачивание обложки если нет `.jpg` | Steam CDN |
| 7 | `git add + commit + push` одним коммитом | локальный git |

### Ключевые функции

- `get_owned_games()` — один запрос, возвращает список `SteamGame`, в `main()` превращается в карту `{app_id: игра}` для lookup.
- `collect_updatable_notes()` — обход папки заметок, фильтр по `draft: false` и непустому `steamId`.
- `get_steamspy_details()` — рейтинг (positive/negative) одной игры; жанры/теги не парсятся.
- `parse_frontmatter()` / `update_frontmatter()` — точечная правка полей в YAML-блоке, не во всём файле.
- `download_cover()` — атомарная запись обложки через `.tmp`, пропуск если файл уже есть.
- `git_commit_push()` — `git add .` → коммит при наличии изменений → push.

## Тесты

Unit-тесты покрывают компоненты, которые не требуют сети:
- `parse_frontmatter()` / `update_frontmatter()` (+ регрессия на одинаковые строки в теле)
- `download_cover()` — exists/ok/404/500/wrong content-type/атомарность
- `get_steamspy_details()` — парсинг рейтинга и обработка ошибок
- `_notify()` — вызов `notify-send` и подавление OSError

Запуск:

```bash
env -u PIP_TARGET -u PYTHONPATH .venv/bin/python -m pytest tests/ -q
```

## Запуск по systemd (MiTV)

На домашнем сервере MiTV (`192.168.1.77`) синк крутится по user-таймеру:

| Юнит | Путь | Назначение |
|---|---|---|
| `game-notes-sync.service` | `~/.config/systemd/user/` | oneshot, `-u` для unbuffered вывода в journal |
| `game-notes-sync.timer` | `~/.config/systemd/user/` | `OnCalendar=*-*-* 04:00:00`, `Persistent=true` |

```bash
# Ручной запуск (blocking)
systemctl --user start game-notes-sync.service

# Журнал сервиса по SSH
ssh alex@192.168.1.77 journalctl --user -u game-notes-sync.service -f
```

> `.service` ничего не знает о коде — он только вызывает интерпретатор со скриптом, поэтому `git pull` подхватывает новую версию автоматически, без `daemon-reload`.

## API endpoints

| Endpoint | Что получает |
|---|---|
| `GetOwnedGames/v0001` | Список игр и игровое время (playtime) |
| SteamSpy `appdetails` | Рейтинг: positive/negative отзывов |
| Steam CDN (`cdn.akamai.steamstatic.com`) | Обложки `{app_id}.jpg` |

## Лицензия

MIT
