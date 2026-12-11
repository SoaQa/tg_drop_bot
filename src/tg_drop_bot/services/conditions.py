from __future__ import annotations

import html
from dataclasses import dataclass

from aiogram import Bot

from tg_drop_bot.db.models import Giveaway
from tg_drop_bot.services.partner_channels import required_partners
from tg_drop_bot.services.telegram import is_channel_member

CHANNEL_SUBSCRIPTION_CONDITION = "channel_subscription"

CONDITION_LABELS = {
    CHANNEL_SUBSCRIPTION_CONDITION: "Подписка на канал",
}


@dataclass(frozen=True)
class ConditionCheck:
    ok: bool
    membership_status: str
    user_message: str | None = None
    subscriptions: tuple[dict, ...] = ()


class SubscriptionChecksUnavailable(RuntimeError):
    """A partner draw must wait for actual subscription checks, not assume success."""


def subscription_targets(giveaway: Giveaway) -> list[dict]:
    targets = []
    if giveaway.channel:
        channel = giveaway.channel
        targets.append(
            {
                "chat_id": channel.telegram_chat_id,
                "title": channel.title,
                "url": "https://t.me/" + channel.username if channel.username else None,
            }
        )
    seen = {target["chat_id"] for target in targets}
    for partner in required_partners(giveaway):
        if partner["chat_id"] not in seen:
            targets.append(partner)
            seen.add(partner["chat_id"])
    return targets


def subscription_terms_html(giveaway: Giveaway) -> str:
    if not required_partners(giveaway):
        return html.escape(giveaway.terms_text or "Подписка на канал")
    lines = ["Подписка на все указанные каналы:"]
    for target in subscription_targets(giveaway):
        title = html.escape(target["title"])
        if target.get("url"):
            title = f'<a href="{html.escape(target["url"], quote=True)}">{title}</a>'
        lines.append("• " + title)
    return "\n".join(lines)


def condition_label(condition: str) -> str:
    return CONDITION_LABELS.get(condition, condition)


async def check_participant_conditions(
    bot: Bot,
    giveaway: Giveaway,
    user_id: int,
) -> ConditionCheck:
    if giveaway.channel is None:
        return ConditionCheck(
            ok=False,
            membership_status="check_failed",
            user_message="Канал розыгрыша не найден.",
        )

    checks = []
    for target in subscription_targets(giveaway):
        is_member, status = await is_channel_member(bot, target["chat_id"], user_id)
        checks.append(target | {"is_member": is_member, "status": status})
    missing = [
        item for item in checks if not item["is_member"] and item["status"] != "check_failed"
    ]
    failures = [item for item in checks if item["status"] == "check_failed"]
    if not missing and not failures:
        return ConditionCheck(
            ok=True, membership_status=checks[0]["status"], subscriptions=tuple(checks)
        )
    if not missing:
        return ConditionCheck(
            ok=False,
            membership_status="check_failed",
            user_message="Не удалось проверить подписку на канал. Попробуйте позже.",
            subscriptions=tuple(checks),
        )
    if required_partners(giveaway):
        lines = ["Для участия нужно подписаться на все обязательные каналы. Осталось:"]
        for item in missing:
            title = html.escape(item["title"])
            lines.append(
                f'• <a href="{html.escape(item["url"], quote=True)}">{title}</a>'
                if item.get("url")
                else "• " + title
            )
        lines.append("После подписки нажмите кнопку участия ещё раз.")
        if failures:
            lines.append("Часть подписок временно не удалось проверить.")
        return ConditionCheck(False, "left", "\n".join(lines), tuple(checks))
    return ConditionCheck(
        ok=False,
        membership_status=missing[0]["status"],
        user_message="Участвовать могут только подписчики канала розыгрыша.",
        subscriptions=tuple(checks),
    )
