import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
from pydantic import SecretStr

from vegan_discord_bot.config import Settings
from vegan_discord_bot.course import CoursePublisher, PublishResult, course_day
from vegan_discord_bot.course_render import starter_marker


BOT_ID = 42


def settings():
    return Settings(
        DISCORD_BOT_TOKEN=SecretStr("discord-token"),
        DISCORD_APPLICATION_ID=1,
        DISCORD_COURSE_CHANNEL_ID=7,
        S3_STORAGE_URL="https://storage.test",
        VEGAN_API_BASE_URL="https://api.test",
        VEGAN_API_EMAIL="bot@example.com",
        VEGAN_API_PASSWORD=SecretStr("password"),
    )


def weeks():
    return [
        {
            "number": 1,
            "title": "L'amorce",
            "myths": [],
            "days": [
                {
                    "number": 1,
                    "steps": [
                        {
                            "type": "quiz",
                            "question": "Vrai ?",
                            "choices": [{"text": "Oui", "result": "right"}, {"text": "Non"}],
                            "explanation": "Oui.",
                        },
                        {
                            "type": "info",
                            "title": "Bienvenue",
                            "blocks": [{"type": "text", "text": "Bonjour"}],
                        },
                    ],
                }
            ],
        }
    ]


def fake_channel(history=()):
    thread = SimpleNamespace(send=AsyncMock())
    starter = SimpleNamespace(create_thread=AsyncMock(return_value=thread))
    channel = MagicMock(spec=discord.TextChannel)
    channel.send = AsyncMock(return_value=starter)

    def history_call(**kwargs):
        async def iterate():
            for message in history:
                yield message

        return iterate()

    channel.history = MagicMock(side_effect=history_call)
    return channel, starter, thread


def publisher(channel):
    bot = SimpleNamespace(
        get_channel=lambda channel_id: channel,
        user=SimpleNamespace(id=BOT_ID),
    )
    return CoursePublisher(bot=bot, settings=settings(), api_client=AsyncMock())


class CourseDayTestCase(unittest.TestCase):
    def test_course_day(self):
        opens_at = date(2027, 1, 1)

        assert course_day(date(2026, 12, 31), opens_at) is None
        assert course_day(date(2027, 1, 1), opens_at) == 1
        assert course_day(date(2027, 1, 31), opens_at) == 31
        assert course_day(date(2027, 1, 1), None) is None


class PublishTestCase(unittest.IsolatedAsyncioTestCase):
    async def test_posts_the_starter_a_thread_and_the_content(self):
        channel, starter, thread = fake_channel()

        result = await publisher(channel).publish(1, weeks())

        assert result == PublishResult.POSTED
        assert channel.send.await_args.args[0].startswith(starter_marker(1))
        starter.create_thread.assert_awaited_once()
        assert starter.create_thread.await_args.kwargs["name"] == "Jour 1 · Bienvenue"
        first, second = thread.send.await_args_list
        poll = first.kwargs["poll"]
        assert isinstance(poll, discord.Poll)
        assert [answer.text for answer in poll.answers] == ["Oui", "Non"]
        assert "||✅ Oui||" in second.args[0]
        assert "## Bienvenue\n\nBonjour" in second.args[0]

    async def test_a_day_already_posted_is_not_posted_again(self):
        mine = SimpleNamespace(
            author=SimpleNamespace(id=BOT_ID),
            content=f"{starter_marker(1)}31** 🌱",
        )
        channel, _, _ = fake_channel(history=[mine])

        result = await publisher(channel).publish(1, weeks())

        assert result == PublishResult.ALREADY_POSTED
        channel.send.assert_not_awaited()

    async def test_someone_else_quoting_the_day_does_not_count(self):
        theirs = SimpleNamespace(
            author=SimpleNamespace(id=BOT_ID + 1),
            content=f"{starter_marker(1)}31**",
        )
        day_ten = SimpleNamespace(
            author=SimpleNamespace(id=BOT_ID),
            content=f"{starter_marker(10)}31**",
        )
        channel, _, _ = fake_channel(history=[theirs, day_ten])

        result = await publisher(channel).publish(1, weeks())

        assert result == PublishResult.POSTED

    async def test_missing_day(self):
        channel, _, _ = fake_channel()

        assert await publisher(channel).publish(5, weeks()) == PublishResult.MISSING_DAY
        channel.send.assert_not_awaited()

    async def test_publish_today_never_raises(self):
        channel, _, _ = fake_channel()
        course = publisher(channel)
        course.api_client.fetch_course.side_effect = RuntimeError("API down")

        assert await course.publish_today() is None

    async def test_nothing_before_the_course_opens(self):
        channel, _, _ = fake_channel()
        course = publisher(channel)
        course.api_client.fetch_course.return_value = (date(2999, 1, 1), weeks())

        assert await course.publish_today() is None
        channel.send.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
