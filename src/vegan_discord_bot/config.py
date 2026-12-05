from datetime import time
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        case_sensitive=True,
        extra="ignore",
    )

    DISCORD_BOT_TOKEN: SecretStr
    DISCORD_APPLICATION_ID: int
    DISCORD_GUILD_ID: int | None = None
    DISCORD_REQUIRED_ROLE_ID: int = 1350810248256159805
    DISCORD_ALLOWED_CHANNEL_ID: int = 1350813080476581918
    DISCORD_SYNC_COMMANDS: bool = False

    # Parcours 321 Vegan: a day posted each morning in this channel (a text
    # channel), with a thread for the discussion. Disabled when unset.
    DISCORD_COURSE_CHANNEL_ID: int | None = None
    DISCORD_COURSE_POST_TIME: time = time(8, 0)
    DISCORD_COURSE_TIMEZONE: str = "Europe/Paris"
    # Address of the storage bucket, like the app's S3_STORAGE_URL: the
    # course's images are paths in it
    S3_STORAGE_URL: str | None = None

    VEGAN_API_BASE_URL: str = Field(min_length=1)
    VEGAN_API_EMAIL: str = Field(min_length=1)
    VEGAN_API_PASSWORD: SecretStr

    @field_validator("DISCORD_COURSE_TIMEZONE")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise ValueError(f"Unknown timezone: {value}") from error
        return value

    @property
    def course_timezone(self) -> ZoneInfo:
        return ZoneInfo(self.DISCORD_COURSE_TIMEZONE)


@lru_cache
def get_settings() -> Settings:
    return Settings()
