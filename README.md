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
├── tests/test_updater.py  # unit-тесты (38 тестов)
├── pyproject.toml         # зависимости и настройки pytest/ruff
└── .env                  # чувствительные данные (в .gitignore)
```

## Конфигурация

| Переменная | Описание |
|---|---|
| `GAMES_DIR` | Папка игровых заметок, поддерживает `~` |
| `COVERS_DIR` | Папка обложек, app_id.jpg, поддерживает `~` |
| `STEAM_TOKEN` | Токен Steam Web API |
| `STEAM_ID` | 64-bit Steam ID аккаунта |
| `MIN_PLAYTIME_MINUTES` | Минимальный порог для фильтрации по длительности игр (по умолчанию 30) |
| `REQUEST_DELAY` | Задержка между запросами к API, сек (по умолчанию 2.0) |

## Зависимости

- **Python** ≥ 3.12
- **requests** — HTTP к Steam API и SteamSpy
- **python-dotenv** — загрузка `.env` (`load_dotenv()`; использует и conftest в тестах)
- Dev: `pytest`, `ruff`

## Использование

Скрипт использует `requests` и `dotenv`, поэтому нужен venv с установленными зависимостями:

```bash
# Установка зависимостей (один раз)
python3 -m venv .venv
.venv/bin/pip install requests python-dotenv pytest

# Запуск (с логом) — из src/, т.к. там лежит updater.py
cd src && ../.venv/bin/python -u updater.py 2>&1 | tee ../sync.log

# Тесты — из корня репозитория
../.venv/bin/python -m pytest tests/ -v
```

## Тесты

38 unit-тестов, покрывают основные компоненты:
- `SteamGame` — DTO для игровых данных
- `normalize_tag()` — нормализация тегов
- `sanitize_filename()` — безопасные имена файлов
- `parse_frontmatter()` / `update_frontmatter()` — работа с YAML
- `build_steamid_index()` — индекс steamId → path
- `normalize_release_date()` — парсинг русских дат

## API endpoints

| Endpoint | Что получает |
|---|---|
| `GetOwnedGames` | Список игр и игровое время |
| `ISteamPlayerSchema/v0.1.0` | Название, разработчик |
| Store API (`/api/appdetails`) | Описание, Дата выхода |
| SteamSpy API | Жанры, теги, количество позитивных и негативных отзывов |

## Лицензия

MIT
