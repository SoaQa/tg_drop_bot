"""Draft-only configuration of mandatory subscriptions, separate from publication channels."""

from __future__ import annotations

import html

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from sqlalchemy.ext.asyncio import AsyncSession

from tg_drop_bot.bot.keyboards import admin_main_keyboard, giveaway_card_keyboard
from tg_drop_bot.bot.states import DraftStates, EditStates
from tg_drop_bot.config import Settings
from tg_drop_bot.db.models import Giveaway
from tg_drop_bot.services.access import can_manage_giveaway
from tg_drop_bot.services.conditions import condition_label, subscription_terms_html
from tg_drop_bot.services.giveaways import add_audit, count_participants, get_giveaway
from tg_drop_bot.services.partner_channels import (
    normalize_chat_reference,
    normalize_invite_link,
    remove_partner_chat,
    required_partners,
    resolve_partner_chat,
    save_partner_chat,
)
from tg_drop_bot.services.rendering import render_giveaway_card

router = Router(name="partner_channels")
router.message.filter(F.chat.type == "private")
router.callback_query.filter(F.message.chat.type == "private")


def partner_keyboard(giveaway: Giveaway) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text=f"Убрать: {item['title']}"[:64],
                callback_data=f"partner:remove:{giveaway.id}:{item['chat_id']}",
            )
        ]
        for item in required_partners(giveaway)
    ]
    rows.append([InlineKeyboardButton(text="Готово", callback_data=f"partner:done:{giveaway.id}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def show_partners(message: Message, giveaway: Giveaway) -> None:
    await message.answer(
        subscription_terms_html(giveaway) + "\n\n"
        "Пришлите канал партнёра: soaq2, @soaq2, https://t.me/soaq2 "
        "или числовой ID канала/группы. Бот должен быть там администратором. "
        "Можно добавить несколько каналов: подписка потребуется на каждый. "
        "Публикация останется только в основном канале.",
        reply_markup=partner_keyboard(giveaway),
        disable_web_page_preview=True,
    )


async def editable_giveaway(
    session: AsyncSession,
    settings: Settings,
    giveaway_id: int,
    user_id: int,
) -> Giveaway | None:
    giveaway = await get_giveaway(session, giveaway_id)
    if giveaway is None or not can_manage_giveaway(user_id, giveaway, settings):
        return None
    return giveaway if giveaway.status == "draft" else None


@router.callback_query(
    StateFilter(DraftStates.terms_text, EditStates.terms), F.data == "draft:condition:partners"
)
@router.callback_query(F.data.startswith("partner:open:"))
async def open_partners(
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    settings: Settings,
) -> None:
    if not isinstance(callback.message, Message) or callback.message.chat.type != "private":
        await callback.answer("Откройте настройки в личке бота.", show_alert=True)
        return
    data = await state.get_data()
    from_card = (callback.data or "").startswith("partner:open:")
    raw_id = (callback.data or "").split(":")[-1] if from_card else data.get("giveaway_id")
    if not str(raw_id).isdigit():
        await callback.answer("Откройте черновик заново.", show_alert=True)
        return
    giveaway = await editable_giveaway(session, settings, int(str(raw_id)), callback.from_user.id)
    if giveaway is None:
        await callback.answer("Нет доступа или розыгрыш уже опубликован.", show_alert=True)
        return
    is_edit = await state.get_state() == EditStates.terms.state
    await state.update_data(
        giveaway_id=giveaway.id,
        partner_return="card" if from_card or is_edit else "draft",
        pending_partner=None,
    )
    await state.set_state(DraftStates.partner_channels)
    await show_partners(callback.message, giveaway)
    await callback.answer()


@router.message(StateFilter(DraftStates.partner_channels, DraftStates.partner_link))
async def partner_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    settings: Settings,
    bot: Bot,
) -> None:
    if message.chat.type != "private" or message.from_user is None:
        return
    data = await state.get_data()
    giveaway = await editable_giveaway(
        session,
        settings,
        data.get("giveaway_id", 0),
        message.from_user.id,
    )
    if giveaway is None:
        await state.clear()
        await message.answer("Нет доступа или розыгрыш уже опубликован.")
        return
    if not message.text:
        await message.answer("Пришлите username, ссылку или числовой ID текстом.")
        return
    try:
        if await state.get_state() == DraftStates.partner_link.state:
            target = data.get("pending_partner")
            if not isinstance(target, dict):
                await state.set_state(DraftStates.partner_channels)
                await show_partners(message, giveaway)
                return
            target = target | {"url": normalize_invite_link(message.text)}
        else:
            target = await resolve_partner_chat(bot, normalize_chat_reference(message.text))
            if not target.get("url"):
                await state.update_data(pending_partner=target)
                await state.set_state(DraftStates.partner_link)
                await message.answer(
                    f"Выбран закрытый канал/группа «{html.escape(target['title'])}». "
                    "Пришлите его ссылку приглашения https://t.me/+... для участников. "
                    "Проверьте, что ссылка ведёт именно в этот канал.",
                    reply_markup=partner_keyboard(giveaway),
                )
                return
        await save_partner_chat(session, giveaway, target)
        await add_audit(
            session,
            "giveaway.partner.added",
            giveaway_id=giveaway.id,
            actor_user_id=message.from_user.id,
            payload=target,
        )
        await session.commit()
    except ValueError as exc:
        await message.answer(html.escape(str(exc)))
        return
    except TelegramAPIError:
        await message.answer(
            "Не удалось получить канал или права бота. Проверьте идентификатор и то, "
            "что именно этот бот добавлен администратором. Затем попробуйте ещё раз."
        )
        return
    await state.update_data(pending_partner=None)
    await state.set_state(DraftStates.partner_channels)
    await show_partners(message, giveaway)


@router.callback_query(
    StateFilter(DraftStates.partner_channels, DraftStates.partner_link),
    F.data.startswith("partner:remove:"),
)
async def remove_partner(
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    settings: Settings,
) -> None:
    parts = (callback.data or "").split(":")
    if len(parts) != 4 or not parts[2].isdigit() or not parts[3].removeprefix("-").isdigit():
        await callback.answer("Действие устарело.", show_alert=True)
        return
    data = await state.get_data()
    if int(parts[2]) != data.get("giveaway_id"):
        await callback.answer("Откройте нужный черновик заново.", show_alert=True)
        return
    giveaway = await editable_giveaway(session, settings, int(parts[2]), callback.from_user.id)
    if giveaway is None or not isinstance(callback.message, Message):
        await callback.answer("Нет доступа или розыгрыш уже опубликован.", show_alert=True)
        return
    try:
        await remove_partner_chat(session, giveaway, int(parts[3]))
    except ValueError as exc:
        await callback.answer(str(exc), show_alert=True)
        return
    await add_audit(
        session,
        "giveaway.partner.removed",
        giveaway_id=giveaway.id,
        actor_user_id=callback.from_user.id,
        payload={"chat_id": int(parts[3])},
    )
    await session.commit()
    await state.update_data(pending_partner=None)
    await state.set_state(DraftStates.partner_channels)
    await show_partners(callback.message, giveaway)
    await callback.answer()


@router.callback_query(
    StateFilter(DraftStates.terms_text, EditStates.terms), F.data == "draft:condition:done"
)
@router.callback_query(
    StateFilter(DraftStates.partner_channels, DraftStates.partner_link),
    F.data.startswith("partner:done:"),
)
async def conditions_done(
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    settings: Settings,
) -> None:
    data = await state.get_data()
    giveaway_id = data.get("giveaway_id", 0)
    if (callback.data or "").startswith("partner:done:") and (
        (callback.data or "").split(":")[-1] != str(giveaway_id)
    ):
        await callback.answer("Откройте нужный черновик заново.", show_alert=True)
        return
    giveaway = await editable_giveaway(session, settings, giveaway_id, callback.from_user.id)
    if giveaway is None or not isinstance(callback.message, Message):
        await callback.answer("Нет доступа или розыгрыш уже опубликован.", show_alert=True)
        return
    if data.get("pending_partner"):
        await callback.answer(
            "Сначала пришлите ссылку выбранного закрытого канала.", show_alert=True
        )
        return
    giveaway.terms_text = condition_label("channel_subscription")
    await session.commit()
    is_edit = await state.get_state() == EditStates.terms.state
    if is_edit or data.get("partner_return") == "card":
        await state.clear()
        await callback.message.answer(
            "Условия сохранены.",
            reply_markup=admin_main_keyboard(),
        )
        await callback.message.answer(
            render_giveaway_card(
                giveaway,
                settings,
                await count_participants(session, giveaway.id),
            ),
            reply_markup=giveaway_card_keyboard(giveaway),
        )
    else:
        await state.set_state(DraftStates.winners_count)
        await callback.message.answer("Сколько победителей выбрать?")
    await callback.answer()
