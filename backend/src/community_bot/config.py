"""Settings of the public bot. Prefix COMMUNITY_BOT_; never the repository .env."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

HOME_DIR = Path.home() / ".hetaira-community-bot"
ENV_FILE = HOME_DIR / ".env"
DEFAULT_STATE = HOME_DIR / "state.db"


class SettingsError(Exception):
    """The process must not start."""


@dataclass(frozen=True, slots=True)
class BotConfig:
    allowed_chat_id: int
    owner_user_id: int
    talk_gap: timedelta
    timezone: str
    history_visible: bool
    digest_enabled: bool
    desk_enabled: bool
    buffer_days: int
    buffer_max_messages: int
    owner_name: str | None = None
    announcement_date: str | None = None
    bot_username: str | None = None
    bot_id: int | None = None
    chat_username: str | None = None
    is_forum: bool = False


class BotSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="COMMUNITY_BOT_",
        extra="ignore",
        env_file_encoding="utf-8",
    )

    token: SecretStr
    allowed_chat_id: int
    owner_user_id: int
    state_path: Path = DEFAULT_STATE
    talk_gap_minutes: int = Field(default=10, ge=1, le=120)
    history_visible: bool
    buffer_days: int = Field(default=14, ge=1, le=14)
    buffer_max_messages: int = Field(default=5000, ge=1, le=100_000)
    timezone: str = "UTC"
    digest_enabled: bool = True
    desk_enabled: bool = False
    owner_name: str | None = None
    announcement_date: str | None = None

    @field_validator("owner_user_id")
    @classmethod
    def _owner_is_a_person(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("OWNER_USER_ID must be a person, not a group")
        return value

    @field_validator("timezone")
    @classmethod
    def _timezone_exists(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as error:
            raise ValueError("unknown timezone") from error
        return value

    @field_validator("state_path")
    @classmethod
    def _absolute_state(cls, value: Path) -> Path:
        path = value.expanduser()
        if not path.is_absolute():
            raise ValueError("STATE_PATH must be an absolute path")
        return path

    def token_value(self) -> str:
        return self.token.get_secret_value()

    def as_config(self) -> BotConfig:
        return BotConfig(
            allowed_chat_id=self.allowed_chat_id,
            owner_user_id=self.owner_user_id,
            talk_gap=timedelta(minutes=self.talk_gap_minutes),
            timezone=self.timezone,
            history_visible=self.history_visible,
            digest_enabled=self.digest_enabled,
            desk_enabled=self.desk_enabled,
            buffer_days=self.buffer_days,
            buffer_max_messages=self.buffer_max_messages,
            owner_name=self.owner_name,
            announcement_date=self.announcement_date,
        )


def _check_env_file(path: Path) -> None:
    if not path.exists():
        return
    mode = path.stat().st_mode
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise SettingsError("the bot .env file must have mode 0600")


def load_settings(*, env_file: Path | None = ENV_FILE) -> BotSettings:
    if env_file is not None:
        _check_env_file(env_file)
        return BotSettings(_env_file=env_file if env_file.exists() else None)
    return BotSettings()


def folder_inside_git(path: Path) -> bool:
    current = path if path.is_dir() else path.parent
    for candidate in [current, *current.parents]:
        git = candidate / ".git"
        if git.exists():
            return True
    return False


def ensure_private_dir(path: Path) -> None:
    created = not path.exists()
    path.mkdir(parents=True, exist_ok=True)
    if created or path.resolve() == HOME_DIR.resolve():
        os.chmod(path, 0o700)
