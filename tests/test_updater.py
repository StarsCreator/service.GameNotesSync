"""Unit-тесты для updater.py."""

import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# Импортируем тестируемые функции
from src.updater import (
    SteamGame,
    GameDetails,
    normalize_tag,
    normalize_release_date,
    sanitize_filename,
    parse_frontmatter,
    update_frontmatter,
    build_steamid_index,
)


# ── SteamGame ────────────────────────────────────────────────────

class TestSteamGame:
    """Тесты properties.is_game и has_played."""

    def test_is_game_normal(self):
        game = SteamGame(app_id=220, name="Half-Life 2", playtime_forever=120, rtime_last_played=1700000000)
        assert game.is_game is True

    def test_is_game_dlc_pattern(self):
        """DLC/утилиты должны отфильтровываться."""
        game = SteamGame(app_id=99, name="MovieAvi Player", playtime_forever=60, rtime_last_played=1700000000)
        assert game.is_game is False

    def test_is_game_sdk(self):
        game = SteamGame(app_id=100, name="Source SDK Base", playtime_forever=30, rtime_last_played=1700000000)
        assert game.is_game is False

    def test_has_played_true(self):
        game = SteamGame(app_id=220, name="Half-Life 2", playtime_forever=120, rtime_last_played=1700000000)
        assert game.has_played is True

    def test_has_played_false_zero(self):
        """Нулевой playtime или last_played → не играли."""
        game = SteamGame(app_id=220, name="Half-Life 2", playtime_forever=0, rtime_last_played=1700000000)
        assert game.has_played is False

    def test_has_played_false_no_timestamp(self):
        game = SteamGame(app_id=220, name="Half-Life 2", playtime_forever=120, rtime_last_played=0)
        assert game.has_played is False


# ── normalize_tag ────────────────────────────────────────────────

class TestNormalizeTag:
    """Тесты нормализации тегов."""

    def test_simple(self):
        assert normalize_tag("Action") == "action"

    def test_spaces_to_underscore(self):
        assert normalize_tag("Open World") == "open_world"

    def test_special_chars_removed(self):
        assert normalize_tag("RPG - Turn-Based") == "rpg_turnbased"

    def test_multiple_spaces(self):
        assert normalize_tag("  Single   Player  ") == "single_player"

    def test_leaking_trailing_underscore(self):
        assert normalize_tag("Indie_Studio_") == "indie_studio"

    def test_empty_string(self):
        assert normalize_tag("") == ""

    def test_only_special_chars(self):
        assert normalize_tag("---!!!---") == ""


# ── sanitize_filename ────────────────────────────────────────────

class TestSanitizeFilename:
    """Тесты санитизации имён файлов."""

    def test_normal_name(self):
        assert sanitize_filename("Half-Life 2") == "Half-Life 2"

    def test_invalid_chars_removed(self):
        """/:*?"<>|#^[] должны удаляться."""
        result = sanitize_filename('Game: "Epic" <2024> [GOTY] #1')
        assert "/" not in result
        assert ":" not in result
        assert '"' not in result

    def test_multiple_spaces_collapsed(self):
        assert sanitize_filename("Some   Game    Name") == "Some Game Name"

    def test_empty_fallback(self):
        """Если все символы удалены — возвращаем исходное имя."""
        # Все символы из invalid set → fallback на str(name)
        result = sanitize_filename("/// ::: ???")  # не все из invalid, но проверим
        assert len(result) > 0


# ── parse_frontmatter ────────────────────────────────────────────

class TestParseFrontmatter:
    """Тесты парсинга YAML frontmatter."""

    def test_basic(self, tmp_path):
        md = tmp_path / "test.md"
        md.write_text("""---
title: Half-Life 2
playtime: 45.2
steamId: 220
---

## Описание
""", encoding="utf-8")
        result = parse_frontmatter(md)
        assert result is not None
        assert result["title"] == "Half-Life 2"
        assert result["playtime"] == "45.2"
        assert result["steamId"] == "220"

    def test_no_frontmatter(self, tmp_path):
        md = tmp_path / "test.md"
        md.write_text("## Описание\nБез frontmatter.", encoding="utf-8")
        result = parse_frontmatter(md)
        assert result is None

    def test_list_items_skipped(self, tmp_path):
        """Списки (category: - games) должны пропускаться."""
        md = tmp_path / "test.md"
        md.write_text("""---
title: Test
category:
  - games
  - rpg
steamId: 123
---
""", encoding="utf-8")
        result = parse_frontmatter(md)
        assert result is not None
        assert result["title"] == "Test"
        assert result["steamId"] == "123"
        # category: (пустое значение) парсится, но элементы списка пропускаются
        assert result.get("category") == ""

    def test_quoted_values_stripped(self, tmp_path):
        md = tmp_path / "test.md"
        md.write_text("""---
title: "Half-Life 2"
playtime: '45.2'
---
""", encoding="utf-8")
        result = parse_frontmatter(md)
        assert result["title"] == "Half-Life 2"


# ── update_frontmatter ───────────────────────────────────────────

class TestUpdateFrontmatter:
    """Тесты обновления frontmatter."""

    def test_updates_existing_field(self, tmp_path):
        md = tmp_path / "test.md"
        md.write_text("""---
title: Half-Life 2
playtime: 45.0
last_played: 2024-01-01
---
""", encoding="utf-8")

        changed = update_frontmatter(md, {"playtime": "50.0"})
        assert changed is True

        text = md.read_text(encoding="utf-8")
        assert "playtime: 50.0" in text

    def test_no_changes(self, tmp_path):
        md = tmp_path / "test.md"
        md.write_text("""---
title: Half-Life 2
playtime: 45.0
---
""", encoding="utf-8")

        changed = update_frontmatter(md, {"playtime": "45.0"})
        assert changed is False

    def test_multiple_fields(self, tmp_path):
        md = tmp_path / "test.md"
        md.write_text("""---
title: Half-Life 2
playtime: 45.0
last_played: 2024-01-01
updated: 2024-01-01T00:00
---
""", encoding="utf-8")

        changed = update_frontmatter(md, {
            "playtime": "50.0",
            "last_played": "2024-06-15",
            "updated": "2024-06-15T12:00",
        })
        assert changed is True

        text = md.read_text(encoding="utf-8")
        assert "playtime: 50.0" in text
        assert "last_played: 2024-06-15" in text
        assert "updated: 2024-06-15T12:00" in text


# ── build_steamid_index ───────────────────────────────────────────

class TestBuildSteamIdIndex:
    """Тесты построения индекса steamId → Path."""

    def test_found(self, tmp_path):
        games_dir = tmp_path / "games"
        games_dir.mkdir()

        note1 = games_dir / "Half-Life 2.md"
        note1.write_text("""---
title: Half-Life 2
steamId: 220
---
""", encoding="utf-8")

        note2 = games_dir / "Portal 2.md"
        note2.write_text("""---
title: Portal 2
steamId: 620
---
""", encoding="utf-8")

        index = build_steamid_index(games_dir)
        assert len(index) == 2
        assert index["220"] == note1
        assert index["620"] == note2

    def test_not_found(self, tmp_path):
        games_dir = tmp_path / "games"
        games_dir.mkdir()

        note = games_dir / "Half-Life 2.md"
        note.write_text("""---
title: Half-Life 2
steamId: 220
---
""", encoding="utf-8")

        index = build_steamid_index(games_dir)
        assert index.get("999") is None


# ── normalize_release_date ────────────────────────────────────────

class TestNormalizeReleaseDate:
    """Тесты нормализации даты релиза."""

    def test_already_normalized(self):
        assert normalize_release_date("2012-05-07") == "2012-05-07"

    def test_empty_string(self):
        assert normalize_release_date("") == ""

    def test_russian_full_month(self):
        # "7 мая. 2012 г." → "2012-05-07"
        assert normalize_release_date("7 мая. 2012 г.") == "2012-05-07"

    def test_russian_short_month(self):
        # "13 ноя. 2009 г." → "2009-11-13"
        assert normalize_release_date("13 ноя. 2009 г.") == "2009-11-13"

    def test_russian_january(self):
        # "15 января. 2024 г." → "2024-01-15"
        assert normalize_release_date("15 января. 2024 г.") == "2024-01-15"

    def test_russian_december(self):
        # "25 декабря. 2023 г." → "2023-12-25"
        assert normalize_release_date("25 декабря. 2023 г.") == "2023-12-25"

    def test_single_digit_day(self):
        # "7 мар. 2018 г." → "2018-03-07" (день дополняется нулём)
        assert normalize_release_date("7 мар. 2018 г.") == "2018-03-07"

    def test_unparseable_returns_original(self):
        # Нераспознанный формат — возвращаем как есть
        result = normalize_release_date("Coming soon")
        assert result == "Coming soon"

    def test_none_like_empty(self):
        # Пустая строка после strip
        assert normalize_release_date("   ") == ""


# ── GameDetails ───────────────────────────────────────────────────

class TestGameDetails:
    """Тесты DTO GameDetails."""

    def test_defaults(self):
        gd = GameDetails()
        assert gd.short_description == ""
        assert gd.release_date == ""
        assert gd.genre is None
        assert gd.tags is None
        assert gd.positive == 0
        assert gd.negative == 0

    def test_with_values(self):
        gd = GameDetails(
            short_description="Описание игры",
            release_date="2024-01-01",
            genre=["Action", "RPG"],
            tags=["action", "rpg"],
            positive=1500,
            negative=200,
        )
        assert gd.short_description == "Описание игры"
        assert len(gd.genre) == 2
        assert gd.positive == 1500


class TestUpdateFrontmatterRegression:
    """Регрессия: замена только в frontmatter, не во всех одинаковых строках."""

    def test_same_line_in_body_untouched(self, tmp_path):
        md = tmp_path / "dup.md"
        md.write_text("""---
title: Test Game
playtime: 45.0
---

## Описание
Упоминание playtime: 45.0 в тексте должно остаться.
""", encoding="utf-8")

        changed = update_frontmatter(md, {"playtime": "50.0"})
        assert changed is True

        text = md.read_text(encoding="utf-8")
        assert text.count("playtime: 50.0") == 1  # только frontmatter
        assert "Упоминание playtime: 45.0 в тексте" in text  # тело не тронуто
