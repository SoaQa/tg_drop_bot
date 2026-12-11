"""Validated subscription targets. They never become publication destinations."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from aiogram import Bot
from aiogram.enums import ChatMemberStatus
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tg_drop_bot.db.models import Giveaway

MAX_PARTNER_CHATS = 5


def normalize_chat_reference(value: str) -> int | str:
    value = value.strip()
    if re.fullmatch(r"-\d+", value):
        number = int(value)
        if -(2**63) <= number < 0:
            return number
        raise ValueError("Некорректный ID канала или группы.")
    if value.startswith(("https://", "http://", "t.me/", "telegram.me/")):
        parsed = urlsplit(value if "://" in value else "https://" + value)
        if parsed.hostname not in {"t.me", "telegram.me"}:
            raise ValueError("Нужна ссылка Telegram, @username или числовой ID.")
        value = parsed.path.strip("/")
    value = value.removeprefix("@")
    if not re.fullmatch(r"[A-Za-z0-9_]{1,64}", value) or value.isdigit():
        raise ValueError("Пришлите username с @ или без него, ссылку t.me/username или ID.")
    return "@" + value.lower()


def normalize_invite_link(value: str) -> str:
    parsed = urlsplit(value.strip() if "://" in value else "https://" + value.strip())
    if parsed.scheme != "https" or parsed.hostname not in {"t.me", "telegram.me"}:
        raise ValueError("Нужна HTTPS-ссылка приглашения Telegram.")
    path = parsed.path.rstrip("/")
    if not re.fullmatch(r"/(?:\+|joinchat/)[A-Za-z0-9_-]+", path):
        raise ValueError("Пришлите ссылку вида https://t.me/+... или https://t.me/joinchat/...")
    return "https://t.me" + path


async def resolve_partner_chat(bot: Bot, reference: int | str) -> dict:
    chat = await bot.get_chat(reference)
    if chat.type not in {"channel", "supergroup", "group"}:
        raise ValueError("Нужен канал или группа, а не личный аккаунт.")
    member = await bot.get_chat_member(chat.id, bot.id)
    if member.status not in {ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR}:
        raise ValueError("Добавьте этого бота администратором в выбранный канал или группу.")
    username = chat.username
    return {
        "chat_id": chat.id,
        "title": chat.title or str(chat.id),
        "username": username,
        "type": chat.type,
        "url": "https://t.me/" + username if username else getattr(chat, "invite_link", None),
    }


def required_partners(giveaway: Giveaway) -> list[dict]:
    return list(getattr(giveaway, "required_chats", None) or [])


async def save_partner_chat(session: AsyncSession, giveaway: Giveaway, target: dict) -> None:
    status = await session.scalar(
        select(Giveaway.status).where(Giveaway.id == giveaway.id).with_for_update()
    )
    if status != "draft":
        raise ValueError("Каналы подписки можно менять только в черновике.")
    await session.refresh(giveaway, attribute_names=["required_chats"])
    if giveaway.channel and target["chat_id"] == giveaway.channel.telegram_chat_id:
        raise ValueError("Подписка на основной канал уже обязательна.")
    previous = required_partners(giveaway)
    if any(item["chat_id"] == target["chat_id"] for item in previous):
        raise ValueError("Этот канал уже добавлен в условия.")
    if len(previous) >= MAX_PARTNER_CHATS:
        raise ValueError(f"Можно добавить до {MAX_PARTNER_CHATS} дополнительных каналов.")
    if not target.get("url"):
        raise ValueError("Для закрытого канала нужна ссылка приглашения.")
    giveaway.required_chats = [*previous, target]


async def remove_partner_chat(session: AsyncSession, giveaway: Giveaway, chat_id: int) -> None:
    status = await session.scalar(
        select(Giveaway.status).where(Giveaway.id == giveaway.id).with_for_update()
    )
    if status != "draft":
        raise ValueError("Каналы подписки можно менять только в черновике.")
    await session.refresh(giveaway, attribute_names=["required_chats"])
    giveaway.required_chats = [
        item for item in required_partners(giveaway) if item["chat_id"] != chat_id
    ]
