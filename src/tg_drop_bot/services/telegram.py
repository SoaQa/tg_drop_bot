from __future__ import annotations

import logging
from time import perf_counter

from aiogram import Bot
from aiogram.client.session.middlewares.base import BaseRequestMiddleware, NextRequestMiddlewareType
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramAPIError
from aiogram.methods.base import Response, TelegramMethod, TelegramType

logger = logging.getLogger(__name__)


class TelegramRequestTiming(BaseRequestMiddleware):
    """Measure slow API requests without logging recipient IDs, payloads or credentials."""

    async def __call__(
        self, make_request: NextRequestMiddlewareType[TelegramType], bot: Bot,
        method: TelegramMethod[TelegramType],
    ) -> Response[TelegramType]:
        started = perf_counter()
        try:
            return await make_request(bot, method)
        finally:
            elapsed = perf_counter() - started
            if elapsed >= 0.5:
                logger.warning(
                    "Slow Telegram API method=%s duration_ms=%.0f",
                    type(method).__name__, elapsed * 1000,
                )

VALID_MEMBER_STATUSES = {
    ChatMemberStatus.CREATOR.value,
    ChatMemberStatus.ADMINISTRATOR.value,
    ChatMemberStatus.MEMBER.value,
}


def chat_member_status_value(status: ChatMemberStatus | str) -> str:
    return status.value if isinstance(status, ChatMemberStatus) else status


async def is_channel_member(bot: Bot, channel_chat_id: int, user_id: int) -> tuple[bool, str]:
    try:
        member = await bot.get_chat_member(chat_id=channel_chat_id, user_id=user_id)
    except TelegramAPIError as exc:
        logger.warning(
            "Failed to check membership for user %s in channel %s: %s",
            user_id,
            channel_chat_id,
            exc,
        )
        return False, "check_failed"
    status = chat_member_status_value(member.status)
    subscribed = status in VALID_MEMBER_STATUSES or (
        status == ChatMemberStatus.RESTRICTED.value and bool(getattr(member, "is_member", False))
    )
    return subscribed, status
