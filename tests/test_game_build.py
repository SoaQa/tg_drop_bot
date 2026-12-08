"""Commit-based client isolation does not require experimental release numbers."""

import pytest
from aiohttp import web

from tg_drop_bot.services import game_page


def test_experimental_commit_controls_page_cache_and_client_acceptance(monkeypatch):
    commit = "1a2b3c4d" * 5
    monkeypatch.setattr(game_page, "__build__", commit)
    html = game_page.render_game_page(
        '<!--CAPTCHA_METADATA--><script src="app.js?v=__GAME_CLIENT_VERSION__"></script>',
        captcha=False, local_replay=True,
    )
    assert f'content="{commit}"' in html and f'app.js?v={commit}' in html
    game_page.require_current_game_client({"clientVersion": commit})
    for stale in ("0.46.0", "9" * 40):
        with pytest.raises(web.HTTPConflict):
            game_page.require_current_game_client({"clientVersion": stale})
