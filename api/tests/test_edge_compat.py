"""Run the real CloudFront app-gate function in Node against cookies signed by the Python API.

Node's `crypto` matches the subset CloudFront Functions provide (createHmac), so this proves the
two implementations agree on the cookie format. Skipped if node isn't installed.
"""

import json
import pathlib
import shutil
import subprocess

import pytest

from familyapi import session

ROOT = pathlib.Path(__file__).resolve().parents[2]
GATE = ROOT / "terraform" / "cf-functions" / "app-gate.js"
KEY = "edge-test-key-abcdef0123456789"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def run_gate(tmp_path, cookie_value, uri="/app/kitchen/"):
    source = GATE.read_text().replace("${session_key}", KEY)
    script = tmp_path / "gate.cjs"
    script.write_text(source + "\nmodule.exports = handler;\n")
    event = {
        "request": {
            "uri": uri,
            "cookies": {} if cookie_value is None else {session.SESSION_COOKIE: {"value": cookie_value}},
        }
    }
    runner = (
        f"const h = require({json.dumps(str(script))});process.stdout.write(JSON.stringify(h({json.dumps(event)})));"
    )
    out = subprocess.run(["node", "-e", runner], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def test_valid_cookie_passes_and_rewrites_index(tmp_path):
    cookie = session.sign({"sub": "u1", "name": "Zoë"}, KEY, 3600)
    result = run_gate(tmp_path, cookie)
    assert result.get("uri") == "/app/kitchen/index.html"


def test_missing_cookie_redirects_to_login(tmp_path):
    result = run_gate(tmp_path, None)
    assert result["statusCode"] == 302
    assert result["headers"]["location"]["value"] == "/api/auth/login?return_to=%2Fapp%2Fkitchen%2F"


@pytest.mark.parametrize(
    "make_cookie",
    [
        lambda: session.sign({"sub": "u1"}, KEY, -10),  # expired
        lambda: session.sign({"sub": "u1"}, "some-other-key", 3600),  # wrong key
        lambda: (lambda t: t[:-1] + ("1" if t[-1] == "0" else "0"))(session.sign({"sub": "u1"}, KEY, 3600)),  # tampered
        lambda: "garbage",
    ],
)
def test_invalid_cookies_redirect(tmp_path, make_cookie):
    assert run_gate(tmp_path, make_cookie())["statusCode"] == 302


def test_directory_without_slash_redirects(tmp_path):
    cookie = session.sign({"sub": "u1"}, KEY, 3600)
    result = run_gate(tmp_path, cookie, uri="/app/kitchen")
    assert result["statusCode"] == 302 and result["headers"]["location"]["value"] == "/app/kitchen/"
