#!/usr/bin/env python3
"""
Обновление и создание заметок об играх на основе данных Steam API.

Логика:
  1. Получить список игр из GetOwnedGames (один пользователь)
  2. Для каждой игры с playtime > MIN_PLAYTIME:
     - отфильтровать DLC / приложения типа MovieAvi, SoundPad и т.п.
     - пропустить если last_played == 0 или playtime_forever == 0
     - найти соответствующий .md по steamId
       - есть → обновить playtime, last_played, updated, positive/negative
       - нет → создать новый (draft: true)

Задержки между запросами — как в .NET проекте (Task.Delay 3s).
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

MIN_PLAYTIME_MINUTES = int(os.getenv("MIN_PLAYTIME_MINUTES", "30"))

# Задержка между запросами к Steam API / SteamSpy (сек)
REQUEST_DELAY = float(os.getenv("REQUEST_DELAY", "2.0"))

# Эвристика по имени — фильтруем obvious non-games
NON_GAME_NAME_PATTERNS = re.compile(
    r"(MovieAvi|SoundPad|DesktopPlayer|SteamTV|VRacer|"
    r"ValidateTool|ContentBuilder|Tools|SDK|"
    r"Dedicated Server|Editor|Benchmark)",
    re.IGNORECASE,
)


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

    @property
    def is_game(self) -> bool:
        """Эвристика: не DLC, не медиа-плеер и т.п."""
        if NON_GAME_NAME_PATTERNS.search(self.name):
            return False
        return True

    @property
    def has_played(self) -> bool:
        """Есть ли реальная сессия?"""
        return self.rtime_last_played > 0 and self.playtime_forever > 0


@dataclass
class GameDetails:
    """Обогащённая информация из Store API + SteamSpy."""
    short_description: str = ""
    release_date: str = ""         # YYYY-MM-DD
    genre: list[str] | None = None  # жанры с большой буквы
    tags: list[str] | None = None   # первые 10 тегов (normalized)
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


def get_game_description(app_id: int, counter: str = "") -> GameDetails | None:
    """Store API appdetails — описание, жанры, дата релиза."""
    url = f"https://store.steampowered.com/api/appdetails?appids={app_id}&l=russian&filters=basic,genres,release_date"

    try:
        resp = SESSION.get(url, timeout=30)
        resp.raise_for_status()
    except requests.exceptions.RequestException:
        print(f"{counter} Store: error")
        return None

    try:
        data = resp.json()
    except requests.exceptions.JSONDecodeError:
        print(f"{counter} Store: некорректный JSON, пропуск")
        return None
    entry = data.get(str(app_id))
    if not entry or not entry.get("success"):
        return None

    details_data = entry.get("data", {})
    release_str = ""
    rd = details_data.get("release_date")
    if isinstance(rd, dict):
        release_str = rd.get("date", "")
    elif isinstance(rd, str):
        release_str = rd

    return GameDetails(
        short_description=details_data.get("short_description", "") or "",
        release_date=release_str,
    )


def get_steamspy_details(app_id: int, counter: str = "") -> GameDetails | None:
    """SteamSpy — теги (первые 10), жанры, positive/negative."""
    url = f"https://steamspy.com/api.php?request=appdetails&appid={app_id}"

    try:
        resp = SESSION.get(url, timeout=60)
        resp.raise_for_status()
    except requests.exceptions.RequestException:
        print(f"{counter} Spy: error")
        return None

    try:
        data = resp.json()
    except requests.exceptions.JSONDecodeError:
        print(f"{counter} Spy: некорректный JSON, пропуск")
        return None
    
    # Жанры — строка "Action, Adventure, Indie, ..." → split по запятой
    genre_str = data.get("genre", "") or ""
    genres = [g.strip().capitalize() for g in genre_str.split(",") if g.strip()]

    tags_raw = data.get("tags", {}) or {}
    # Сортируем по количеству упоминаний, берём первые 10
    sorted_tags = sorted(tags_raw.items(), key=lambda x: x[1], reverse=True)
    top_10 = [normalize_tag(k) for k, v in sorted_tags[:10] if normalize_tag(k)]

    return GameDetails(
        genre=genres if genres else None,
        tags=top_10 if top_10 else None,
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

    url = f"https://cdn.akamai.steamstatic.com/steam/apps/{app_id}/library_600x900.jpg"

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


def normalize_tag(tag: str) -> str:
    """Нормализация тега: lowercase, пробелы → без спецсимволов."""
    t = tag.strip().lower()
    # Заменяем пробелы на подчёркивания
    t = re.sub(r"\s+", "_", t)
    # Убираем всё кроме букв, цифр и _
    t = re.sub(r"[^a-z0-9_]", "", t)
    # Убираем дублирующиеся _
    t = re.sub(r"_+", "_", t).strip("_")
    return t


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


def sanitize_filename(name: str) -> str:
    """Санитизация имени файла."""
    invalid = set('\\/:*?"<>|#^[]')
    sb = []
    for ch in name:
        if ch not in invalid:
            sb.append(ch)
    result = re.sub(r"\s+", " ", "".join(sb)).strip()
    return result or str(name)


def normalize_release_date(date_str: str) -> str:
    """Нормализовать дату релиза к YYYY-MM-DD.
    
    Steam API возвращает разные форматы:
      - "2012-05-07" (уже норм)
      - "7 мая. 2012 г." (русский формат из Store API)
      - "" или None (пропускаем)
    """
    if not date_str or not date_str.strip():
        return ""
    
    # Уже YYYY-MM-DD?
    if re.match(r"^\d{4}-\d{2}-\d{2}$", date_str):
        return date_str
    
    # Русский формат: "7 мая. 2012 г." или "13 ноя. 2009 г."
    stripped = date_str.strip()
    m = re.search(r"(\d{1,2})\s*([а-я]+)\.?\s*(\d{4})", stripped)
    if not m:
        return date_str  # не смогли распарсить — оставляем как есть
    
    day, month_raw, year = m.groups()
    
    # Месяцы по первым буквам
    MONTHS_RU = {
        # Полные формы (первые 5+ букв)
        'январ': '01', 'феврал': '02', 'март': '03', 'апрел': '04',
        'май': '05', 'мая': '05', 'июн': '06', 'июл': '07',
        'август': '08', 'сентябр': '09', 'октябр': '10', 
        'ноябр': '11', 'декабр': '12',
        # Короткие формы (Store API сокращает)
        'янв': '01', 'фев': '02', 'мар': '03', 'апр': '04',
        'июн': '06', 'июл': '07', 'авг': '08', 'сент': '09',
        'окт': '10', 'ноя': '11', 'дек': '12',
    }
    
    for key, val in MONTHS_RU.items():
        # Проверяем в обе стороны: 'сен' может быть префиксом 'сентябр'
        if month_raw.startswith(key) or key.startswith(month_raw):
            return f"{year}-{val}-{day.zfill(2)}"
    
    return date_str  # не нашли месяц — оставляем как есть


def create_note(game: SteamGame, details: GameDetails | None) -> Path | None:
    """Создать новую заметку для игры."""
    filename = sanitize_filename(game.name) + ".md"
    full_path = GAMES_DIR / filename

    if full_path.exists():
        return None  # уже есть (не должно быть, но на всякий)

    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    playtime_hours = round(game.playtime_forever / 60, 1)
    last_played_str = ""
    if game.rtime_last_played > 0:
        last_played_str = datetime.fromtimestamp(game.rtime_last_played).strftime('%Y-%m-%d')

    # Title в кавычках если содержит спецсимволы YAML (:, -, # и т.п.)
    title_escaped = game.name
    # Кавычки нужны при : (key-value разделитель) и & (anchor/alias в YAML)
    if ':' in title_escaped or '&' in title_escaped:
        title_escaped = f'"{title_escaped}"'

    lines = [
        "---",
        f"created: {now}",
        "updated:",
        "type: Game",
        "draft: true",
        f"title: {title_escaped}",
        "aliases:",
        "category:",
        "  - games",
        f"playtime: {playtime_hours}",
        f"last_played: {last_played_str}",
    ]

    # positive/negative из SteamSpy если есть
    if details and (details.positive or details.negative):
        lines.append(f"positive: {details.positive}")
        lines.append(f"negative: {details.negative}")

    # release_date — нормализуем к YYYY-MM-DD
    if details and details.release_date:
        normalized = normalize_release_date(details.release_date)
        lines.append(f"release_date: {normalized}")

    # genre — с большой буквы, перечислением как в существующих файлах
    if details and details.genre:
        lines.append("genre:")
        for g in details.genre:
            lines.append(f"  - {g}")

    # tags — первые 10 нормализованных
    if details and details.tags:
        lines.append("tags:")
        for t in details.tags[:10]:
            lines.append(f"  - {t}")

    # Ручные поля (заполняются позже)
    lines.extend([
        "game_status:",
        "rating:",
        "platform:",
    ])

    # cover + steamId
    lines.append(f"cover: /static/games/covers/{game.app_id}.jpg")
    lines.append(f"steamId: {game.app_id}")
    lines.append("---")
    lines.append("")
    lines.append("## Описание")
    if details and details.short_description:
        lines.append(details.short_description)
    lines.append("")

    content = "\n".join(lines)
    full_path.write_text(content, encoding="utf-8")
    return full_path


# ── Git ─────────────────────────────────────────────────────────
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
def build_steamid_index(games_dir: Path) -> dict[str, Path]:
    """Построить индекс steamId → путь к файлу за один проход."""
    index = {}
    for path in games_dir.glob("*.md"):
        fm = parse_frontmatter(path)
        if fm and fm.get("steamId"):
            index[fm["steamId"]] = path
    return index


def main():
    updated_files = []
    created_files = []

    # ── Git pull: подтянуть ручные данные с сервера/ПК ──
    repo_dir = GAMES_DIR.parent.parent  # content/games → repo root
    print("Git: подтягивание актуальных данных...")
    pull_result = subprocess.run(
        ["git", "pull", "--rebase", "origin", "main"],
        cwd=repo_dir, capture_output=True, text=True, timeout=30,
    )
    if pull_result.returncode != 0:
        print(f"Git pull failed:\n{pull_result.stderr.strip()}")
        _notify("GameNotesSync — ошибка", f"git pull не прошёл:\n{pull_result.stderr.strip()[:200]}")
        sys.exit(1)
    print(f"Git pull: {pull_result.stdout.strip().splitlines()[-1] if pull_result.stdout else 'up-to-date'}")

    _notify("GameNotesSync — старт", "Синхронизация начата")
    print(f"Загрузка игр для Steam ID {STEAM_ID}...")
    games = get_owned_games(STEAM_ID)
    if not games:
        print("Не удалось получить список игр. Выход.")
        return

    print(f"Получено {len(games)} записей из API.")

    # Фильтруем: только игры, не DLC/утилиты, с реальной игрой
    eligible = [g for g in games if g.is_game and g.has_played]
    print(f"Подходящих игр (после фильтрации): {len(eligible)}")

    # Further filter по playtime
    eligible = [g for g in eligible if g.playtime_forever >= MIN_PLAYTIME_MINUTES]
    print(f"С playtime >= {MIN_PLAYTIME_MINUTES} мин: {len(eligible)}\n")

    store_error_count = 0
    spy_error_count = 0

    # Строим индекс steamId → Path один раз
    print("Построение индекса заметок...")
    steamid_index = build_steamid_index(GAMES_DIR)
    print(f"Индекс: {len(steamid_index)} заметок\n")

    for i, game in enumerate(eligible):
        counter = f"  [{i+1}/{len(eligible)}]"
        print(f"{counter} {game.name}")
        
        status_parts = []
        note_path = steamid_index.get(str(game.app_id))

        if note_path:
            # === ОБНОВЛЕНИЕ существующей заметки ===
            data_updates = {
                "playtime": str(round(game.playtime_forever / 60, 1)),
                "last_played": datetime.fromtimestamp(game.rtime_last_played).strftime('%Y-%m-%d'),
            }

            # Получаем оценки из SteamSpy (не трогаем теги при обновлении!)
            spy_details = get_steamspy_details(game.app_id, counter)
            if spy_details is None:
                spy_error_count += 1
                status_parts.insert(0, "steamspy: проблема")
            else:
                data_updates["positive"] = str(spy_details.positive)
                data_updates["negative"] = str(spy_details.negative)

            # Обновляем данные (без updated timestamp!)
            changed = update_frontmatter(note_path, data_updates)
            
            if changed:
                # Данные изменились — добавляем updated timestamp и записываем файл
                ts_line = f"updated: {datetime.now().strftime('%Y-%m-%dT%H:%M')}"
                text = note_path.read_text(encoding="utf-8")
                # Заменяем строку updated в frontmatter
                text = re.sub(r"^updated:.*$", ts_line, text, count=1, flags=re.M)
                note_path.write_text(text, encoding="utf-8")
                
                updated_files.append(str(note_path))
                status_parts.insert(0, "обновлён")

            # Проверяем наличие обложки (даже если нет изменений в frontmatter)
            cover_status, _ = download_cover(game.app_id)
            if cover_status in ("ok", "missing", "error"):
                status_parts.append(f"cover: {cover_status}")
            
        else:
            # === СОЗДАНИЕ новой заметки ===
            store_details = get_game_description(game.app_id, counter)
            
            if store_details is None:
                store_error_count += 1
                status_parts.append("Store: ошибка — пропуск")
            else:
                spy_details = get_steamspy_details(game.app_id, counter)
                
                if spy_details is None:
                    spy_error_count += 1
                    status_parts.insert(0, "steamspy: проблема")

                # Объединяем данные (жанры из SteamSpy, описание/дата из Store API)
                merged = GameDetails(
                    short_description=store_details.short_description,
                    release_date=store_details.release_date,
                    genre=spy_details.genre if spy_details and spy_details.genre else None,
                    tags=spy_details.tags if spy_details and spy_details.tags else None,
                    positive=spy_details.positive if spy_details else 0,
                    negative=spy_details.negative if spy_details else 0,
                )

                new_path = create_note(game, merged)
                if new_path:
                    created_files.append(str(new_path))
                    steamid_index[str(game.app_id)] = new_path  # обновляем кэш
                    # Скачиваем обложку если ещё нет
                    cover_status, _ = download_cover(game.app_id)
                    if cover_status in ("ok", "missing", "error"):
                        status_parts.append(f"cover: {cover_status}")
                    status_parts.insert(0, "создан")

        print(f"{counter} → {', '.join(status_parts) if status_parts else 'без изменений'}")

        # Задержка между запросами — как в .NET проекте (3 секунды)
        if i < len(eligible) - 1:
            time.sleep(REQUEST_DELAY)

    # Итоговая сводка
    total_changes = len(updated_files) + len(created_files)
    print(f"\n{'='*50}")
    print(f"Обновлено: {len(updated_files)}, создано: {len(created_files)}")
    
    if store_error_count > 0 or spy_error_count > 0:
        print(f"Ошибок Store API: {store_error_count}, SteamSpy: {spy_error_count}")

    if total_changes > 0:
        changes = updated_files + created_files
        repo_dir = GAMES_DIR.parent.parent  # content/games → repo root
        committed = git_commit_push(repo_dir, f"chore(games): обновлено {len(updated_files)}, создано {len(created_files)} заметок")
        if committed:
            print("Git: закоммичено и отправлено.")
        else:
            print(f"Git: {len(changes)} файлов в staging.")
    else:
        print("\nИзменений нет.")

    # ── Нотификация о завершении ──
    summary_lines = [f"Обновлено: {len(updated_files)}, создано: {len(created_files)}"]
    if store_error_count > 0 or spy_error_count > 0:
        summary_lines.append(f"Ошибок Store API: {store_error_count}, SteamSpy: {spy_error_count}")
    _notify("GameNotesSync — готово", "\n".join(summary_lines))


if __name__ == "__main__":
    main()
