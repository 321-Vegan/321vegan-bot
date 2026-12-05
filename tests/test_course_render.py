import unittest

from vegan_discord_bot.course_render import (
    MESSAGE_LIMIT,
    Image,
    OutgoingMessage,
    Quiz,
    Text,
    image_url,
    link_label,
    pack,
    render_day,
    split_text,
    starter_marker,
)


STORAGE = "https://storage.test/bucket"


def week_json():
    return {
        "number": 1,
        "title": "L'amorce",
        "cover_image": "veganuary/cover.webp",
        "myths": [
            {
                "id": "proteins",
                "label": "On manque de protéines",
                "answer": {
                    "title": "Les protéines végétales suffisent",
                    "blocks": [{"type": "text", "text": "Les **légumineuses**."}],
                    "sources": [{"label": "ANSES", "url": "https://anses.fr/x"}],
                },
                "recap": {"emoji": "💪", "title": "Protéines", "bullets": ["Lentilles"]},
            },
            {
                "id": "b12",
                "label": "La B12, c'est inutile",
                "answer": {"title": "La B12", "blocks": []},
            },
        ],
        "days": [
            {
                "number": 1,
                "icon": "cart",
                "steps": [
                    {
                        "type": "quiz",
                        "question": "Combien de protéines ?",
                        "choices": [
                            {"text": "Beaucoup", "result": "right"},
                            {"text": "Un peu", "result": "partial"},
                            {"text": "Aucune"},
                        ],
                        "explanation": "Les **lentilles** en ont.\nLe tofu aussi.",
                    },
                    {
                        "type": "info",
                        "title": "Faire ses courses",
                        "image": "lib/assets/images/characters/cow-ok.webp",
                        "blocks": [
                            {"type": "text", "text": "Premier paragraphe [1]."},
                            {"type": "bullets", "items": ["Pois", "Riz"]},
                            {
                                "type": "image",
                                "src": "veganuary/rayon.webp",
                                "caption": "Un rayon",
                            },
                            {"type": "callout", "text": "Astuce"},
                            {
                                "type": "app_link",
                                "label": "Scanner un produit",
                                "target": "scanner",
                            },
                            {
                                "type": "app_link",
                                "label": "Télécharger",
                                "target": "download_recipes",
                            },
                            {"type": "future_block", "text": "?"},
                            {
                                "type": "grid",
                                "items": [
                                    {
                                        "emoji": "🥫",
                                        "label": "Conserves",
                                        "text": "Pois chiches",
                                        "links": ["https://www.instagram.com/compte/"],
                                    }
                                ],
                            },
                        ],
                        "sources": [{"label": "Étude", "url": "https://example.org/a"}],
                    },
                    {"type": "myth"},
                    {
                        "type": "recipe",
                        "title": "Tarte aux poireaux",
                        "servings": 4,
                        "credit": {
                            "name": "Camille · 321 Vegan",
                            "blog": "https://321vegan.fr",
                        },
                        "ingredients": [
                            {"title": "Pour la pâte", "items": ["Farine"]},
                            "Poireaux",
                        ],
                        "steps": ["Couper", "Cuire"],
                    },
                    {"type": "future_step"},
                ],
                "recap": [{"emoji": "🛒", "title": "Courses", "bullets": ["Lentilles"]}],
            },
            {"number": 2, "icon": "egg", "steps": [{"type": "myth"}]},
        ],
    }


def all_text(post):
    return "\n\n".join(message.content or "" for message in post.messages)


class RenderDayTestCase(unittest.TestCase):
    def test_starter_and_thread(self):
        post = render_day([week_json()], 1, STORAGE)

        assert post.title == "Faire ses courses"
        assert post.thread_name == "Jour 1 · Faire ses courses"
        assert post.starter.startswith(starter_marker(1) + "2** 🛒")
        assert "-# Semaine 1 · L'amorce" in post.starter
        # The app's own illustration is skipped: the first bucket image
        assert post.starter_image == f"{STORAGE}/veganuary/rayon.webp"

    def test_content_in_order(self):
        post = render_day([week_json()], 1, STORAGE)
        text = all_text(post)

        assert post.messages[0].poll is not None
        assert "||✅ Beaucoup||" in text
        assert "||🟡 Un peu (à moitié juste)||" in text
        assert "||Les **lentilles** en ont.||\n||Le tofu aussi.||" in text
        expected_order = [
            "## Faire ses courses",
            "Premier paragraphe [1].",
            "- Pois\n- Riz",
            "> 💡 Astuce",
            "> 📱 Dans l'app 321 Vegan : **Scanner un produit**",
            "- 🥫 **Conserves** : Pois chiches ([@compte](<https://www.instagram.com/compte/>))",
            "-# [1] [Étude](<https://example.org/a>)",
            "## 🤔 Idée reçue du jour\n> « On manque de protéines »",
            "### Les protéines végétales suffisent",
            "## 🍽️ Tarte aux poireaux",
            "-# Recette de Camille · 321 Vegan · [321vegan.fr](<https://321vegan.fr>)",
            "**Ingrédients pour 4 personnes**\n__Pour la pâte__\n- Farine\n- Poireaux",
            "**Préparation**\n1. Couper\n2. Cuire",
            "## 📝 À retenir",
            "**🛒 Courses**\n- Lentilles",
            "**💪 Protéines**\n- Lentilles",
        ]
        positions = [text.index(piece) for piece in expected_order]
        assert positions == sorted(positions)
        assert "Télécharger" not in text
        assert "?" not in text.replace("Combien de protéines ?", "")

    def test_image_goes_under_the_text_before_it(self):
        post = render_day([week_json()], 1, STORAGE)
        with_image = next(m for m in post.messages if m.image is not None)

        assert with_image.image == Image(f"{STORAGE}/veganuary/rayon.webp", "Un rayon")
        assert with_image.content.endswith("- Pois\n- Riz")

    def test_myth_follows_the_day_in_the_week(self):
        post = render_day([week_json()], 2, STORAGE)

        assert post.title == "La B12, c'est inutile"
        assert "> « La B12, c'est inutile »" in all_text(post)

    def test_missing_day(self):
        assert render_day([week_json()], 3, STORAGE) is None

    def test_long_thread_name_is_cut(self):
        week = week_json()
        week["days"][0]["steps"][1]["title"] = "x" * 150

        post = render_day([week], 1, STORAGE)

        assert len(post.thread_name) == 100
        assert post.thread_name.endswith("…")


class PackTestCase(unittest.TestCase):
    def test_quiz_too_long_for_a_poll_is_text(self):
        quiz = Quiz("Question ?", (("x" * 60, "right"), ("Non", "wrong")), "")

        messages = pack([quiz])

        assert messages[0].poll is None
        assert messages[0].content.startswith("## ❓ Question ?\n🇦 " + "x" * 60)

    def test_text_is_cut_under_the_limit(self):
        paragraphs = [Text("a" * 900) for _ in range(5)]

        messages = pack(paragraphs)

        assert [len(m.content) for m in messages] == [1802, 1802, 900]

    def test_image_alone(self):
        assert pack([Image("https://x/y.webp")]) == [
            OutgoingMessage(image=Image("https://x/y.webp"))
        ]


class SplitTextTestCase(unittest.TestCase):
    def test_counts_like_discord(self):
        # 🐄 is one character in Python, two for Discord
        text = "🐄" * 1500

        pieces = split_text(text)

        assert [len(piece) for piece in pieces] == [1000, 500]

    def test_paragraphs_counted_like_discord(self):
        text = "a" * 1999 + "\n\n" + "🐄"

        assert split_text("🐄" + "a" * 1999) == ["🐄" + "a" * 1998, "a"]
        assert split_text(text) == ["a" * 1999, "🐄"]

    def test_long_line_is_cut_anywhere(self):
        pieces = split_text("b" * (MESSAGE_LIMIT * 2 + 10))

        assert [len(piece) for piece in pieces] == [MESSAGE_LIMIT, MESSAGE_LIMIT, 10]

    def test_long_paragraph_is_cut_between_lines(self):
        text = "\n".join(["c" * 1500, "d" * 1500])

        assert split_text(text) == ["c" * 1500, "d" * 1500]


class HelpersTestCase(unittest.TestCase):
    def test_image_url(self):
        assert image_url("lib/assets/a.webp", STORAGE) is None
        assert image_url("https://x/a.webp", STORAGE) == "https://x/a.webp"
        assert image_url("veganuary/a.webp", STORAGE + "/") == f"{STORAGE}/veganuary/a.webp"
        assert image_url("veganuary/a.webp", None) is None

    def test_link_label(self):
        assert link_label("https://www.thegreenquest.org/blog") == "thegreenquest.org"
        assert link_label("https://www.instagram.com/the_greenquest/") == "@the_greenquest"
        assert link_label("https://instagram.com/") == "Instagram"


if __name__ == "__main__":
    unittest.main()
