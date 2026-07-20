from app import steam_openid


def test_build_login_url_contains_return_to():
    url = steam_openid.build_login_url("https://example.com")
    assert url.startswith("https://steamcommunity.com/openid/login?")
    assert "openid.return_to=https%3A%2F%2Fexample.com%2Fauth%2Fsteam%2Fcallback" in url
    assert "openid.mode=checkid_setup" in url


def test_build_login_url_strips_trailing_slash():
    url = steam_openid.build_login_url("https://example.com/")
    assert "example.com%2Fauth%2Fsteam%2Fcallback" in url
