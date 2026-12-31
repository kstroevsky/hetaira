"""SAFE-09/11/12/14: owner-facing Russian texts keep placeholders and no real names."""

from community_bot.texts_ru import (
    ANNOUNCEMENT,
    ANNOUNCEMENT_DATE,
    ANNOUNCEMENT_DESK,
    ANNOUNCEMENT_PUBLIC,
    OWNER_NAME,
    PRIVACY,
    PROFILE,
)


def test_owner_texts_keep_placeholders() -> None:
    assert OWNER_NAME == "[имя владельца]"
    assert ANNOUNCEMENT_DATE == "[дата]"
    assert ANNOUNCEMENT_DATE in ANNOUNCEMENT
    assert OWNER_NAME in PRIVACY
    assert OWNER_NAME in PROFILE
    assert "/missed" in ANNOUNCEMENT
    assert "/privacy" in PROFILE
    assert "/stop" in ANNOUNCEMENT_DESK
    assert ANNOUNCEMENT_DESK in PRIVACY
    assert "/helper_on" in ANNOUNCEMENT_PUBLIC
    assert ANNOUNCEMENT_PUBLIC not in PRIVACY
    assert "Никому её не показываю" in ANNOUNCEMENT
