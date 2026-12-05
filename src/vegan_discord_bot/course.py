"""The Parcours 321 Vegan on Discord: each morning, the day's message in the
course channel, a thread on it, and the day's content in the thread, where
people answer."""

import asyncio
import logging
from datetime import date, datetime, timedelta, timezone
from enum import StrEnum

import discord
from discord import app_commands
from discord.ext import commands, tasks

from vegan_discord_bot.api_client import VeganApiClient, VeganApiError
from vegan_discord_bot.config import Settings
from vegan_discord_bot.course_render import (
    COURSE_NAME,
    OutgoingMessage,
    find_day,
    render_day,
    starter_marker,
)


log = logging.getLogger(__name__)

POLL_DURATION = timedelta(hours=24)
# A thread stays open for replies a week after its last message
THREAD_ARCHIVE_MINUTES = 10080
# How far back to look for a day already posted: the whole course, not the
# previous year's
POSTED_LOOKBACK = timedelta(days=45)
POSTED_LOOKUP_LIMIT = 500


class PublishResult(StrEnum):
    POSTED = "POSTED"
    ALREADY_POSTED = "ALREADY_POSTED"
    MISSING_DAY = "MISSING_DAY"


class CourseChannelError(Exception):
    pass


def course_day(today: date, opens_at: date | None) -> int | None:
    """The day of the course [today] is (1 on [opens_at]), None before."""
    if opens_at is None:
        return None
    number = (today - opens_at).days + 1
    return number if number >= 1 else None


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
        post_time = settings.DISCORD_COURSE_POST_TIME.replace(
            tzinfo=settings.course_timezone
        )
        self.daily = tasks.loop(time=post_time)(self._daily)
        self.daily.before_loop(self._catch_up)

    async def cog_load(self) -> None:
        self.daily.start()

    async def cog_unload(self) -> None:
        self.daily.cancel()

    async def _daily(self) -> None:
        await self.publish_today()

    async def _catch_up(self) -> None:
        """Started after the posting time (a restart, a deploy): today's day
        is posted now, unless it already was."""
        await self.bot.wait_until_ready()
        now = datetime.now(self.settings.course_timezone)
        if now.time() >= self.settings.DISCORD_COURSE_POST_TIME:
            await self.publish_today()

    async def publish_today(self) -> PublishResult | None:
        try:
            today = datetime.now(self.settings.course_timezone).date()
            opens_at, weeks = await self.api_client.fetch_course()
            number = course_day(today, opens_at)
            if number is None or find_day(weeks, number) is None:
                return None
            result = await self.publish(number, weeks)
            log.info("Course day %d: %s", number, result)
            return result
        except Exception:
            # Never stops the daily loop: tomorrow is tried again
            log.exception("Couldn't post today's course day")
            return None

    async def publish(self, number: int, weeks: list[dict]) -> PublishResult:
        async with self._lock:
            post = render_day(weeks, number, self.settings.S3_STORAGE_URL)
            if post is None:
                return PublishResult.MISSING_DAY
            channel = await self._channel()
            if await self._already_posted(channel, number):
                return PublishResult.ALREADY_POSTED

            no_mentions = discord.AllowedMentions.none()
            starter = await channel.send(
                post.starter,
                embed=_image_embed(post.starter_image) if post.starter_image else None,
                allowed_mentions=no_mentions,
            )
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
            return PublishResult.POSTED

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

    async def _already_posted(
        self,
        channel: discord.TextChannel,
        number: int,
    ) -> bool:
        marker = starter_marker(number)
        after = datetime.now(timezone.utc) - POSTED_LOOKBACK
        async for message in channel.history(
            limit=POSTED_LOOKUP_LIMIT,
            after=after,
            oldest_first=False,
        ):
            if (
                message.author.id == self.bot.user.id
                and message.content.startswith(marker)
            ):
                return True
        return False

    @app_commands.command(
        name="parcours-publier",
        description=f"Publier un jour du {COURSE_NAME} dans son salon.",
    )
    @app_commands.describe(jour="Numéro du jour, de 1 à 31")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def publish_command(
        self,
        interaction: discord.Interaction,
        jour: app_commands.Range[int, 1, 366],
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            _, weeks = await self.api_client.fetch_course()
            result = await self.publish(jour, weeks)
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
        text = {
            PublishResult.POSTED: f"✅ Jour {jour} publié dans {channel_mention}.",
            PublishResult.ALREADY_POSTED: (
                f"ℹ️ Le jour {jour} est déjà publié dans {channel_mention}."
            ),
            PublishResult.MISSING_DAY: (
                f"⚠️ Le jour {jour} n'existe pas dans le contenu du parcours."
            ),
        }[result]
        await interaction.followup.send(text, ephemeral=True)
