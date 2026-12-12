#!/usr/bin/env python3
"""One LKQ login check for a whole workflow run (circuit breaker).

Why: LKQ rejects the HQ login ("wrong name or password"). Every catalog shard
used to try twice (5 min apart), 10 shards per run, a run every 30 min. That
is hundreds of wrong logins per day (account lockout risk) plus runner minutes
and web-server load for nothing.

What it does:
  * reads the LKQ login from HQ (suppliers.hq_credentials, env fallback);
  * remembers only an HMAC fingerprint of user+password (never the secrets);
  * same fingerprint already rejected  -> ok=false, NO login attempt
    (retried once per SG_LKQ_GATE_RETRY_H, default 24 h; an HTTP 500 answer,
    which is how LKQ currently answers a wrong login but could also be an
    LKQ outage, is re-checked every SG_LKQ_GATE_SUSPECT_H, default 3 h);
  * fingerprint verified OK recently   -> ok=true, no login (SG_LKQ_GATE_OK_H, default 6 h);
  * otherwise ONE login attempt, result stored;
  * changed password in HQ -> new fingerprint -> automatically tried again.

A network error or HTTP 5xx is not a credential rejection: it is not stored
as "bad", the run just skips LKQ this time.

Prints no secrets. Writes `ok=true|false`, `reason=...`, `changed=true|false`
to $GITHUB_OUTPUT. Always exits 0.
"""
from __future__ import annotations

import hashlib
import hmac
import http.cookiejar
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

BASE = "https://www.lkq.sk"
LOGIN = BASE + "/account/logonmobilenow"
STATE = Path(os.environ.get("SG_LKQ_GATE_STATE") or ROOT / "data" / "lkq_gate" / "state.json")


def _out(**kv: str) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    lines = "".join(f"{k}={v}\n" for k, v in kv.items())
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(lines)
    print(" ".join(f"{k}={v}" for k, v in kv.items()), flush=True)


def _fingerprint(user: str, pwd: str) -> str:
    key = (os.environ.get("HQ_SYNC_TOKEN") or "lkq-gate").encode()
    return hmac.new(key, f"v2\0{user}\0{pwd}".encode(), hashlib.sha256).hexdigest()[:24]  # v2: anti-forgery fix, forget older "bad" states


def _load() -> dict:
    try:
        data = json.loads(STATE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(data) + "\n", encoding="utf-8")


def _login_once(user: str, pwd: str) -> str:
    """Return 'ok', 'rejected', 'suspect' (HTTP 500) or 'error'. Same success test as suppliers/lkq.py."""
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    ua = {"User-Agent": "smartgaraz-bot"}
    try:
        home = opener.open(urllib.request.Request(BASE + "/", headers=ua), timeout=30).read().decode("utf-8", "replace")
        form = {"UserNameM": user.strip(), "PasswordM": pwd.strip()}
        block = re.search(r'<form[^>]+action="/account/logonmobilenow".*?</form>', home, re.S | re.I)
        tok = re.search(r'name="__RequestVerificationToken"[^>]*?value="([^"]+)"', block.group(0) if block else home, re.I)
        if tok:  # LKQ answers HTTP 500 to a login without the anti-forgery token (since 2026-12)
            form["__RequestVerificationToken"] = tok.group(1)
        body = urllib.parse.urlencode(form).encode()
        req = urllib.request.Request(
            LOGIN, data=body, method="POST",
            headers={**ua, "Referer": BASE + "/", "Origin": BASE,
                     "Content-Type": "application/x-www-form-urlencoded"},
        )
        with opener.open(req, timeout=30) as resp:
            status = resp.status
            text = resp.read().decode("utf-8", "replace").lower()
    except urllib.error.HTTPError as exc:
        if exc.code == 500:
            return "suspect"  # LKQ answers a wrong login with a bare HTTP 500 page (checked 2026-12-10)
        return "error" if exc.code >= 500 or exc.code in (403, 429) else "rejected"
    except Exception:
        return "error"
    if status >= 500:
        return "error"
    logged_in = status < 400 and ("logoff" in text or "odhlás" in text or 'name="usernamem"' not in text)
    return "ok" if logged_in else "rejected"


def _supplier_login(slug: str) -> tuple[str, str]:
    """Load suppliers/hq_credentials.py by path (stdlib only) - importing the
    `suppliers` package would pull in requests/bs4, which the plan job lacks."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("sg_hq_credentials", ROOT / "suppliers" / "hq_credentials.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.supplier_login(slug)


def main() -> int:
    if (os.environ.get("SG_LKQ_DISABLED") or "") == "1":
        _out(ok="false", reason="disabled", changed="false")
        return 0
    user, pwd = _supplier_login("lkq")
    if not (user and pwd):
        print("::warning::LKQ login missing in HQ - LKQ steps skipped")
        _out(ok="false", reason="missing", changed="false")
        return 0
    for secret in (user, pwd):
        print(f"::add-mask::{secret}")
    fp = _fingerprint(user, pwd)
    now = int(time.time())
    retry_s = int(float(os.environ.get("SG_LKQ_GATE_RETRY_H", "24")) * 3600)
    ok_s = int(float(os.environ.get("SG_LKQ_GATE_OK_H", "6")) * 3600)
    suspect_s = int(float(os.environ.get("SG_LKQ_GATE_SUSPECT_H", "3")) * 3600)
    state = _load()
    if state.get("fp") == fp:
        age = now - int(state.get("at") or 0)
        if state.get("result") == "rejected" and age < retry_s:
            print("::warning::LKQ rejected this login already (unchanged in HQ) - LKQ skipped, no new login attempt. "
                  "Fix the LKQ login in HQ; it is picked up automatically.")
            _out(ok="false", reason="known-bad", changed="false")
            return 0
        if state.get("result") == "suspect" and age < suspect_s:
            print("::warning::LKQ answered this login with HTTP 500 recently (wrong login or LKQ error) - "
                  "LKQ skipped, next check in a few hours.")
            _out(ok="false", reason="known-bad-500", changed="false")
            return 0
        if state.get("result") == "ok" and age < ok_s:
            _out(ok="true", reason="recent-ok", changed="false")
            return 0
    res = _login_once(user, pwd)
    if res == "error":
        print("::warning::LKQ unreachable or blocked (not a credential rejection) - LKQ skipped this run")
        _out(ok="false", reason="error", changed="false")
        return 0
    _save({"fp": fp, "result": res, "at": now})
    if res == "rejected":
        print("::warning::LKQ rejected the login (wrong name/password) - LKQ skipped until the login changes in HQ")
    elif res == "suspect":
        print("::warning::LKQ answered the login with HTTP 500 (wrong login or LKQ error) - LKQ skipped, re-check in a few hours")
    _out(ok="true" if res == "ok" else "false", reason=res, changed="true")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
