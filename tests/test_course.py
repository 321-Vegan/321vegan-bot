import unittest
from datetime import date, datetime, time, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import discord
from pydantic import SecretStr

from vegan_discord_bot.config import Settings
from vegan_discord_bot.course import (
    END_OF_CYCLE,
    NOT_RUNNING,
    CoursePublisher,
    LastPost,
    PublishResult,
    next_post,
    post_times,
)
from vegan_discord_bot.course_render import (
    CYCLE_END_MARKER,
    STOP_MARKER,
    TEST_TAG,
    parse_starter,
    starter_marker,
)


BOT_ID = 42
PARIS = ZoneInfo("Europe/Paris")
TODAY = date(2027, 1, 10)


def settings(**overrides):
    return Settings(
        DISCORD_BOT_TOKEN=SecretStr("discord-token"),
        DISCORD_APPLICATION_ID=1,
        DISCORD_COURSE_CHANNEL_ID=7,
        **overrides,
        S3_STORAGE_URL="https://storage.test",
        VEGAN_API_BASE_URL="https://api.test",
        VEGAN_API_EMAIL="bot@example.com",
        VEGAN_API_PASSWORD=SecretStr("password"),
    )


def day(number, title):
    return {
        "number": number,
        "steps": [
            {
                "type": "quiz",
                "question": "Vrai ?",
                "choices": [{"text": "Oui", "result": "right"}, {"text": "Non"}],
                "explanation": "Oui.",
            },
            {
                "type": "info",
                "title": title,
                "blocks": [{"type": "text", "text": "Bonjour"}],
            },
        ],
    }


def weeks():
    """A course of 3 days."""
    return [
        {
            "number": 1,
            "title": "L'amorce",
            "myths": [],
            "days": [day(1, "Bienvenue"), day(2, "Les courses"), day(3, "La fin")],
        }
    ]


def message(content, *, author=BOT_ID, on=TODAY - timedelta(days=1), thread=None):
    return SimpleNamespace(
        author=SimpleNamespace(id=author),
        content=content,
        created_at=datetime.combine(on, time(7, 0), tzinfo=timezone.utc),
        thread=thread,
        delete=AsyncMock(),
    )


def starter(number, *, thread=True, **kwargs):
    return message(
        f"{starter_marker(number)}3** 🌱\n## Titre",
        thread=SimpleNamespace(id=number) if thread else None,
        **kwargs,
    )


def fake_channel(history=()):
    thread = SimpleNamespace(
        send=AsyncMock(), id=99, jump_url="https://discord.com/channels/1/99"
    )
    posted = SimpleNamespace(id=98, create_thread=AsyncMock(return_value=thread))
    channel = MagicMock(spec=discord.TextChannel)
    channel.send = AsyncMock(return_value=posted)

    def history_call(**kwargs):
        async def iterate():
            for item in history:
                yield item

        return iterate()

    channel.history = MagicMock(side_effect=history_call)
    return channel, posted, thread


def publisher(channel, *, real_clock=False):
    bot = SimpleNamespace(
        get_channel=lambda channel_id: channel,
        user=SimpleNamespace(id=BOT_ID),
    )
    course = CoursePublisher(bot=bot, settings=settings(), api_client=AsyncMock())
    course.api_client.fetch_course.return_value = weeks()
    if not real_clock:
        course._current_period = lambda test=False: TODAY
    return course


def sent_texts(channel):
    return [call.args[0] for call in channel.send.await_args_list]


class NextPostTestCase(unittest.TestCase):
    def test_not_started(self):
        assert next_post(None, TODAY, 31) is None

    def test_already_posted_today(self):
        assert next_post(LastPost(4, TODAY), TODAY, 31) is None

    def test_next_day(self):
        assert next_post(LastPost(4, TODAY - timedelta(days=1)), TODAY, 31) == 5

    def test_after_days_off_the_cycle_resumes_where_it_was(self):
        assert next_post(LastPost(4, TODAY - timedelta(days=5)), TODAY, 31) == 5

    def test_the_morning_after_the_last_day_the_cycle_ends(self):
        assert next_post(LastPost(31, TODAY - timedelta(days=1)), TODAY, 31) == END_OF_CYCLE

    def test_nothing_after_the_end_or_a_pause(self):
        assert next_post(LastPost(None, TODAY - timedelta(days=3)), TODAY, 31) is None


class HelpersTestCase(unittest.TestCase):
    def test_parse_starter(self):
        assert parse_starter(f"{starter_marker(12)}31** 🛒\n## Titre") == 12
        assert parse_starter("Jour 12") is None
        assert parse_starter(f"Coucou {starter_marker(12)}") is None

    def test_post_times_retry_the_same_day(self):
        assert post_times(time(8, 0), PARIS) == [
            time(8, 0, tzinfo=PARIS),
            time(9, 0, tzinfo=PARIS),
            time(10, 0, tzinfo=PARIS),
            time(12, 0, tzinfo=PARIS),
        ]
        assert post_times(time(22, 30), PARIS) == [
            time(22, 30, tzinfo=PARIS),
            time(23, 30, tzinfo=PARIS),
        ]


class PublishNextTestCase(unittest.IsolatedAsyncioTestCase):
    async def test_nothing_before_the_first_command(self):
        channel, _, _ = fake_channel(history=[message("Bonjour à tous")])

        assert await publisher(channel).publish_next(test=False) == NOT_RUNNING
        channel.send.assert_not_awaited()

    async def test_posts_the_day_after_the_last_one(self):
        channel, posted, thread = fake_channel(
            history=[message("Bravo !", author=7), starter(1)]
        )

        assert await publisher(channel).publish_next(test=False) == 2

        assert sent_texts(channel)[0].startswith(starter_marker(2))
        assert posted.create_thread.await_args.kwargs["name"] == "Jour 2 · Les courses"
        poll = thread.send.await_args_list[0].kwargs["poll"]
        assert [answer.text for answer in poll.answers] == ["Oui", "Non"]

    async def test_once_a_day(self):
        channel, _, _ = fake_channel(history=[starter(2, on=TODAY)])

        assert await publisher(channel).publish_next(test=False) is None
        channel.send.assert_not_awaited()

    async def test_after_the_last_day_ends_the_cycle_only(self):
        channel, _, _ = fake_channel(history=[starter(3)])

        assert await publisher(channel).publish_next(test=False) == END_OF_CYCLE

        (end,) = sent_texts(channel)
        assert end.startswith(CYCLE_END_MARKER)
        assert "Les 3 jours du parcours" in end

    async def test_nothing_after_the_end_of_a_cycle(self):
        channel, _, _ = fake_channel(history=[message(CYCLE_END_MARKER), starter(3)])

        assert await publisher(channel).publish_next(test=False) == NOT_RUNNING
        channel.send.assert_not_awaited()

    async def test_the_command_starts_the_next_cycle(self):
        ended, _, _ = fake_channel(history=[message(CYCLE_END_MARKER), starter(3)])

        assert await publisher(ended).publish(1, weeks()) == PublishResult.POSTED
        assert sent_texts(ended)[0].startswith(starter_marker(1))

        tomorrow, _, _ = fake_channel(history=[starter(1), message(CYCLE_END_MARKER)])
        assert await publisher(tomorrow).publish_next(test=False) == 2

    async def test_last_post_date_is_in_the_course_timezone(self):
        # 23:30 UTC on the 9th is already the 10th in Paris
        late = starter(1)
        late.created_at = datetime(2027, 1, 9, 23, 30, tzinfo=timezone.utc)
        channel, _, _ = fake_channel(history=[late])

        assert await publisher(channel).publish_next(test=False) is None

    async def test_never_raises(self):
        channel, _, _ = fake_channel(history=[starter(1)])
        course = publisher(channel)
        course.api_client.fetch_course.side_effect = RuntimeError("API down")

        assert await course.publish_next(test=False) is None


class HalfPostedDayTestCase(unittest.IsolatedAsyncioTestCase):
    async def test_a_day_without_its_thread_is_removed_to_be_posted_again(self):
        channel, posted, _ = fake_channel(history=[starter(2)])
        posted.delete = AsyncMock()
        posted.create_thread.side_effect = discord.HTTPException(
            SimpleNamespace(status=500, reason="Server Error"), "boom"
        )

        assert await publisher(channel).publish_next(test=False) is None

        posted.delete.assert_awaited_once_with()

    async def test_a_day_with_half_its_content_is_removed_with_its_thread(self):
        channel, posted, thread = fake_channel(history=[starter(2)])
        posted.delete = AsyncMock()
        thread.delete = AsyncMock()
        thread.send.side_effect = [None, discord.HTTPException(
            SimpleNamespace(status=500, reason="Server Error"), "boom"
        )]

        assert await publisher(channel).publish_next(test=False) is None

        thread.delete.assert_awaited_once_with()
        posted.delete.assert_awaited_once_with()


class RepairTestCase(unittest.IsolatedAsyncioTestCase):
    async def test_a_day_left_without_thread_is_posted_again(self):
        broken = starter(3, thread=False, on=TODAY)
        channel, posted, _ = fake_channel(history=[broken, starter(2)])

        assert await publisher(channel).publish_next(test=False) == 3

        broken.delete.assert_awaited_once_with()
        assert sent_texts(channel)[0].startswith(starter_marker(3))
        posted.create_thread.assert_awaited_once()

    async def test_the_start_check_does_not_delete_anything(self):
        broken = starter(3, thread=False)
        channel, _, _ = fake_channel(history=[broken])

        last = await publisher(channel)._last_post(channel)

        assert last.number == 3
        broken.delete.assert_not_awaited()


class PublishByHandTestCase(unittest.IsolatedAsyncioTestCase):
    async def test_starts_the_cycle(self):
        channel, _, _ = fake_channel()

        assert await publisher(channel).publish(1, weeks()) == PublishResult.POSTED
        assert sent_texts(channel)[0].startswith(starter_marker(1))

    async def test_same_day_twice_the_same_day(self):
        channel, _, _ = fake_channel(history=[starter(1, on=TODAY)])

        assert await publisher(channel).publish(1, weeks()) == PublishResult.ALREADY_POSTED
        channel.send.assert_not_awaited()

    async def test_restarts_the_cycle_from_another_day(self):
        channel, _, _ = fake_channel(history=[starter(2, on=TODAY)])

        assert await publisher(channel).publish(1, weeks()) == PublishResult.POSTED

    async def test_same_day_number_of_the_previous_cycle(self):
        channel, _, _ = fake_channel(history=[starter(1, on=TODAY - timedelta(days=3))])

        assert await publisher(channel).publish(1, weeks()) == PublishResult.POSTED

    async def test_missing_day(self):
        channel, _, _ = fake_channel()

        assert await publisher(channel).publish(5, weeks()) == PublishResult.MISSING_DAY
        channel.send.assert_not_awaited()


def trial_starter(number, seconds_ago):
    item = message(
        f"{starter_marker(number)}3** 🌱 {TEST_TAG}\n## Titre",
        thread=SimpleNamespace(id=number),
    )
    item.created_at = datetime.now(timezone.utc) - timedelta(seconds=seconds_ago)
    return item


class TestCycleTestCase(unittest.IsolatedAsyncioTestCase):
    async def test_a_day_a_minute(self):
        channel, posted, _ = fake_channel(history=[trial_starter(1, 61)])

        assert await publisher(channel, real_clock=True).publish_next(test=True) == 2

        first_line = sent_texts(channel)[0].split("\n")[0]
        assert first_line.startswith(starter_marker(2))
        assert first_line.endswith(TEST_TAG)
        assert posted.create_thread.await_args.kwargs["name"] == "🧪 Jour 2 · Les courses"

    async def test_once_a_minute(self):
        channel, _, _ = fake_channel(history=[trial_starter(1, 0)])

        assert await publisher(channel, real_clock=True).publish_next(test=True) is None
        channel.send.assert_not_awaited()

    async def test_the_cycle_ends_after_the_last_day(self):
        channel, _, _ = fake_channel(history=[trial_starter(3, 61)])

        assert await publisher(channel, real_clock=True).publish_next(test=True) == END_OF_CYCLE

    async def test_the_morning_loop_leaves_a_test_cycle_alone(self):
        channel, _, _ = fake_channel(history=[trial_starter(1, 3600 * 30)])

        assert await publisher(channel, real_clock=True).publish_next(test=False) == NOT_RUNNING
        channel.send.assert_not_awaited()

    async def test_the_test_loop_leaves_a_normal_cycle_alone(self):
        channel, _, _ = fake_channel(history=[starter(1)])

        assert await publisher(channel).publish_next(test=True) == NOT_RUNNING

    async def test_the_command_starts_the_test_loop(self):
        channel, _, _ = fake_channel()
        course = publisher(channel, real_clock=True)
        course._start_test_loop = MagicMock()

        assert await course.publish(1, weeks(), test=True) == PublishResult.POSTED

        assert sent_texts(channel)[0].split("\n")[0].endswith(TEST_TAG)
        course._start_test_loop.assert_called_once_with()

    async def test_the_test_loop_stops_when_no_test_cycle_runs(self):
        channel, _, _ = fake_channel(history=[message(CYCLE_END_MARKER)])
        course = publisher(channel, real_clock=True)
        course.test_loop.stop = MagicMock()

        await course._test_tick()

        course.test_loop.stop.assert_called_once_with()


class StopTestCase(unittest.IsolatedAsyncioTestCase):
    async def test_pause_message_stops_the_cycle(self):
        channel, _, _ = fake_channel()
        course = publisher(channel)

        assert await course.stop(delete=False) == 0
        assert sent_texts(channel)[0].startswith(STOP_MARKER)

        stopped, _, _ = fake_channel(history=[message(sent_texts(channel)[0]), starter(2)])
        assert await publisher(stopped).publish_next(test=False) == NOT_RUNNING
        stopped.send.assert_not_awaited()

    async def test_publish_by_hand_restarts_after_a_pause(self):
        channel, _, _ = fake_channel(history=[message(STOP_MARKER, on=TODAY)])

        assert await publisher(channel).publish(1, weeks()) == PublishResult.POSTED

    async def test_delete_removes_the_course_posts_and_their_threads(self):
        posts = [
            starter(2),
            message(CYCLE_END_MARKER),
            starter(1),
            message(STOP_MARKER),
        ]
        others = [message("Bravo", author=7), message("Autre chose du bot")]
        for item in posts + others:
            item.id = id(item)
            item.delete = AsyncMock()
        channel, _, _ = fake_channel(history=[posts[0], others[0], *posts[1:], others[1]])
        threads = {posts[0].id: SimpleNamespace(delete=AsyncMock())}
        channel.guild.get_thread = lambda thread_id: threads.get(thread_id)
        course = publisher(channel)
        course.bot.fetch_channel = AsyncMock(side_effect=discord.NotFound(
            SimpleNamespace(status=404, reason="Not Found"), "Unknown Channel"
        ))

        assert await course.stop(delete=True) == 4

        for item in posts:
            item.delete.assert_awaited_once()
        for item in others:
            item.delete.assert_not_awaited()
        threads[posts[0].id].delete.assert_awaited_once()
        channel.send.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
