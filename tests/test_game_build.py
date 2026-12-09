import pytest
from aiohttp import web

from tg_drop_bot.services import game_page


def test_experimental_build_is_used_for_page_cache_and_client_binding(monkeypatch):
    commit = "1a2b3c4d" * 5
    monkeypatch.setattr(game_page, "__build__", commit)
    html = game_page.render_game_page(
        '<!--CAPTCHA_METADATA--><script src="app.js?v=__GAME_CLIENT_VERSION__"></script>',
        captcha=False,
    )
    assert f'content="{commit}"' in html and f'app.js?v={commit}' in html
    game_page.require_current_game_client({"clientVersion": commit})
    for stale in ("0.40.0", "9" * 40):
        with pytest.raises(web.HTTPConflict):
            game_page.require_current_game_client({"clientVersion": stale})
