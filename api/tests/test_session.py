from familyapi import session

KEY = "k" * 32


def test_round_trip():
    token = session.sign({"sub": "abc", "email": "a@b.c"}, KEY, 60, now=1000)
    assert session.verify(token, KEY, now=1001) == {"sub": "abc", "email": "a@b.c", "exp": 1060}


def test_expired():
    token = session.sign({"sub": "abc"}, KEY, 60, now=1000)
    assert session.verify(token, KEY, now=1060) is None


def test_wrong_key():
    token = session.sign({"sub": "abc"}, KEY, 60)
    assert session.verify(token, "other-key") is None


def test_tampered_payload():
    token = session.sign({"sub": "abc"}, KEY, 60)
    body, mac = token.split(".")
    forged = bytes.fromhex(body).replace(b"abc", b"xyz").hex()
    assert session.verify(f"{forged}.{mac}", KEY) is None


def test_garbage():
    for value in (None, "", "nodot", "a.b.c", "zz.zz", "00.00"):
        assert session.verify(value, KEY) is None


def test_non_ascii_payload_is_ascii_hex():
    token = session.sign({"name": "Zoë"}, KEY, 60)
    assert all(b < 128 for b in bytes.fromhex(token.split(".")[0]))
    assert session.verify(token, KEY)["name"] == "Zoë"


def test_cookie_attributes():
    cookie = session.set_cookie(session.SESSION_COOKIE, "v", 10)
    for attr in ("__Host-session=v", "Path=/", "Secure", "HttpOnly", "SameSite=Lax", "Max-Age=10"):
        assert attr in cookie
    assert "Domain" not in cookie
