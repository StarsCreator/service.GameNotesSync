"""Unit-тесты для updater.py."""

from src.updater import (
    SteamGame,
    GameDetails,
    parse_frontmatter,
    update_frontmatter,
)

# ── SteamGame ────────────────────────────────────────────────────
# ── normalize_tag ────────────────────────────────────────────────
# ── sanitize_filename ────────────────────────────────────────────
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
# ── normalize_release_date ────────────────────────────────────────
# ── GameDetails ───────────────────────────────────────────────────

class TestGameDetails:
    """Тесты DTO GameDetails (только рейтинг)."""

    def test_defaults(self):
        gd = GameDetails()
        assert gd.positive == 0
        assert gd.negative == 0

    def test_with_values(self):
        gd = GameDetails(positive=1500, negative=200)
        assert gd.positive == 1500
        assert gd.negative == 200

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
