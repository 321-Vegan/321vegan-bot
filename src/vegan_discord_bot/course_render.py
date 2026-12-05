"""A day of the Parcours 321 Vegan, as Discord messages.

The content is the app's: one JSON per week, from the API
(`/veganuary-weeks/`), see `veganuary_content.dart` in 321vegan-app for its
shape. What Discord can't show (the app's own illustrations, links to its
pages that download files) is left out, as are the types this version
doesn't know.
"""

import re
from dataclasses import dataclass, field
from urllib.parse import urlparse


MESSAGE_LIMIT = 2000
THREAD_NAME_LIMIT = 100
POLL_QUESTION_LIMIT = 300
POLL_ANSWER_LIMIT = 55
POLL_ANSWERS_MAX = 10

COURSE_NAME = "Parcours 321 Vegan"

# App links that only make sense in the app (files to download)
APP_ONLY_TARGETS = {"download_answers", "download_recipes"}

DAY_EMOJIS = {
    "recipe": "🍽️",
    "supplement": "💊",
    "book": "📚",
    "cart": "🛒",
    "cow": "🐄",
    "egg": "🥚",
    "honey": "🍯",
    "plate": "🍽️",
    "label": "🏷️",
    "outside": "🌳",
    "people": "🧑‍🤝‍🧑",
    "travel": "✈️",
    "support": "🤝",
    "sport": "💪",
    "zoo": "🦁",
    "clothing": "👕",
    "tourism": "🧳",
    "ecology": "🌍",
    "cosmetics": "🧴",
    "farming": "🚜",
    "pets": "🐶",
    "media": "📺",
    "shelter": "🏡",
    "dove": "🕊️",
    "family": "👨‍👩‍👧",
    "app": "📱",
    "finish": "🏁",
}


@dataclass(frozen=True)
class Text:
    text: str


@dataclass(frozen=True)
class Image:
    url: str
    caption: str | None = None


@dataclass(frozen=True)
class Quiz:
    question: str
    # (text, "right" | "partial" | "wrong")
    choices: tuple[tuple[str, str], ...]
    explanation: str

    @property
    def fits_poll(self) -> bool:
        return (
            discord_length(self.question) <= POLL_QUESTION_LIMIT
            and 2 <= len(self.choices) <= POLL_ANSWERS_MAX
            and all(
                discord_length(text) <= POLL_ANSWER_LIMIT
                for text, _ in self.choices
            )
        )


Part = Text | Image | Quiz


@dataclass(frozen=True)
class OutgoingMessage:
    content: str | None = None
    image: Image | None = None
    poll: Quiz | None = None


@dataclass(frozen=True)
class DayPost:
    number: int
    total: int
    title: str
    starter: str
    starter_image: str | None
    thread_name: str
    messages: list[OutgoingMessage] = field(default_factory=list)


def starter_marker(number: int) -> str:
    """First line of a day's message in the channel: how the bot knows which
    day it posted last (see `parse_starter`). Never change it while a cycle
    runs."""
    return f"**{COURSE_NAME} · Jour {number}/"


_STARTER = re.compile(rf"^\*\*{re.escape(COURSE_NAME)} · Jour (\d+)/")

# First lines of the messages ending a cycle, after its last day or with
# `/parcours-arreter`: nothing more is posted until `/parcours-publier`
CYCLE_END_MARKER = f"🎉 **C'est la fin du {COURSE_NAME}**"
STOP_MARKER = f"⏸️ **Pause · {COURSE_NAME}**"


def stop_message() -> str:
    return f"{STOP_MARKER}\nLe parcours fait une pause : il reprendra bientôt ici."


# End of the first line of a test cycle's days: one a minute, not a morning
TEST_TAG = "🧪 Test"


def is_test_starter(content: str) -> bool:
    return content.split("\n", 1)[0].endswith(TEST_TAG)


def parse_starter(content: str) -> int | None:
    """The day a message of the channel starts, None for another one."""
    match = _STARTER.match(content)
    return int(match.group(1)) if match else None


def cycle_end_message(total: int) -> str:
    return (
        f"{CYCLE_END_MARKER}\n"
        f"Les {total} jours du parcours sont terminés : merci à toutes celles "
        "et ceux qui l'ont suivi ! 💚\n"
        "Les fils restent ouverts pour continuer d'en discuter :) "
    )


def image_url(src: str | None, storage_url: str | None) -> str | None:
    """Like `veganuaryImageUrl` in the app: an image of the bucket gets the
    storage's address; the app's own illustrations (`lib/...`) aren't
    reachable from Discord."""
    if not src or src.startswith("lib/"):
        return None
    if src.startswith("http"):
        return src
    if not storage_url:
        return None
    return f"{storage_url.rstrip('/')}/{src.lstrip('/')}"


def link_label(url: str) -> str:
    """Like `linkLabel` in the app: "@account" for Instagram, the site
    otherwise."""
    parsed = urlparse(url)
    host = (parsed.hostname or url).removeprefix("www.")
    if host != "instagram.com":
        return host
    account = next((part for part in parsed.path.split("/") if part), "")
    return f"@{account}" if account else "Instagram"


def _link(label: str, url: str) -> str:
    # <url>: no preview card under the message
    return f"[{label}](<{url}>)"


def _quote(text: str, prefix: str = "") -> str:
    lines = f"{prefix}{text}".splitlines() or [""]
    return "\n".join(f"> {line}" for line in lines)


def _bullets(items: list[str]) -> str:
    return "\n".join(f"- {item}" for item in items)


def _sources(sources: list[dict]) -> list[Part]:
    lines = [
        f"-# [{index}] {_link(source['label'], source['url'])}"
        for index, source in enumerate(sources, start=1)
        if source.get("label") and source.get("url")
    ]
    return [Text("\n".join(["-# Sources", *lines]))] if lines else []


def _grid_links(item: dict) -> str:
    links = []
    for link in item.get("links") or []:
        if isinstance(link, str):
            links.append(_link(link_label(link), link))
        elif isinstance(link, dict) and link.get("url"):
            url = link["url"]
            links.append(_link(link.get("label") or link_label(url), url))
    return " · ".join(links)


def _grid(block: dict, storage_url: str | None) -> list[Part]:
    items = [item for item in block.get("items") or [] if item.get("label")]
    if not any(item.get("details") for item in items):
        lines = []
        for item in items:
            emoji = f"{item['emoji']} " if item.get("emoji") else ""
            line = f"- {emoji}**{item['label']}**"
            if item.get("text"):
                line += f" : {item['text']}"
            links = _grid_links(item)
            if links:
                line += f" ({links})"
            lines.append(line)
        return [Text("\n".join(lines))] if lines else []

    # Cards to open in the app: each one in full
    parts: list[Part] = []
    for item in items:
        emoji = f"{item['emoji']} " if item.get("emoji") else ""
        lines = [f"### {emoji}{item['label']}"]
        if item.get("text"):
            lines.append(item["text"])
        links = _grid_links(item)
        if links:
            lines.append(links)
        parts.append(Text("\n".join(lines)))
        details = item.get("details")
        if details:
            title = details.get("title")
            if title and title != item["label"]:
                parts.append(Text(f"**{title}**"))
            parts.extend(_blocks(details.get("blocks") or [], storage_url))
            parts.extend(_sources(details.get("sources") or []))
    return parts


def _blocks(blocks: list[dict], storage_url: str | None) -> list[Part]:
    parts: list[Part] = []
    for block in blocks:
        kind = block.get("type")
        if kind == "text" and block.get("text"):
            parts.append(Text(block["text"]))
        elif kind == "bullets" and block.get("items"):
            parts.append(Text(_bullets(block["items"])))
        elif kind == "image":
            url = image_url(block.get("src"), storage_url)
            if url:
                parts.append(Image(url, block.get("caption")))
        elif kind == "callout" and block.get("text"):
            parts.append(Text(_quote(block["text"], "💡 ")))
        elif kind == "app_link" and block.get("label"):
            if block.get("target") in APP_ONLY_TARGETS:
                continue
            line = f"📱 Dans l'app 321 Vegan : **{block['label']}**"
            if block.get("text"):
                line += f"\n{block['text']}"
            parts.append(Text(_quote(line)))
        elif kind == "grid":
            parts.extend(_grid(block, storage_url))
    return parts


def _info(info: dict, storage_url: str | None, heading: str = "##") -> list[Part]:
    parts: list[Part] = []
    image = image_url(info.get("image"), storage_url)
    if image:
        parts.append(Image(image))
    if info.get("title"):
        parts.append(Text(f"{heading} {info['title']}"))
    parts.extend(_blocks(info.get("blocks") or [], storage_url))
    parts.extend(_sources(info.get("sources") or []))
    return parts


def _servings(value: object) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return f"{value} personne{'s' if value > 1 else ''}"
    if isinstance(value, str) and value:
        return value
    return None


def _recipe(step: dict, storage_url: str | None) -> list[Part]:
    lines = [f"## 🍽️ {step['title']}"]
    credit = step.get("credit")
    if credit and credit.get("name"):
        links = [
            _link(link_label(credit[key]), credit[key])
            for key in ("blog", "instagram")
            if credit.get(key)
        ]
        lines.append(f"-# Recette de {' · '.join([credit['name'], *links])}")
    parts: list[Part] = [Text("\n".join(lines))]
    image = image_url(step.get("image"), storage_url)
    if image:
        parts.append(Image(image))

    servings = _servings(step.get("servings"))
    ingredients = [f"**Ingrédients pour {servings}**" if servings else "**Ingrédients**"]
    loose: list[str] = []
    for entry in step.get("ingredients") or []:
        if isinstance(entry, str):
            loose.append(entry)
            continue
        if loose:
            ingredients.append(_bullets(loose))
            loose = []
        if entry.get("title"):
            ingredients.append(f"__{entry['title']}__")
        ingredients.append(_bullets(entry.get("items") or []))
    if loose:
        ingredients.append(_bullets(loose))
    parts.append(Text("\n".join(ingredients)))

    instructions = step.get("steps") or []
    if instructions:
        numbered = "\n".join(
            f"{index}. {text}" for index, text in enumerate(instructions, start=1)
        )
        parts.append(Text(f"**Préparation**\n{numbered}"))
    return parts


def _quiz(step: dict) -> list[Part]:
    choices = tuple(
        (choice["text"], choice.get("result") or "wrong")
        for choice in step.get("choices") or []
        if choice.get("text")
    )
    if not step.get("question") or not choices:
        return []
    return [Quiz(step["question"], choices, step.get("explanation") or "")]


def quiz_question_text(quiz: Quiz) -> str:
    """The quiz without a poll (a question or an answer too long for one)."""
    letters = "🇦🇧🇨🇩🇪🇫🇬🇭🇮🇯🇰🇱🇲🇳🇴🇵"
    lines = [f"## ❓ {quiz.question}"]
    lines += [
        f"{letters[index]} {text}"
        for index, (text, _) in enumerate(quiz.choices[: len(letters)])
    ]
    return "\n".join(lines)


def quiz_answer_text(quiz: Quiz) -> str:
    """The answer, hidden behind spoilers: a spoiler per line, so it stays
    whole when a long message is cut."""
    lines = [f"✅ {text}" for text, result in quiz.choices if result == "right"]
    lines += [
        f"🟡 {text} (à moitié juste)"
        for text, result in quiz.choices
        if result == "partial"
    ]
    lines += [line for line in quiz.explanation.splitlines() if line.strip()]
    hidden = "\n".join(f"||{line}||" for line in lines)
    return f"**La réponse** (cliquez pour la découvrir) :\n{hidden}"


def _myth(myth: dict, storage_url: str | None) -> list[Part]:
    parts: list[Part] = [
        Text(f"## 🤔 Idée reçue du jour\n> « {myth['label']} »")
    ]
    parts.extend(_info(myth.get("answer") or {}, storage_url, heading="###"))
    return parts


def _recap(cards: list[dict]) -> list[Part]:
    sections = []
    for card in cards:
        if not card.get("title"):
            continue
        emoji = f"{card['emoji']} " if card.get("emoji") else ""
        section = f"**{emoji}{card['title']}**"
        if card.get("bullets"):
            section += f"\n{_bullets(card['bullets'])}"
        sections.append(section)
    if not sections:
        return []
    return [Text("\n\n".join(["## 📝 À retenir", *sections]))]


def day_myth(week: dict, day: dict) -> dict | None:
    """The idée reçue of the day. In the app, each day the user picks one
    not answered yet among the week's (as many as its days); here, the
    week's n-th day gets its n-th."""
    myths = [myth for myth in week.get("myths") or [] if myth.get("label")]
    numbers = [other.get("number") for other in week.get("days") or []]
    index = numbers.index(day.get("number")) if day.get("number") in numbers else -1
    return myths[index] if 0 <= index < len(myths) else None


def day_parts(week: dict, day: dict, storage_url: str | None) -> list[Part]:
    parts: list[Part] = []
    myth = None
    for step in day.get("steps") or []:
        kind = step.get("type")
        if kind == "info":
            parts.extend(_info(step, storage_url))
        elif kind == "quiz":
            parts.extend(_quiz(step))
        elif kind == "recipe" and step.get("title"):
            parts.extend(_recipe(step, storage_url))
        elif kind == "myth":
            myth = day_myth(week, day)
            if myth:
                parts.extend(_myth(myth, storage_url))
    recap = list(day.get("recap") or [])
    if myth and myth.get("recap"):
        recap.append(myth["recap"])
    parts.extend(_recap(recap))
    return parts


def discord_length(text: str) -> int:
    """Length as Discord counts it, in UTF-16 units: some emojis count
    twice, so a message of 2000 characters in Python can be refused."""
    return len(text.encode("utf-16-le")) // 2


def _head(text: str, limit: int) -> str:
    """The longest start of [text] within [limit]."""
    head = text[:limit]
    while discord_length(head) > limit:
        head = head[:-1]
    return head


def split_text(text: str, limit: int = MESSAGE_LIMIT) -> list[str]:
    """[text] in pieces of at most [limit] characters, cut between
    paragraphs, else between lines, else anywhere."""
    pieces: list[str] = []
    current = ""

    def add(chunk: str, separator: str) -> None:
        nonlocal current
        candidate = f"{current}{separator}{chunk}" if current else chunk
        if discord_length(candidate) <= limit:
            current = candidate
            return
        if current:
            pieces.append(current)
        current = chunk

    for paragraph in text.split("\n\n"):
        if discord_length(paragraph) <= limit:
            add(paragraph, "\n\n")
            continue
        for line in paragraph.split("\n"):
            while discord_length(line) > limit:
                head = _head(line, limit)
                add(head, "\n")
                line = line[len(head):]
            add(line, "\n")
    if current:
        pieces.append(current)
    return pieces


def pack(parts: list[Part]) -> list[OutgoingMessage]:
    """As few messages as possible, in order: text runs together, an image
    goes under the text before it, a quiz is a poll of its own."""
    messages: list[OutgoingMessage] = []
    buffer: list[str] = []

    def flush(image: Image | None = None) -> None:
        text = "\n\n".join(buffer)
        buffer.clear()
        chunks = split_text(text) if text else []
        if image is None:
            messages.extend(OutgoingMessage(content=chunk) for chunk in chunks)
            return
        messages.extend(OutgoingMessage(content=chunk) for chunk in chunks[:-1])
        messages.append(
            OutgoingMessage(content=chunks[-1] if chunks else None, image=image)
        )

    for part in parts:
        if isinstance(part, Text):
            buffer.append(part.text)
        elif isinstance(part, Image):
            flush(part)
        elif isinstance(part, Quiz):
            if part.fits_poll:
                flush()
                messages.append(OutgoingMessage(poll=part))
            else:
                buffer.append(quiz_question_text(part))
            buffer.append(quiz_answer_text(part))
    flush()
    return messages


def day_title(week: dict, day: dict) -> str:
    """Days have no title of their own: their first page's."""
    for step in day.get("steps") or []:
        if step.get("type") in ("info", "recipe") and step.get("title"):
            return step["title"]
    myth = day_myth(week, day)
    if myth:
        return myth["label"]
    return week.get("title") or f"Jour {day.get('number')}"


def _first_image(week: dict, day: dict, storage_url: str | None) -> str | None:
    for step in day.get("steps") or []:
        candidates = [step.get("image")]
        candidates += [
            block.get("src")
            for block in step.get("blocks") or []
            if block.get("type") == "image"
        ]
        for src in candidates:
            url = image_url(src, storage_url)
            if url:
                return url
    return image_url(week.get("cover_image"), storage_url)


def find_day(weeks: list[dict], number: int) -> tuple[dict, dict] | None:
    for week in weeks:
        for day in week.get("days") or []:
            if day.get("number") == number:
                return week, day
    return None


def total_days(weeks: list[dict]) -> int:
    return max(
        (day.get("number") or 0 for week in weeks for day in week.get("days") or []),
        default=0,
    )


def render_day(
    weeks: list[dict],
    number: int,
    storage_url: str | None,
    *,
    test: bool = False,
) -> DayPost | None:
    """With [test], the day of a test cycle (see `is_test_starter`)."""
    found = find_day(weeks, number)
    if found is None:
        return None
    week, day = found
    total = total_days(weeks)
    title = day_title(week, day)
    emoji = DAY_EMOJIS.get(day.get("icon") or "", "🌱")
    first_line = f"{starter_marker(number)}{total}** {emoji}"
    if test:
        first_line += f" {TEST_TAG}"
    lines = [first_line, f"## {title}"]
    if week.get("title"):
        lines.append(f"-# Semaine {week.get('number')} · {week['title']}")
    lines.append(
        "Le contenu du jour est dans le fil : lisez-le, puis venez en "
        "discuter ! 💬"
    )
    thread_name = f"{'🧪 ' if test else ''}Jour {number} · {title}"
    if discord_length(thread_name) > THREAD_NAME_LIMIT:
        thread_name = _head(thread_name, THREAD_NAME_LIMIT - 1) + "…"
    return DayPost(
        number=number,
        total=total,
        title=title,
        starter="\n".join(lines),
        starter_image=_first_image(week, day, storage_url),
        thread_name=thread_name,
        messages=pack(day_parts(week, day, storage_url)),
    )
