from web_links import web_url


def test_defaults_to_the_current_site_root(monkeypatch):
    monkeypatch.delenv("FOODIEDOG_WEB_BASE_URL", raising=False)

    assert web_url("/u/direct") == "https://twtools.xyz/u/direct"


def test_base_url_moves_every_link_under_the_prefix(monkeypatch):
    monkeypatch.setenv("FOODIEDOG_WEB_BASE_URL", "https://twtools.xyz/platform/foodiedog/")

    assert web_url("/u/redirect?next=/u/polls") == "https://twtools.xyz/platform/foodiedog/u/redirect?next=/u/polls"
