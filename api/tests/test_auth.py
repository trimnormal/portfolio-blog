import base64
import json
import time
import urllib.parse

import pytest
from conftest import KEY, make_event, session_cookie

from familyapi import auth, session
from familyapi.handler import dispatch
from familyapi.web import HttpError, Request


def _jwt(claims: dict) -> str:
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()  # noqa: E731
    return f"{enc({'alg': 'RS256'})}.{enc(claims)}.sig"


def _claims(cfg, **overrides):
    return {
        "iss": cfg.issuer,
        "aud": cfg.client_id,
        "token_use": "id",
        "exp": time.time() + 300,
        "sub": "user-1",
        "email": "zach@example.com",
        "name": "Zach",
        "cognito:groups": ["family"],
        **overrides,
    }


def _start_login(cfg, return_to=None):
    resp = dispatch(
        cfg,
        Request.from_event(make_event("GET", "/api/auth/login", query={"return_to": return_to} if return_to else None)),
    )
    location = urllib.parse.urlparse(resp.headers["location"])
    params = dict(urllib.parse.parse_qsl(location.query))
    tx_cookie = resp.cookies[0].split(";")[0].split("=", 1)[1]
    return resp, location, params, tx_cookie


def _callback(cfg, tx_cookie, state, claims):
    req = Request.from_event(
        make_event(
            "GET",
            "/api/auth/callback",
            query={"code": "c0de", "state": state},
            cookies={session.OAUTH_COOKIE: tx_cookie},
        )
    )
    seen = {}

    def fake_exchange(c, code, verifier):
        seen.update(code=code, verifier=verifier)
        return {"id_token": _jwt(claims)}

    return auth.callback(cfg, req, exchange=fake_exchange), seen


def test_login_redirects_with_pkce(cfg):
    resp, location, params, tx_cookie = _start_login(cfg, "/app/kitchen/")
    assert resp.status == 302
    assert location.netloc == "auth.example.com" and location.path == "/oauth2/authorize"
    assert params["code_challenge_method"] == "S256"
    assert params["redirect_uri"] == "https://example.com/api/auth/callback"
    tx = session.verify(tx_cookie, KEY)
    assert tx["state"] == params["state"] and tx["return_to"] == "/app/kitchen/"


def test_callback_sets_session(cfg):
    _, _, params, tx_cookie = _start_login(cfg, "/app/kitchen/")
    resp, seen = _callback(cfg, tx_cookie, params["state"], _claims(cfg))
    assert resp.status == 302 and resp.headers["location"] == "/app/kitchen/"
    assert seen["code"] == "c0de" and seen["verifier"]
    cookie = next(c for c in resp.cookies if c.startswith(session.SESSION_COOKIE + "=") and "Max-Age=0" not in c)
    user = session.verify(cookie.split(";")[0].split("=", 1)[1], KEY)
    assert user["sub"] == "user-1" and user["email"] == "zach@example.com"
    assert "passkey" not in user  # no amr claim: unknown


@pytest.mark.parametrize(
    "amr,expected",
    [(["swk"], True), (["hwk"], True), (["email_otp"], False), (["pwd", "otp", "mfa"], False), ("swk", None)],
)
def test_callback_records_passkey_sign_in(cfg, amr, expected):
    _, _, params, tx_cookie = _start_login(cfg, "/app/")
    resp, _ = _callback(cfg, tx_cookie, params["state"], _claims(cfg, amr=amr))
    cookie = next(c for c in resp.cookies if c.startswith(session.SESSION_COOKIE + "=") and "Max-Age=0" not in c)
    user = session.verify(cookie.split(";")[0].split("=", 1)[1], KEY)
    assert user.get("passkey") == expected


def test_callback_rejects_state_mismatch(cfg):
    _, _, _, tx_cookie = _start_login(cfg)
    resp, _ = _callback(cfg, tx_cookie, "wrong-state", _claims(cfg))
    assert resp.status == 400
    assert not any(c.startswith(session.SESSION_COOKIE) for c in resp.cookies)


def test_callback_requires_family_group(cfg):
    _, _, params, tx_cookie = _start_login(cfg)
    resp, _ = _callback(cfg, tx_cookie, params["state"], _claims(cfg, **{"cognito:groups": []}))
    assert resp.status == 403
    assert not any(c.startswith(session.SESSION_COOKIE) for c in resp.cookies)


@pytest.mark.parametrize(
    "bad", [{"aud": "other"}, {"iss": "https://evil"}, {"token_use": "access"}, {"exp": time.time() - 1}]
)
def test_callback_rejects_bad_claims(cfg, bad):
    _, _, params, tx_cookie = _start_login(cfg)
    resp, _ = _callback(cfg, tx_cookie, params["state"], _claims(cfg, **bad))
    assert resp.status == 401


@pytest.mark.parametrize(
    "value,expected",
    [
        ("/app/kitchen/", "/app/kitchen/"),
        ("https://evil.com/app/", "/app/"),
        ("//evil.com/app/", "/app/"),
        ("/app//evil.com", "/app/"),
        ("/blog/", "/app/"),
        (None, "/app/"),
    ],
)
def test_safe_return_to(value, expected):
    assert auth.safe_return_to(value) == expected


def test_logout_clears_session(cfg):
    resp = dispatch(
        cfg, Request.from_event(make_event("POST", "/api/auth/logout", headers={"origin": "https://example.com"}))
    )
    assert resp.status == 303 and resp.headers["location"].startswith("https://auth.example.com/logout?")
    assert any(c.startswith(session.SESSION_COOKIE + "=;") and "Max-Age=0" in c for c in resp.cookies)


def test_me_requires_session(cfg):
    with pytest.raises(HttpError) as err:
        dispatch(cfg, Request.from_event(make_event("GET", "/api/me")))
    assert err.value.status == 401
    resp = dispatch(cfg, Request.from_event(make_event("GET", "/api/me", cookies=session_cookie())))
    assert json.loads(resp.body)["email"] == "zach@example.com"
    assert json.loads(resp.body)["passkey"] is None
    resp = dispatch(cfg, Request.from_event(make_event("GET", "/api/me", cookies=session_cookie(passkey=True))))
    assert json.loads(resp.body)["passkey"] is True


def test_rejects_requests_not_from_cloudfront(cfg):
    for verify in (None, "wrong"):
        with pytest.raises(HttpError) as err:
            dispatch(
                cfg, Request.from_event(make_event("GET", "/api/me", cookies=session_cookie(), origin_verify=verify))
            )
        assert err.value.status == 403


def test_rejects_cross_origin_writes(cfg):
    for origin in (None, "https://evil.com"):
        headers = {"origin": origin} if origin else {}
        with pytest.raises(HttpError) as err:
            dispatch(
                cfg,
                Request.from_event(
                    make_event(
                        "POST", "/api/kitchen/items", cookies=session_cookie(), headers=headers, body={"name": "x"}
                    )
                ),
            )
        assert err.value.status == 403


def test_unknown_route_and_method(cfg):
    with pytest.raises(HttpError) as err:
        dispatch(cfg, Request.from_event(make_event("GET", "/api/nope")))
    assert err.value.status == 404
    with pytest.raises(HttpError) as err:
        dispatch(cfg, Request.from_event(make_event("PATCH", "/api/me", headers={"origin": "https://example.com"})))
    assert err.value.status == 405


def test_return_from_passkey_page_redirects_without_session(cfg):
    _, _, _, tx_cookie = _start_login(cfg, "/app/kitchen/")
    req = Request.from_event(make_event("GET", "/api/auth/callback", cookies={session.OAUTH_COOKIE: tx_cookie}))
    resp = auth.callback(cfg, req, exchange=lambda *a: pytest.fail("must not exchange"))
    assert resp.status == 302 and resp.headers["location"] == "/app/kitchen/"
    assert not any(c.startswith(session.SESSION_COOKIE + "=") for c in resp.cookies)


def test_code_without_tx_cookie_is_rejected(cfg):
    req = Request.from_event(make_event("GET", "/api/auth/callback", query={"code": "c", "state": "s"}))
    assert auth.callback(cfg, req).status == 400


# --- Native app (iOS) handoff -------------------------------------------------------------

VERIFIER = "v" * 43 + "-native_verifier.~"
CHALLENGE = base64.urlsafe_b64encode(__import__("hashlib").sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()
WRITE = {"origin": "https://example.com"}


def _native_handoff(cfg, claims=None):
    resp = dispatch(
        cfg, Request.from_event(make_event("GET", "/api/auth/native/login", query={"challenge": CHALLENGE}))
    )
    assert resp.status == 302
    params = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(resp.headers["location"]).query))
    tx_cookie = resp.cookies[0].split(";")[0].split("=", 1)[1]
    resp, _ = _callback(cfg, tx_cookie, params["state"], claims or _claims(cfg))
    return resp


def _redeem(cfg, handoff, verifier=VERIFIER):
    return dispatch(
        cfg,
        Request.from_event(
            make_event(
                "POST", "/api/auth/native/redeem", headers=WRITE, body={"handoff": handoff, "verifier": verifier}
            )
        ),
    )


def _handoff_from(resp):
    location = urllib.parse.urlparse(resp.headers["location"])
    assert f"{location.scheme}://{location.netloc}" == auth.NATIVE_CALLBACK
    return dict(urllib.parse.parse_qsl(location.query))["handoff"]


def test_native_round_trip(cfg):
    resp = _native_handoff(cfg, _claims(cfg, amr=["swk"]))
    assert resp.status == 302
    # No session cookie in the browser session: the app gets the token by redeeming.
    assert not any(c.startswith(session.SESSION_COOKIE + "=") for c in resp.cookies)
    out = json.loads(_redeem(cfg, _handoff_from(resp)).body)
    user = session.verify(out["session"], KEY)
    assert user["sub"] == "user-1" and user["passkey"] is True
    assert out["expiresAt"] == user["exp"] and user["exp"] > time.time() + 13 * 24 * 3600
    # The token works exactly like the cookie.
    me = dispatch(
        cfg, Request.from_event(make_event("GET", "/api/me", cookies={session.SESSION_COOKIE: out["session"]}))
    )
    assert json.loads(me.body)["sub"] == "user-1"


def test_native_redeem_rejects_wrong_verifier(cfg):
    handoff = _handoff_from(_native_handoff(cfg))
    with pytest.raises(HttpError) as err:
        _redeem(cfg, handoff, verifier="w" * 43)
    assert err.value.status == 401


def test_native_redeem_rejects_expired_handoff(cfg):
    stale = session.sign(
        {"user": {"sub": "user-1"}, "challenge": CHALLENGE}, auth._handoff_key(cfg), 60, now=time.time() - 61
    )
    with pytest.raises(HttpError) as err:
        _redeem(cfg, stale)
    assert err.value.status == 401


def test_native_redeem_rejects_session_token_as_handoff(cfg):
    forged = session.sign({"user": {"sub": "user-1"}, "challenge": CHALLENGE}, KEY, 60)
    with pytest.raises(HttpError) as err:
        _redeem(cfg, forged)
    assert err.value.status == 401


def test_handoff_token_is_not_a_session(cfg):
    handoff = _handoff_from(_native_handoff(cfg))
    assert session.verify(handoff, KEY) is None
    with pytest.raises(HttpError) as err:
        dispatch(cfg, Request.from_event(make_event("GET", "/api/me", cookies={session.SESSION_COOKIE: handoff})))
    assert err.value.status == 401


def test_native_redeem_requires_same_origin(cfg):
    handoff = _handoff_from(_native_handoff(cfg))
    with pytest.raises(HttpError) as err:
        dispatch(
            cfg,
            Request.from_event(
                make_event("POST", "/api/auth/native/redeem", body={"handoff": handoff, "verifier": VERIFIER})
            ),
        )
    assert err.value.status == 403


@pytest.mark.parametrize("challenge", [None, "", "short", CHALLENGE + "x", CHALLENGE[:-1] + "="])
def test_native_login_rejects_bad_challenge(cfg, challenge):
    query = {"challenge": challenge} if challenge is not None else None
    with pytest.raises(HttpError) as err:
        dispatch(cfg, Request.from_event(make_event("GET", "/api/auth/native/login", query=query)))
    assert err.value.status == 400


@pytest.mark.parametrize("body", [None, [], {"handoff": "x"}, {"handoff": "x", "verifier": "short"}])
def test_native_redeem_rejects_bad_body(cfg, body):
    event = make_event("POST", "/api/auth/native/redeem", headers={**WRITE, "content-type": "application/json"})
    event["body"] = json.dumps(body)
    with pytest.raises(HttpError) as err:
        dispatch(cfg, Request.from_event(event))
    assert err.value.status == 400


def test_native_callback_still_requires_family_group(cfg):
    resp = _native_handoff(cfg, _claims(cfg, **{"cognito:groups": []}))
    assert resp.status == 403 and "location" not in resp.headers
