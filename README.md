# Steam Game Notes Sync

Python-скрипт для обновления и создания заметок об играх на основе данных Steam API. Читает список игр из аккаунта, фильтрует по времени игры, обновляет существующие `.md` заметки или создаёт новые с обложкой и описанием.

## Что делает

```
GetOwnedGames(steam_id) → фильтрация (is_game, has_played, playtime≥30мин)
  → build_steamid_index(GAMES_DIR) — один проход по файлам для кэша steamId → path
  → для каждой игры: lookup из кэша
    → есть .md по steamId → обновление (playtime, last_played, positive/negative)
      → проверка cover (скачивает если нет)
    → нет .md → создание заметки + обложка
```

## Структура репозитория

```
services.GameNotesSync/
├── src/updater.py         # основной скрипт (~600 строк)
├── tests/test_updater.py  # unit-тесты (37 тестов)
├── pyproject.toml         # зависимости и настройки pytest/ruff
└── .env                  # чувствительные данные (в .gitignore)
```

## Конфигурация

| Переменная | Значение | Описание |
|---|---|---|
| `GAMES_DIR` | `~/Code/repos/mrlionalex.github.io/content/games` | Папка игровых заметок |
| `COVERS_DIR` | `.../quartz/static/games/covers` | Папка обложек (app_id.jpg) |
| `STEAM_TOKEN` | из `.env` | Токен Steam Web API |
| `STEAM_ID` | из `.env` | 64-bit Steam ID аккаунта |
| `MIN_PLAYTIME_MINUTES` | `30` | Минимальный порог для inclusion |
| `REQUEST_DELAY` | `2.0` сек | Задержка между запросами к API |

## Зависимости

- **Python** ≥ 3.12
- **requests** — HTTP к Steam API и SteamSpy
- **python-dotenv** — загрузка `.env`
- Dev: `pytest`, `ruff`

## Использование

```bash
# Установка зависимостей
pip install -e .

# Запуск (с логом)
python3 -u src/updater.py 2>&1 | tee sync.log

# Тесты
python3 -m pytest tests/ -v
```

## Логика создания/обновления

| Сценарий | Результат |
|---|---|
| Store OK + Spy OK | Полная заметка (описание, теги, жанры) |
| Store OK + Spy ошибка | Описание без тегов/жанров |
| **Store ошибка** | **Пропуск** (не создаём) |

## Формат игровых заметок

```yaml
---
title: "Название игры"
created: 2025-08-03 08:00
updated: 2026-12-12T06:25
type: Game
draft: true
playtime: 142.5
last_played: 2025-08-03
positive: 79647
negative: 14204
release_date: 2023-11-07
cover: /static/games/covers/219640.jpg
---

## Описание
<short_description из Steam Store API>
```

## Тесты

37 unit-тестов, покрывают основные компоненты:
- `SteamGame` — DTO для игровых данных
- `normalize_tag()` — нормализация тегов
- `sanitize_filename()` — безопасные имена файлов
- `parse_frontmatter()` / `update_frontmatter()` — работа с YAML
- `build_steamid_index()` — индекс steamId → path
- `normalize_release_date()` — парсинг русских дат

## API endpoints

| Endpoint | Что получает |
|---|---|
| `GetOwnedGames` | Список игр + playtime |
| `ISteamPlayerSchema/v0.1.0` | Название, разработчик |
| Store API (`/api/appdetails`) | Описание, release_date |
| SteamSpy API | Жанры, теги, positive/negative |

## Лицензия

MIT (или твоя) — для личного использования.
