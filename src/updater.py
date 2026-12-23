#!/usr/bin/env python3
"""
Обновление заметок об играх на основе данных Steam API.

Логика:
  1. git pull --rebase (актуальные данные с сервера/ПК)
  2. Один запрос GetOwnedGames → карта app_id → (playtime, last_played)
  3. Проход по существующим заметкам с draft: false:
     - playtime / last_played из карты библиотеки (если игра есть)
     - positive / negative из SteamSpy
     - обложка из CDN Steam
     - updated: timestamp при изменениях
  4. git commit + push

Задержки между запросами — REQUEST_DELAY из .env.
"""

import os
import re
import time
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from dataclasses import dataclass

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# ── Конфигурация ──────────────────────────────────────────────
# ── Загружаем .env (до чтения путей — они обязаны прийти оттуда) ────
from dotenv import load_dotenv
load_dotenv()


def _require_env(name: str) -> str:
    """Обязательная переменная из окружения/.env. Падает, если не задана."""
    value = os.getenv(name, "")
    if not value.strip():
        raise RuntimeError(
            f"{name} не задана. Укажи её в .env (рядом с репо) "
            f"или экспортируй в окружение."
        )
    return value.strip()


def _resolve_path(raw: str) -> Path:
    """Разрешить путь из env: ~ → $HOME, иначе абсолютный/относительный как есть."""
    p = Path(raw).expanduser()
    return p if p.is_absolute() else Path.home() / p


GAMES_DIR = _resolve_path(_require_env("GAMES_DIR"))
COVERS_DIR = _resolve_path(_require_env("COVERS_DIR"))
STEAM_API_URL = "https://api.steampowered.com/"

STEAM_TOKEN = _require_env("STEAM_TOKEN")
STEAM_ID = int(_require_env("STEAM_ID"))

# Задержка между запросами к Steam API / SteamSpy (сек)
REQUEST_DELAY = float(os.getenv("REQUEST_DELAY", "2.0"))


HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:161.0) Gecko/20100101 Firefox/161.0",
    "Accept": "*/*",
    "Accept-Encoding": "deflate, gzip",
}

# Принудительный IPv4 — обходим проблему с DNS resolution
import socket
_original_getaddrinfo = socket.getaddrinfo

def _ipv4_only(*args, **kwargs):
    """Перенаправляем все getaddrinfo на IPv4."""
    return [r for r in _original_getaddrinfo(*args, **kwargs) if r[0] == socket.AF_INET]

# ── HTTP сессия с retry ────────────────────────────────────────
def create_session() -> requests.Session:
    """Создать HTTP-сессию с retry-политикой и IPv4-only."""
    socket.getaddrinfo = _ipv4_only
    
    session = requests.Session()
    session.headers.update(HEADERS)

    # Retry при 5xx, connection errors и timeout
    retry = Retry(
        total=3,
        backoff_factor=2,          # экспоненциальная задержка: 1s, 2s, 4s
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)

    return session


SESSION = create_session()


# ── DTO ────────────────────────────────────────────────────────
@dataclass
class SteamGame:
    app_id: int
    name: str
    playtime_forever: int          # минуты
    rtime_last_played: int         # unix timestamp


@dataclass
class GameDetails:
    """Рейтинг из SteamSpy (только positive/negative)."""
    positive: int = 0
    negative: int = 0


# ── Steam API ──────────────────────────────────────────────────
def get_owned_games(steam_id: str) -> list[SteamGame]:
    """GetOwnedGames/v0001 — список игр с playtime."""
    url = (f"{STEAM_API_URL}IPlayerService/GetOwnedGames/v0001/"
           f"?key={STEAM_TOKEN}&format=json&include_appinfo=1&include_played_free_games=1&steamid={steam_id}")

    try:
        resp = SESSION.get(url, timeout=60)
        resp.raise_for_status()
    except requests.exceptions.RequestException as e:
        print(f"  Ошибка запроса GetOwnedGames: {e}")
        # Fallback при блокировке IP — чистый requests без сессии.
        fallbacks = [("без сессии", {})]
        resp = None
        for label, kwargs in fallbacks:
            try:
                print(f"  Fallback ({label})...")
                r = requests.get(url, timeout=60, headers=HEADERS, **kwargs)
                r.raise_for_status()
                resp = r
                break
            except Exception as e2:
                print(f"  Fallback ({label}): {e2}")
        if resp is None:
            return []

    try:
        data = resp.json()
    except requests.exceptions.JSONDecodeError:
        print(f"  GetOwnedGames: некорректный JSON, пропуск")
        return []
    games_raw = data.get("response", {}).get("games", [])
    return [
        SteamGame(
            app_id=g["appid"],
            name=g["name"],
            playtime_forever=g.get("playtime_forever", 0),
            rtime_last_played=g.get("rtime_last_played", 0),
        )
        for g in games_raw
    ]


SPY_TIMEOUT = 15


def get_steamspy_details(app_id: int, counter: str = "") -> GameDetails | None:
    """SteamSpy — positive/negative.

    Connection: close обязателен: keep-alive соединение до SteamSpy на пути MiTV
    после ~6 запросов перестаёт отвечать и висит до таймаута (проверено:
    каждый 6-й запрос = 60 с, затем retry успешен). Новое соединение — ~0.65 с.
    """
    url = f"https://steamspy.com/api.php?request=appdetails&appid={app_id}"

    try:
        resp = SESSION.get(url, timeout=SPY_TIMEOUT, headers={"Connection": "close"})
        resp.raise_for_status()
    except requests.exceptions.RequestException:
        print(f"{counter} Spy: error")
        return None

    try:
        data = resp.json()
    except requests.exceptions.JSONDecodeError:
        print(f"{counter} Spy: некорректный JSON, пропуск")
        return None
    
    # Нужен только рейтинг — жанры/теги больше не парсятся
    return GameDetails(
        positive=data.get("positive", 0),
        negative=data.get("negative", 0),
    )


def download_cover(app_id: int) -> tuple[str, Path | None]:
    """Скачать обложку игры из Steam CDN.
    
    Returns: ("ok", path) — скачана
             ("exists", None) — уже есть
             ("missing", None) — нет на CDN (404/не image)
             ("error", None) — сетевая ошибка
    """
    cover_path = COVERS_DIR / f"{app_id}.jpg"

    # Пропускаем если уже существует и непустой
    if cover_path.exists() and cover_path.stat().st_size > 0:
        return "exists", None

    # url = f"https://cdn.akamai.steamstatic.com/steam/apps/{app_id}/library_600x900.jpg"
    url = f"https://shared.steamstatic.com/store_item_assets/steam/apps/{app_id}/library_600x900_2x.jpg"

    try:
        resp = SESSION.get(url, timeout=30)
        
        if not resp.ok:
            status = "missing" if resp.status_code == 404 else "error"
            return status, None

        media_type = resp.headers.get("Content-Type", "")
        if "image/jpeg" not in media_type and "image/jpg" not in media_type:
            return "missing", None

        # Атомарная запись через .tmp
        COVERS_DIR.mkdir(parents=True, exist_ok=True)
        tmp_path = cover_path.with_suffix(".jpg.tmp")
        tmp_path.write_bytes(resp.content)
        tmp_path.rename(cover_path)

        return "ok", cover_path

    except requests.exceptions.RequestException:
        return "error", None



# ── Парсинг / обновление frontmatter ───────────────────────────
def parse_frontmatter(path: Path) -> dict | None:
    """Извлечь ключ: значение из --- блока."""
    # Читаем bytes и убираем UTF-8 BOM если есть
    raw = path.read_bytes()
    if raw.startswith(b'\xef\xbb\xbf'):
        raw = raw[3:]  # убираем BOM
    
    text = raw.decode("utf-8")
    m = re.search(r"^---\n(.*?)\n---", text, re.S)
    if not m:
        return None

    result = {}
    for line in m.group(1).split("\n"):
        stripped = line.strip()
        if not stripped or stripped.startswith("- "):
            continue
        kv_match = re.match(r"^([\w_]+):\s*(.*)$", line)
        if kv_match:
            key, value = kv_match.groups()
            result[key] = value.strip().strip('"')

    return result


def update_frontmatter(path: Path, updates: dict[str, str]) -> bool:
    """Обновить конкретные поля в frontmatter. Вернуть True если были изменения."""
    text = path.read_text(encoding="utf-8")
    changed = False

    for key, value in updates.items():
        pattern = rf"^({re.escape(key)}:)\s*(.*)$"
        match = re.search(pattern, text, re.M)
        if match:
            old_line = match.group(0)
            new_line = f"{match.group(1)} {value}"
            if old_line != new_line:
                # Заменяем только это совпадение (не все одинаковые строки в файле)
                text = text[:match.start()] + new_line + text[match.end():]
                changed = True

    if changed:
        path.write_text(text, encoding="utf-8")

    return changed


# ── Git ──
def git_commit_push(repo_dir: Path, message: str) -> bool:
    """git add. True если есть изменения в staging."""
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True)
    result = subprocess.run(
        ["git", "diff", "--cached", "--quiet"],
        cwd=repo_dir
    )
    if result.returncode == 0:  # нет изменений
        return False

    subprocess.run(["git", "commit", "-m", message], cwd=repo_dir, check=True)
    subprocess.run(["git", "push"], cwd=repo_dir, check=True)
    return True



def wait_for_network(host: str = "github.com", timeout: int = 180) -> bool:
    """Ждать, пока DNS начнёт резолвить host.

    Нужно для автозапуска по таймеру: при загрузке systemd поднимает юнит
    раньше, чем появляется сеть/DNS (Persistent=true догоняет пропущенный запуск).
    """
    started = time.monotonic()
    attempt = 0
    while True:
        try:
            _original_getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            if attempt:
                print(f"Сеть готова (ожидание {time.monotonic() - started:.0f} c)")
            return True
        except OSError:
            attempt += 1
            if time.monotonic() - started >= timeout:
                print(f"Сеть не готова за {timeout} c (DNS не резолвит {host})")
                return False
            time.sleep(min(attempt * 2, 10))


def git_pull(repo_dir: Path, attempts: int = 3, timeout: int = 30) -> tuple[bool, str]:
    """git pull --rebase --autostash с повторами. Возвращает (ok, вывод/ошибка).

    --autostash: не падать, если в рабочем дереве остались незакоммиченные
    правки (был случай 20.12: «У вас есть непроиндексированные изменения»).
    """
    last_err = ""
    for i in range(1, attempts + 1):
        try:
            result = subprocess.run(
                ["git", "pull", "--rebase", "--autostash", "origin", "main"],
                cwd=repo_dir, capture_output=True, text=True, timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            last_err = f"git pull таймаут ({timeout} c)"
        else:
            if result.returncode == 0:
                return True, result.stdout.strip()
            last_err = result.stderr.strip() or result.stdout.strip()
        if i < attempts:
            print(f"Git pull не удался (попытка {i}/{attempts}), повтор через 10 c:\n{last_err}")
            time.sleep(10)
    return False, last_err


def _notify(title: str, message: str) -> None:
    """Отправить системное уведомление через notify-send."""
    try:
        subprocess.run(
            ["notify-send", "--app-icon=software-update-available", title, message],
            check=False,
            capture_output=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        pass  # notify не критичен — молча пропускаем


# ── Main ────────────────────────────────────────────────────────
def collect_updatable_notes(games_dir: Path) -> list[tuple[Path, str]]:
    """Собрать заметки для обновления: draft: false + непустой steamId.

    Возвращает список (путь, steamId) в порядке обхода директории.
    """
    notes = []
    for path in sorted(games_dir.glob("*.md")):
        fm = parse_frontmatter(path)
        if not fm:
            continue
        if fm.get("draft") != "false":
            continue
        steam_id = fm.get("steamId", "")
        if not steam_id:
            continue
        notes.append((path, steam_id))
    return notes


def main():
    updated_files = []
    spy_error_count = 0
    missing_in_library = 0

    # ── Git pull: подтянуть ручные данные с сервера/ПК ──
    repo_dir = GAMES_DIR.parent.parent  # content/games → repo root
    print("Git: ожидание сети...")
    wait_for_network(timeout=180)
    print("Git: подтягивание актуальных данных...")
    ok, pull_out = git_pull(repo_dir)
    if not ok:
        print(f"Git pull failed:\n{pull_out}")
        _notify("GameNotesSync — ошибка", f"git pull не прошёл:\n{pull_out[:200]}")
        sys.exit(1)
    print(f"Git pull: {pull_out.splitlines()[-1] if pull_out else 'up-to-date'}")

    _notify("GameNotesSync — старт", "Синхронизация начата")

    # ── GetOwnedGames → lookup-карта ──
    print(f"Загрузка игр для Steam ID {STEAM_ID}...")
    games = get_owned_games(STEAM_ID)
    library = {g.app_id: g for g in games}
    print(f"Получено {len(library)} записей из API.\n")

    # ── Собираем заметки ──
    print("Сбор заметок для обновления...")
    notes = collect_updatable_notes(GAMES_DIR)
    print(f"Заметок к обновлению: {len(notes)}\n")

    for i, (note_path, steam_id) in enumerate(notes):
        app_id = int(steam_id)
        counter = f"  [{i+1}/{len(notes)}]"
        game = library.get(app_id)
        title = note_path.stem
        print(f"{counter} {title} (steamId: {steam_id})")

        status_parts = []
        data_updates = {}

        # playtime / last_played — только если игра есть в библиотеке
        if game:
            data_updates["playtime"] = str(round(game.playtime_forever / 60, 1))
            data_updates["last_played"] = datetime.fromtimestamp(game.rtime_last_played).strftime('%Y-%m-%d')
        else:
            missing_in_library += 1
            status_parts.insert(0, "нет в библиотеке")

        # positive/negative из SteamSpy
        spy_details = get_steamspy_details(app_id, counter)
        if spy_details is None:
            spy_error_count += 1
            status_parts.insert(0, "steamspy: проблема")
        else:
            data_updates["positive"] = str(spy_details.positive)
            data_updates["negative"] = str(spy_details.negative)

        # Обновляем данные
        if data_updates:
            changed = update_frontmatter(note_path, data_updates)
            if changed:
                ts_line = f"updated: {datetime.now().strftime('%Y-%m-%dT%H:%M')}"
                text = note_path.read_text(encoding="utf-8")
                text = re.sub(r"^updated:.*$", ts_line, text, count=1, flags=re.M)
                note_path.write_text(text, encoding="utf-8")
                updated_files.append(str(note_path))
                status_parts.insert(0, "обновлён")

        # Обложка
        cover_status, _ = download_cover(app_id)
        if cover_status in ("ok", "missing", "error"):
            status_parts.append(f"cover: {cover_status}")

        print(f"{counter} → {', '.join(status_parts) if status_parts else 'без изменений'}")

        if i < len(notes) - 1:
            time.sleep(REQUEST_DELAY)

    # Итоговая сводка
    total_changes = len(updated_files)
    print(f"\n{'='*50}")
    print(f"Обновлено: {total_changes}")
    if spy_error_count > 0:
        print(f"Ошибок SteamSpy: {spy_error_count}")
    if missing_in_library > 0:
        print(f"Не найдено в библиотеке: {missing_in_library}")

    if total_changes > 0:
        committed = git_commit_push(repo_dir, f"chore(games): обновлено {total_changes} заметок")
        if committed:
            print("Git: закоммичено и отправлено.")
        else:
            print(f"Git: {total_changes} файлов в staging.")
    else:
        print("\nИзменений нет.")

    summary_lines = [f"Обновлено: {total_changes}"]
    if spy_error_count > 0:
        summary_lines.append(f"Ошибок SteamSpy: {spy_error_count}")
    if missing_in_library > 0:
        summary_lines.append(f"Не найдено в библиотеке: {missing_in_library}")
    _notify("GameNotesSync — готово", "\n".join(summary_lines))


if __name__ == "__main__":
    main()
