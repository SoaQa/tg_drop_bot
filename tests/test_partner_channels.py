from datetime import timedelta
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import GetChatMember
from aiogram.types import Message

from tg_drop_bot.bot import partner_channels as ui
from tg_drop_bot.bot.states import DraftStates
from tg_drop_bot.config import Settings
from tg_drop_bot.db.models import Giveaway, KnownChannel, Participant, Winner
from tg_drop_bot.services import conditions, giveaways
from tg_drop_bot.services.conditions import SubscriptionChecksUnavailable
from tg_drop_bot.services.dates import utc_now
from tg_drop_bot.services.partner_channels import (
    normalize_chat_reference,
    normalize_invite_link,
    remove_partner_chat,
    resolve_partner_chat,
    save_partner_chat,
)
from tg_drop_bot.services.rendering import render_giveaway_post
from tg_drop_bot.services.telegram import is_channel_member


def target(chat_id=-100456, title="Партнёр") -> dict:
    return {
        "chat_id": chat_id,
        "title": title,
        "username": "soaq2",
        "type": "channel",
        "url": "https://t.me/soaq2",
    }


def draft() -> Giveaway:
    return Giveaway(
        id=5,
        creator_user_id=1,
        status="draft",
        terms_text="Подписка на канал",
        title="Тест",
        post_text="Призы",
        winners_count=1,
        deadline_at=utc_now() + timedelta(days=1),
        required_chats=[target()],
        channel=KnownChannel(telegram_chat_id=-100123, title="Мой канал", username="main"),
    )


@pytest.mark.parametrize(
    "value",
    [
        "soaq2",
        "@soaq2",
        " @SoAQ2 ",
        "https://t.me/soaq2",
        "t.me/soaq2",
        "https://telegram.me/soaq2/",
    ],
)
def test_normalization_accepts_equivalent_public_identifiers(value) -> None:
    assert normalize_chat_reference(value) == "@soaq2"


def test_numeric_id_and_private_invite() -> None:
    assert normalize_chat_reference("-1001234567890") == -1001234567890
    assert normalize_invite_link("t.me/+a_bc-123") == "https://t.me/+a_bc-123"


@pytest.mark.parametrize(
    "value",
    ["", "12345", "https://evil.test/soaq2", "t.me/soaq2/123", "@name<script>", "t.me/+private"],
)
def test_invalid_reference_is_rejected(value) -> None:
    with pytest.raises(ValueError):
        normalize_chat_reference(value)


async def test_resolve_checks_bot_admin_without_registering_publication_channel() -> None:
    bot = SimpleNamespace(
        id=99,
        get_chat=AsyncMock(
            return_value=SimpleNamespace(
                id=-100456, title="Партнёр", type="channel", username="soaq2"
            )
        ),
        get_chat_member=AsyncMock(return_value=SimpleNamespace(status="administrator")),
    )
    assert await resolve_partner_chat(cast(Bot, bot), "@soaq2") == target()
    bot.get_chat_member.assert_awaited_once_with(-100456, 99)
    bot.get_chat_member.return_value.status = "member"
    with pytest.raises(ValueError, match="администратором"):
        await resolve_partner_chat(cast(Bot, bot), "@soaq2")
    bot.get_chat.return_value.type = "private"
    with pytest.raises(ValueError, match="личный"):
        await resolve_partner_chat(cast(Bot, bot), "@soaq2")


@pytest.mark.parametrize(
    "statuses,expected",
    [
        ([(True, "member"), (True, "administrator")], True),
        ([(True, "member"), (False, "left")], False),
        ([(False, "left"), (True, "member")], False),
        ([(False, "left"), (False, "left")], False),
        ([(True, "member"), (False, "check_failed")], False),
    ],
)
async def test_all_subscriptions_are_required(monkeypatch, statuses, expected) -> None:
    check = AsyncMock(side_effect=statuses)
    monkeypatch.setattr(conditions, "is_channel_member", check)
    result = await conditions.check_participant_conditions(AsyncMock(), draft(), 42)
    assert result.ok is expected
    assert [call.args[1] for call in check.call_args_list] == [-100123, -100456]
    assert len(result.subscriptions) == 2
    if statuses[-1][1] == "left":
        assert result.user_message is not None
        assert "https://t.me/soaq2" in result.user_message


async def test_definite_missing_is_not_bypassed_by_another_api_failure(monkeypatch) -> None:
    monkeypatch.setattr(
        conditions,
        "is_channel_member",
        AsyncMock(
            side_effect=[
                (False, "check_failed"),
                (False, "left"),
            ]
        ),
    )
    result = await conditions.check_participant_conditions(AsyncMock(), draft(), 42)
    assert not result.ok and result.membership_status == "left"


async def test_multiple_partners_and_duplicate_targets(monkeypatch) -> None:
    giveaway = draft()
    giveaway.required_chats += [target(), target(-100789, "Другой")]
    check = AsyncMock(return_value=(True, "member"))
    monkeypatch.setattr(conditions, "is_channel_member", check)
    assert (await conditions.check_participant_conditions(AsyncMock(), giveaway, 42)).ok
    assert check.await_count == 3


@pytest.mark.parametrize("is_member", [False, True])
async def test_restricted_group_member_depends_on_actual_membership(is_member) -> None:
    bot = SimpleNamespace(
        get_chat_member=AsyncMock(
            return_value=SimpleNamespace(
                status="restricted",
                is_member=is_member,
            )
        )
    )
    assert await is_channel_member(cast(Bot, bot), -123, 42) == (is_member, "restricted")


async def test_api_error_is_not_treated_as_membership() -> None:
    bot = SimpleNamespace(
        get_chat_member=AsyncMock(
            side_effect=TelegramBadRequest(
                method=GetChatMember(chat_id=-100456, user_id=42),
                message="chat not found",
            )
        )
    )
    assert await is_channel_member(cast(Bot, bot), -100456, 42) == (False, "check_failed")


@pytest.mark.parametrize("reason", ["published", "own", "duplicate", "limit", "no_link"])
async def test_invalid_partner_change_is_rejected(reason) -> None:
    giveaway = draft()
    session = AsyncMock(scalar=AsyncMock(return_value="draft"))
    item = target(-100789)
    if reason == "published":
        session.scalar.return_value = "published"
    elif reason == "own":
        item["chat_id"] = -100123
    elif reason == "duplicate":
        item = target()
    elif reason == "limit":
        giveaway.required_chats = [target(-1000 - i) for i in range(5)]
    else:
        item["url"] = None
    with pytest.raises(ValueError):
        await save_partner_chat(session, giveaway, item)


async def test_add_and_remove_assign_new_json_list() -> None:
    giveaway = draft()
    original = giveaway.required_chats
    session = AsyncMock(scalar=AsyncMock(return_value="draft"))
    await save_partner_chat(session, giveaway, target(-100789))
    assert len(giveaway.required_chats) == 2 and len(original) == 1
    await remove_partner_chat(session, giveaway, -100789)
    assert giveaway.required_chats == original


def test_both_channels_are_in_post_and_html_is_escaped() -> None:
    giveaway = draft()
    giveaway.required_chats = [target(title="<Партнёр & друзья>")]
    text = render_giveaway_post(giveaway, Settings())
    assert '<a href="https://t.me/main">Мой канал</a>' in text
    assert '<a href="https://t.me/soaq2">&lt;Партнёр &amp; друзья&gt;</a>' in text


@pytest.mark.parametrize("user_id,status", [(2, "draft"), (1, "published")])
async def test_ui_rejects_another_admin_or_published_giveaway(monkeypatch, user_id, status) -> None:
    giveaway = draft()
    giveaway.status = status
    monkeypatch.setattr(ui, "get_giveaway", AsyncMock(return_value=giveaway))
    cb = SimpleNamespace(
        data="partner:open:5",
        from_user=SimpleNamespace(id=user_id),
        message=AsyncMock(spec=Message, answer=AsyncMock()),
        answer=AsyncMock(),
    )
    cb.message.chat = SimpleNamespace(type="private")
    await ui.open_partners(
        cb, AsyncMock(get_data=AsyncMock(return_value={})), AsyncMock(), Settings(ADMIN_IDS="1,2")
    )
    cb.message.answer.assert_not_awaited()
    assert cb.answer.call_args.kwargs["show_alert"]


async def test_conditions_done_advances_with_both_requirements(monkeypatch) -> None:
    giveaway = draft()
    monkeypatch.setattr(ui, "get_giveaway", AsyncMock(return_value=giveaway))
    state = AsyncMock(
        get_data=AsyncMock(return_value={"giveaway_id": 5}),
        get_state=AsyncMock(return_value=DraftStates.terms_text.state),
    )
    cb = SimpleNamespace(
        data="draft:condition:done",
        from_user=SimpleNamespace(id=1),
        message=AsyncMock(spec=Message, answer=AsyncMock()),
        answer=AsyncMock(),
    )
    await ui.conditions_done(cb, state, AsyncMock(), Settings(ADMIN_IDS="1"))
    state.set_state.assert_awaited_once_with(DraftStates.winners_count)
    assert giveaway.required_chats == [target()]


@pytest.mark.parametrize("reference", ["soaq2", "@soaq2", "https://t.me/soaq2"])
async def test_ui_adds_partner_using_public_identifiers(monkeypatch, reference) -> None:
    giveaway = draft()
    giveaway.required_chats = []
    monkeypatch.setattr(ui, "get_giveaway", AsyncMock(return_value=giveaway))
    state = AsyncMock(
        get_data=AsyncMock(return_value={"giveaway_id": 5}),
        get_state=AsyncMock(return_value=DraftStates.partner_channels.state),
    )
    message = AsyncMock(spec=Message, answer=AsyncMock())
    message.chat = SimpleNamespace(type="private")
    message.from_user = SimpleNamespace(id=1)
    message.text = reference
    bot = SimpleNamespace(
        id=99, get_chat=AsyncMock(return_value=SimpleNamespace(
            id=-100456, title="Партнёр", type="channel", username="soaq2")),
        get_chat_member=AsyncMock(return_value=SimpleNamespace(status="administrator")),
    )
    session = AsyncMock(scalar=AsyncMock(return_value="draft"), add=MagicMock())
    await ui.partner_input(message, state, session, Settings(ADMIN_IDS="1"), cast(Bot, bot))
    assert giveaway.required_chats == [target()]
    session.commit.assert_awaited_once()
    bot.get_chat.assert_awaited_once_with("@soaq2")


async def test_finish_rolls_back_outage_and_leaves_results_pending(monkeypatch) -> None:
    giveaway = draft()
    giveaway.status = "published"
    monkeypatch.setattr(giveaways, "ensure_channel_loaded", AsyncMock())
    monkeypatch.setattr(giveaways, "try_status_transition", AsyncMock(return_value=True))
    monkeypatch.setattr(giveaways, "announce_results_preparing", AsyncMock())
    monkeypatch.setattr(giveaways, "draw_and_record_winners", AsyncMock(
        side_effect=SubscriptionChecksUnavailable("retry")))
    publish = AsyncMock()
    monkeypatch.setattr(giveaways, "publish_giveaway_results", publish)
    session = AsyncMock(add=MagicMock())
    result = await giveaways.finish_giveaway(
        session, AsyncMock(), Settings(), giveaway, actor_user_id=1, manual=True)
    assert result.waiting_subscriptions and not result.finished
    session.rollback.assert_awaited_once()
    publish.assert_not_awaited()


async def test_partner_outage_defers_draw_instead_of_granting_eligibility(monkeypatch) -> None:
    giveaway = draft()
    giveaway.status, giveaway.results_state = "finished", "pending"
    person = Participant(id=1, user_id=42, giveaway_id=5)
    monkeypatch.setattr(giveaways, "list_participants", AsyncMock(return_value=[person]))
    monkeypatch.setattr(giveaways, "snapshot_draw_eligibility", AsyncMock(return_value=[person]))
    monkeypatch.setattr(
        giveaways,
        "check_participant_conditions",
        AsyncMock(return_value=conditions.ConditionCheck(False, "check_failed")),
    )
    session = AsyncMock(add=MagicMock())
    with pytest.raises(SubscriptionChecksUnavailable):
        await giveaways.draw_and_record_winners(session, AsyncMock(), giveaway)
    session.commit.assert_not_awaited()
    assert not any(isinstance(c.args[0], Winner) for c in session.add.call_args_list)
    assert giveaway.results_state == "pending"


async def test_partner_missing_at_draw_is_excluded(monkeypatch) -> None:
    giveaway = draft()
    giveaway.status, giveaway.results_state = "finished", "pending"
    people = [Participant(id=i, user_id=i, giveaway_id=5) for i in [1, 2]]
    monkeypatch.setattr(giveaways, "list_participants", AsyncMock(return_value=people))
    monkeypatch.setattr(giveaways, "snapshot_draw_eligibility", AsyncMock(return_value=people))
    monkeypatch.setattr(
        conditions,
        "is_channel_member",
        AsyncMock(
            side_effect=[
                (True, "member"),
                (False, "left"),
                (True, "member"),
                (True, "member"),
            ]
        ),
    )
    monkeypatch.setattr(giveaways, "try_results_state_transition", AsyncMock(return_value=True))
    session = AsyncMock(add=MagicMock())
    assert await giveaways.draw_and_record_winners(session, AsyncMock(), giveaway) == [people[1]]
    assert people[0].draw_excluded
    session.commit.assert_awaited_once()
