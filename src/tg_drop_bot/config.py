from __future__ import annotations

from functools import cached_property
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    bot_token: str = Field(default="", alias="BOT_TOKEN")
    admin_ids: str = Field(default="", alias="ADMIN_IDS")
    database_url: str = Field(
        default="postgresql+asyncpg://tg_drop_bot:tg_drop_bot@localhost:5432/tg_drop_bot",
        alias="DATABASE_URL",
    )
    redis_url: str = Field(default="redis://localhost:6379/0", alias="REDIS_URL")
    app_env: str = Field(default="local", alias="APP_ENV")
    app_timezone: str = Field(default="Europe/Moscow", alias="APP_TIMEZONE")
    app_secret_key: str = Field(default="dev-change-me", alias="APP_SECRET_KEY")
    frog_game_enabled: bool = Field(default=False, alias="FROG_GAME_ENABLED")
    frog_live_transport_enabled: bool = Field(default=False, alias="FROG_LIVE_TRANSPORT_ENABLED")
    frog_mode_selection_enabled: bool = Field(default=False, alias="FROG_MODE_SELECTION_ENABLED")
    captcha_game_selection_enabled: bool = Field(
        default=False, alias="CAPTCHA_GAME_SELECTION_ENABLED",
    )
    frog_reopen_hard_giveaway_id: int = Field(default=0, ge=0, alias="FROG_REOPEN_HARD_GIVEAWAY_ID")
    frog_game_path: Literal["/game", "/test/game"] = Field(
        default="/game", alias="FROG_GAME_PATH",
    )
    free_game_enabled: bool = Field(default=False, alias="FREE_GAME_ENABLED")
    free_game_selection_enabled: bool = Field(default=False, alias="FREE_GAME_SELECTION_ENABLED")
    local_game_experiment_enabled: bool = Field(
        default=False, alias="LOCAL_GAME_EXPERIMENT_ENABLED",
    )
    local_game_proof_enabled: bool = Field(default=False, alias="LOCAL_GAME_PROOF_ENABLED")
    local_game_proof_algorithm: Literal["argon2id", "hashwx"] = Field(
        default="argon2id", alias="LOCAL_GAME_PROOF_ALGORITHM",
    )
    free_game_path: Literal["/play", "/test/play"] = Field(
        default="/play", alias="FREE_GAME_PATH",
    )

    telegram_mode: Literal["polling", "webhook"] = Field(default="polling", alias="TELEGRAM_MODE")
    webhook_url: str = Field(default="", alias="WEBHOOK_URL")
    webhook_path: str = Field(default="/telegram/webhook", alias="WEBHOOK_PATH")
    webhook_secret: str = Field(default="", alias="WEBHOOK_SECRET")
    webapp_host: str = Field(default="0.0.0.0", alias="WEBAPP_HOST")
    webapp_port: int = Field(default=8080, alias="WEBAPP_PORT")

    captcha_length: int = Field(default=5, alias="CAPTCHA_LENGTH")
    captcha_ttl_seconds: int = Field(default=300, alias="CAPTCHA_TTL_SECONDS")
    captcha_max_attempts: int = Field(default=3, alias="CAPTCHA_MAX_ATTEMPTS")
    captcha_cooldown_seconds: int = Field(default=60, alias="CAPTCHA_COOLDOWN_SECONDS")

    scheduler_interval_seconds: int = Field(default=30, alias="SCHEDULER_INTERVAL_SECONDS")
    rate_limit_enabled: bool = Field(default=True, alias="RATE_LIMIT_ENABLED")
    rate_limit_user_updates: int = Field(default=50, alias="RATE_LIMIT_USER_UPDATES")
    rate_limit_user_window_seconds: int = Field(default=60, alias="RATE_LIMIT_USER_WINDOW_SECONDS")
    rate_limit_participate_seconds: int = Field(default=5, alias="RATE_LIMIT_PARTICIPATE_SECONDS")
    participation_queue_enabled: bool = Field(default=False, alias="PARTICIPATION_QUEUE_ENABLED")
    participation_queue_rate: int = Field(default=50, ge=1, alias="PARTICIPATION_QUEUE_RATE")
    participation_queue_burst: int = Field(default=100, ge=1, alias="PARTICIPATION_QUEUE_BURST")

    @cached_property
    def admin_id_set(self) -> set[int]:
        values: set[int] = set()
        for item in self.admin_ids.replace(";", ",").split(","):
            item = item.strip()
            if item:
                values.add(int(item))
        return values

    @cached_property
    def timezone(self) -> ZoneInfo:
        return ZoneInfo(self.app_timezone)

    @property
    def full_webhook_url(self) -> str:
        return f"{self.webhook_url.rstrip('/')}{self.webhook_path}"

    def validate_runtime(self) -> None:
        if self.local_game_proof_algorithm == "hashwx" and not self.local_game_proof_enabled:
            raise RuntimeError("HashWX требует включить LOCAL_GAME_PROOF_ENABLED")
        if self.local_game_proof_enabled and not self.local_game_experiment_enabled:
            raise RuntimeError("Local proof requires the isolated local game experiment")
        if self.local_game_experiment_enabled and (
            self.free_game_path != "/test/play" or self.frog_game_path != "/test/game"
            or not self.free_game_selection_enabled or not self.captcha_game_selection_enabled
        ):
            raise RuntimeError("Local game experiment requires isolated test routes and game menus")
        if self.free_game_selection_enabled and not self.free_game_enabled:
            raise RuntimeError("Free game selection requires FREE_GAME_ENABLED")
        if self.captcha_game_selection_enabled and not (
            self.frog_mode_selection_enabled and self.frog_live_transport_enabled
        ):
            raise RuntimeError("Captcha game selection requires mode selection and WebSocket")
        if self.frog_reopen_hard_giveaway_id and not self.frog_mode_selection_enabled:
            raise RuntimeError("Reopening hard attempts requires mode selection")
        if (self.frog_live_transport_enabled or self.frog_mode_selection_enabled) and (
            not self.frog_game_enabled or not self.participation_queue_enabled
        ):
            raise RuntimeError("Frog transport and mode selection require the game and queue")
        if self.free_game_enabled and (
            self.telegram_mode != "webhook" or not self.redis_url
            or self.app_secret_key == "dev-change-me"
        ):
            raise RuntimeError("Free game requires webhook, Redis and a private secret")
        if self.frog_game_enabled and (
            self.telegram_mode != "webhook" or not self.redis_url
        ):
            raise RuntimeError("Frog game requires webhook and Redis")
        if not self.bot_token:
            raise RuntimeError("BOT_TOKEN is required")
        if not self.admin_id_set:
            raise RuntimeError("ADMIN_IDS must contain at least one Telegram user ID")
        if self.participation_queue_enabled and (
            self.telegram_mode != "webhook" or not self.redis_url
        ):
            raise RuntimeError("The participation queue requires webhook mode and Redis")
        if self.participation_queue_enabled and (
            not self.app_secret_key or self.app_secret_key == "dev-change-me"
        ):
            raise RuntimeError("The participation queue requires a private APP_SECRET_KEY")
        if self.telegram_mode == "webhook":
            if not self.webhook_url:
                raise RuntimeError("WEBHOOK_URL is required in webhook mode")
            if not self.webhook_secret:
                raise RuntimeError("WEBHOOK_SECRET is required in webhook mode")
