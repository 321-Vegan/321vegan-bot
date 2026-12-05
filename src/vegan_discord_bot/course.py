"""The Parcours 321 Vegan on Discord: each morning, the day's message in the
course channel, a thread on it, and the day's content in the thread, where
people answer.

The course runs in cycles: started with `/parcours-publier`, it goes on
each morning with the next day; the morning after the last one, a message
ends the cycle, and nothing more is posted until the command starts the
next one. The bot keeps nothing: it reads the last message it posted in the
channel to know what comes next. With `test:True`, a test cycle: a day
every minute, its messages tagged so it goes on after a restart.
"""

import asyncio
import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import StrEnum

import discord
from discord import app_commands
from discord.ext import commands, tasks

from vegan_discord_bot.api_client import VeganApiClient, VeganApiError
from vegan_discord_bot.config import Settings
from vegan_discord_bot.course_render import (
    COURSE_NAME,
    CYCLE_END_MARKER,
    STOP_MARKER,
    OutgoingMessage,
    cycle_end_message,
    is_test_starter,
    parse_starter,
    render_day,
    stop_message,
    total_days,
)


log = logging.getLogger(__name__)

POLL_DURATION = timedelta(hours=24)
# A thread stays open for replies a week after its last message
THREAD_ARCHIVE_MINUTES = 10080
# How far back in the channel to look for the bot's last day
LAST_POST_LOOKUP_LIMIT = 1000
# Tried again later in the morning when the API or Discord fails at the
# posting time (nothing happens once the day is posted)
RETRY_AFTER_HOURS = (1, 2, 4)
# A test cycle: a day every minute
TEST_INTERVAL_MINUTES = 1


class PublishResult(StrEnum):
    POSTED = "POSTED"
    ALREADY_POSTED = "ALREADY_POSTED"
    MISSING_DAY = "MISSING_DAY"


class CourseChannelError(Exception):
    pass


END_OF_CYCLE = "END_OF_CYCLE"
NOT_RUNNING = "NOT_RUNNING"


@dataclass(frozen=True)
class LastPost:
    """The bot's last message in the channel: a day ([number]), or the end
    or pause of a cycle (None), the period it was posted in (see
    `CoursePublisher._period`) and whether it's from a test cycle."""

    number: int | None
    period: date | int
    test: bool = False


def next_post(
    last: LastPost | None,
    current: date | int,
    total: int,
) -> int | str | None:
    """What to post in the [current] period (today, or this minute for a
    test cycle): the next day, [END_OF_CYCLE] after the last one, None when
    no cycle runs (never started, ended or paused: the next starts with
    `/parcours-publier`) or something was already posted in the period."""
    if last is None or last.number is None or last.period >= current:
        return None
    if last.number >= total:
        return END_OF_CYCLE
    return last.number + 1


def post_times(post_time: time, timezone) -> list[time]:
    """The posting time, then the retries later the same day."""
    start = datetime.combine(date(2000, 1, 1), post_time)
    times = [post_time]
    for hours in RETRY_AFTER_HOURS:
        retry = start + timedelta(hours=hours)
        if retry.date() == start.date():
            times.append(retry.time())
    return [moment.replace(tzinfo=timezone) for moment in times]


def _hour(moment: time) -> str:
    return f"{moment.hour} h {moment.minute:02d}" if moment.minute else f"{moment.hour} h"


def _image_embed(url: str, caption: str | None = None) -> discord.Embed:
    embed = discord.Embed(description=caption) if caption else discord.Embed()
    embed.set_image(url=url)
    return embed


def _poll(message: OutgoingMessage) -> discord.Poll:
    poll = discord.Poll(question=message.poll.question, duration=POLL_DURATION)
    for text, _ in message.poll.choices:
        poll.add_answer(text=text)
    return poll


class CoursePublisher(commands.Cog):
    def __init__(
        self,
        *,
        bot: commands.Bot,
        settings: Settings,
        api_client: VeganApiClient,
    ) -> None:
        self.bot = bot
        self.settings = settings
        self.api_client = api_client
        self._lock = asyncio.Lock()
        self.daily = tasks.loop(
            time=post_times(
                settings.DISCORD_COURSE_POST_TIME,
                settings.course_timezone,
            )
        )(self._daily)
        self.daily.before_loop(self._catch_up)
        # Only while a test cycle runs (`/parcours-publier test:True`)
        self.test_loop = tasks.loop(minutes=TEST_INTERVAL_MINUTES)(self._test_tick)

    async def cog_load(self) -> None:
        self.daily.start()

    async def cog_unload(self) -> None:
        self.daily.cancel()
        self.test_loop.cancel()

    def _period(self, moment: datetime, test: bool) -> date | int:
        """One post per period: a day in the course's timezone, or a minute
        for a test cycle."""
        if test:
            return int(moment.timestamp() // (TEST_INTERVAL_MINUTES * 60))
        return moment.astimezone(self.settings.course_timezone).date()

    def _current_period(self, test: bool = False) -> date | int:
        return self._period(datetime.now(self.settings.course_timezone), test)

    def _schedule_text(self, test: bool) -> str:
        if test:
            return "chaque minute (cycle de test)"
        return f"chaque matin à {_hour(self.settings.DISCORD_COURSE_POST_TIME)}"

    async def _daily(self) -> None:
        await self.publish_next(test=False)

    async def _test_tick(self) -> None:
        if await self.publish_next(test=True) in (NOT_RUNNING, END_OF_CYCLE):
            self.test_loop.stop()

    def _start_test_loop(self) -> None:
        if not self.test_loop.is_running():
            log.info("Course test cycle: a day every minute")
            self.test_loop.start()

    async def _catch_up(self) -> None:
        """At start: a test cycle goes on; after the posting time (a
        restart, a deploy), today's day is posted now, unless it already
        was."""
        await self.bot.wait_until_ready()
        try:
            last = await self._last_post(await self._channel())
        except Exception:
            log.exception("Couldn't read the course channel")
            last = None
        if last is not None and last.test and last.number is not None:
            self._start_test_loop()
            return
        now = datetime.now(self.settings.course_timezone)
        if now.time() >= self.settings.DISCORD_COURSE_POST_TIME:
            await self.publish_next(test=False)

    async def publish_next(self, *, test: bool) -> int | str | None:
        """The period's post, after the last one, for the cycle of the
        loop calling ([test] or the mornings'): the day posted,
        [END_OF_CYCLE], [NOT_RUNNING] when no such cycle runs, None when
        nothing is due (or it failed)."""
        try:
            async with self._lock:
                channel = await self._channel()
                last = await self._last_post(channel, repair=True)
                if last is None or last.number is None or last.test != test:
                    return NOT_RUNNING
                current = self._current_period(test)
                if last.period >= current:
                    return None
                weeks = await self.api_client.fetch_course()
                upcoming = next_post(last, current, total_days(weeks))
                if upcoming is None:
                    return None
                if upcoming == END_OF_CYCLE:
                    await channel.send(
                        cycle_end_message(total_days(weeks)),
                        allowed_mentions=discord.AllowedMentions.none(),
                    )
                    log.info("Course cycle ended")
                    return END_OF_CYCLE
                if not await self._post_day(channel, weeks, upcoming, test=test):
                    log.warning("Course day %d missing from the content", upcoming)
                    return None
                log.info("Course day %d posted", upcoming)
                return upcoming
        except Exception:
            # Never stops the loops: tried again at the next time
            log.exception("Couldn't post the course's next day")
            return None

    async def publish(
        self,
        number: int,
        weeks: list[dict],
        *,
        test: bool = False,
    ) -> PublishResult:
        """Day [number] now, by hand: the cycle goes on from it, each
        morning, or each minute with [test]."""
        async with self._lock:
            if render_day(weeks, number, self.settings.S3_STORAGE_URL) is None:
                return PublishResult.MISSING_DAY
            channel = await self._channel()
            last = await self._last_post(channel, repair=True)
            if last == LastPost(number, self._current_period(test), test):
                return PublishResult.ALREADY_POSTED
            await self._post_day(channel, weeks, number, test=test)
        if test:
            self._start_test_loop()
        return PublishResult.POSTED

    async def _post_day(
        self,
        channel: discord.TextChannel,
        weeks: list[dict],
        number: int,
        *,
        test: bool = False,
    ) -> bool:
        post = render_day(weeks, number, self.settings.S3_STORAGE_URL, test=test)
        if post is None:
            return False
        no_mentions = discord.AllowedMentions.none()
        starter = await channel.send(
            post.starter,
            embed=_image_embed(post.starter_image) if post.starter_image else None,
            allowed_mentions=no_mentions,
        )
        thread = None
        try:
            thread = await starter.create_thread(
                name=post.thread_name,
                auto_archive_duration=THREAD_ARCHIVE_MINUTES,
            )
            for message in post.messages:
                if message.poll is not None:
                    await thread.send(poll=_poll(message))
                    continue
                await thread.send(
                    message.content,
                    embed=(
                        _image_embed(message.image.url, message.image.caption)
                        if message.image
                        else None
                    ),
                    allowed_mentions=no_mentions,
                )
        except Exception:
            # Half a day would count as posted: removed, the next try posts
            # it whole
            log.exception("Course day %d half posted, removing it", number)
            await self._remove_day(starter, thread)
            raise
        log.info(
            "Course day %d: message %d, thread %d (%s)",
            number,
            starter.id,
            thread.id,
            thread.jump_url,
        )
        return True

    async def _remove_day(
        self,
        starter: discord.Message,
        thread: discord.Thread | None,
    ) -> None:
        for item in (thread, starter):
            if item is None:
                continue
            try:
                await item.delete()
            except discord.HTTPException:
                log.exception("Couldn't remove a half-posted course day")

    async def _channel(self) -> discord.TextChannel:
        channel_id = self.settings.DISCORD_COURSE_CHANNEL_ID
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except discord.HTTPException as error:
                raise CourseChannelError(
                    f"Salon du parcours introuvable ({channel_id})."
                ) from error
        if not isinstance(channel, discord.TextChannel):
            raise CourseChannelError(
                "Le salon du parcours doit être un salon textuel."
            )
        return channel

    async def _last_post(
        self,
        channel: discord.TextChannel,
        *,
        repair: bool = False,
    ) -> LastPost | None:
        """With [repair] (under the lock: nothing being posted), a day left
        without its thread (the bot stopped while posting it, an error
        Discord didn't report) is removed, to be posted again whole."""
        async for message in channel.history(limit=LAST_POST_LOOKUP_LIMIT):
            if message.author.id != self.bot.user.id:
                continue
            if message.content.startswith((CYCLE_END_MARKER, STOP_MARKER)):
                return LastPost(None, self._period(message.created_at, False))
            number = parse_starter(message.content)
            if number is None:
                continue
            if repair and message.thread is None:
                log.warning("Course day %d has no thread, posting it again", number)
                await message.delete()
                continue
            test = is_test_starter(message.content)
            return LastPost(number, self._period(message.created_at, test), test)
        return None

    def _is_course_post(self, message: discord.Message) -> bool:
        return message.author.id == self.bot.user.id and (
            parse_starter(message.content) is not None
            or message.content.startswith((CYCLE_END_MARKER, STOP_MARKER))
        )

    async def stop(self, *, delete: bool) -> int:
        """Stops the cycle: with [delete], by removing the course's messages
        of the channel and their threads (tests), else with a message.
        Returns how many messages were removed."""
        if self.test_loop.is_running():
            self.test_loop.stop()
        async with self._lock:
            channel = await self._channel()
            if not delete:
                await channel.send(
                    stop_message(),
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                return 0
            posts = [
                message
                async for message in channel.history(limit=LAST_POST_LOOKUP_LIMIT)
                if self._is_course_post(message)
            ]
            for message in posts:
                thread = await self._thread_of(channel, message)
                if thread is not None:
                    await thread.delete()
                await message.delete()
            return len(posts)

    async def _thread_of(
        self,
        channel: discord.TextChannel,
        message: discord.Message,
    ) -> discord.Thread | None:
        # A thread opened on a message has its id; archived ones aren't cached
        thread = channel.guild.get_thread(message.id)
        if thread is not None:
            return thread
        try:
            fetched = await self.bot.fetch_channel(message.id)
        except discord.NotFound:
            return None
        return fetched if isinstance(fetched, discord.Thread) else None

    @app_commands.command(
        name="parcours-arreter",
        description=f"Arrêter le {COURSE_NAME} : plus rien n'est publié.",
    )
    @app_commands.describe(
        supprimer="Supprimer aussi les messages et les fils du parcours (tests)"
    )
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def stop_command(
        self,
        interaction: discord.Interaction,
        supprimer: bool = False,
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            deleted = await self.stop(delete=supprimer)
        except CourseChannelError as error:
            await interaction.followup.send(f"❌ {error}", ephemeral=True)
            return
        except discord.HTTPException:
            log.exception("Couldn't stop the course")
            await interaction.followup.send(
                "❌ Discord a refusé l'arrêt : pour supprimer, le bot a besoin "
                "de la permission « Gérer les fils » dans le salon du parcours.",
                ephemeral=True,
            )
            return
        done = (
            f"{deleted} message(s) du parcours supprimé(s) avec leurs fils"
            if supprimer
            else "Message de pause publié"
        )
        await interaction.followup.send(
            f"⏸️ Parcours arrêté. {done}. Relancez-le avec `/parcours-publier "
            "jour:1`.",
            ephemeral=True,
        )

    @app_commands.command(
        name="parcours-publier",
        description=f"Publier un jour du {COURSE_NAME} : la suite chaque matin.",
    )
    @app_commands.describe(
        jour="Numéro du jour, de 1 à 31",
        test="Cycle de test : un jour par minute au lieu de chaque matin",
    )
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def publish_command(
        self,
        interaction: discord.Interaction,
        jour: app_commands.Range[int, 1, 366],
        test: bool = False,
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            weeks = await self.api_client.fetch_course()
            result = await self.publish(jour, weeks, test=test)
        except VeganApiError as error:
            await interaction.followup.send(f"❌ {error.message}", ephemeral=True)
            return
        except CourseChannelError as error:
            await interaction.followup.send(f"❌ {error}", ephemeral=True)
            return
        except discord.HTTPException:
            log.exception("Couldn't post course day %d", jour)
            await interaction.followup.send(
                "❌ Discord a refusé une partie de la publication : vérifiez "
                "les permissions du bot dans le salon du parcours (envoyer des "
                "messages, créer des fils, envoyer des messages dans les fils, "
                "intégrer des liens, lire l'historique, envoyer des sondages).",
                ephemeral=True,
            )
            return

        channel_mention = f"<#{self.settings.DISCORD_COURSE_CHANNEL_ID}>"
        total = total_days(weeks)
        when = "cette minute" if test else "aujourd'hui"
        text = {
            PublishResult.POSTED: (
                f"✅ Jour {jour} publié dans {channel_mention}. La suite sera "
                f"publiée {self._schedule_text(test)} ; après le jour {total}, un "
                "message clôt le cycle. Lancez le suivant avec "
                "`/parcours-publier jour:1`."
            ),
            PublishResult.ALREADY_POSTED: (
                f"ℹ️ Le jour {jour} est déjà publié {when} dans "
                f"{channel_mention}."
            ),
            PublishResult.MISSING_DAY: (
                f"⚠️ Le jour {jour} n'existe pas dans le contenu du parcours."
            ),
        }[result]
        await interaction.followup.send(text, ephemeral=True)
