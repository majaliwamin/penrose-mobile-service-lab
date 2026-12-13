from pathlib import Path

from app.api.routes.pages import PAGES, STATIC_DIR


def test_find_phone_page_is_registered_and_present():
    assert PAGES["/find-phone"] == (
        "find_phone.html",
        "Find My Phone recovery UI",
    )
    assert (STATIC_DIR / "find_phone.html").is_file()


def test_find_phone_page_uses_only_official_provider_origins():
    page = (STATIC_DIR / "find_phone.html").read_text(encoding="utf-8")

    assert 'https://samsungfind.samsung.com/' in page
    assert 'https://smartthingsfind.samsung.com/' in page
    assert 'https://android.com/find' in page
    assert 'target="_blank" rel="noopener noreferrer"' in page


def test_find_phone_page_does_not_collect_provider_credentials():
    page = (STATIC_DIR / "find_phone.html").read_text(encoding="utf-8").lower()

    assert 'type="password"' not in page
    assert "never asks for or stores your google or samsung password" in page
    assert "device-register-form" in page
    assert "does not claim to display a live location" in page


def test_find_phone_navigation_entry_is_present():
    index = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert 'href="/find-phone"' in index
    assert "Find My Phone" in index
