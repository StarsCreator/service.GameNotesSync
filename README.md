# services.GameNotesSync

Процесс синхронизации заметок об играх на основе данных Steam API.

## Архитектура

| Процесс | Роль | Хостинг |
|---|---|---|
| **GameNotesSync** (этот) | ETL: Steam API → обновление/создание `.md` в `content/games/` + git commit/push | systemd timer / cron |
| **Services.Steam** (.NET) | API-прокси: кэш Steam-данных, точечные запросы для Twitch/сайта/бота | systemd service |

Процессы не пересекаются — у каждого свой источник данных и своё назначение.

## Структура

```
src/
  updater.py      # основной скрипт синхронизации
tests/            # pytest
pyproject.toml    # зависимости, ruff, setuptools
```

## Зависимости

- Python ≥ 3.12
- `requests` — HTTP-клиент для Steam API / SteamSpy
