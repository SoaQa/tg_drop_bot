import logging
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import SendMessage

from tg_drop_bot.services import telegram


@pytest.mark.parametrize("fails", [False, True])
async def test_slow_api_timing_preserves_results_and_errors_without_private_data(
    monkeypatch, caplog, fails,
) -> None:
    clock = iter([1.0, 1.8])
    monkeypatch.setattr(telegram, "perf_counter", lambda: next(clock))
    method = SendMessage(chat_id=987654321, text="Приватный текст")
    response = object()
    error = TelegramNetworkError(method=method, message="network unavailable")
    request = AsyncMock(side_effect=error) if fails else AsyncMock(return_value=response)
    bot = Bot("123456:test")
    with caplog.at_level(logging.WARNING):
        if fails:
            with pytest.raises(TelegramNetworkError) as caught:
                await telegram.TelegramRequestTiming()(request, bot, method)
            assert caught.value is error
        else:
            assert await telegram.TelegramRequestTiming()(request, bot, method) is response
    request.assert_awaited_once_with(bot, method)
    assert "SendMessage duration_ms=800" in caplog.text
    assert "987654321" not in caplog.text and "Приватный текст" not in caplog.text
    assert bot.token not in caplog.text
