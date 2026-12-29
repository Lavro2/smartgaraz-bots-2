"""Supplier logins + bot settings from SmartGaraz HQ, with env-var fallback.

Usage:
    from suppliers.hq_credentials import supplier_login, bot_settings
    user, pwd = supplier_login("lkq")            # HQ first, then LKQ_USER / LKQ_PASSWORD
    cfg = bot_settings("heijunka-parts-nightly.yml")  # {} when HQ unreachable

Env: HQ_SYNC_TOKEN (GitHub secret), HQ_URL (default https://hq.smartgaraz.sk).
Never logs secret values.
"""
from __future__ import annotations
import json, os, sys, urllib.error, urllib.parse, urllib.request

HQ_URL = os.environ.get("HQ_URL", "https://hq.smartgaraz.sk").rstrip("/")
_cache: dict[str, dict] = {}

ENV_NAMES = {
    "protec": ("PROTEC_USER", "PROTEC_PASSWORD"),
    "pro-tec": ("PROTEC_USER", "PROTEC_PASSWORD"),
    "metabond": ("METABOND_USER", "METABOND_PASSWORD"),  # supplier -> (user env, password env); extend as needed
    "lkq": ("LKQ_USER", "LKQ_PASSWORD"),
    "szekop": ("SZEKOP_USER", "SZEKOP_PASSWORD"),
    "wurth": ("WURTH_USER", "WURTH_PASSWORD"),
    "4cars": ("FOURCARS_USER", "FOURCARS_PASSWORD"),
}

# Opakovanie pri prechodnom výpadku HQ (429/5xx/sieť): 5 pokusov, ~2 min spolu.
HQ_ATTEMPTS = int(os.environ.get("SG_HQ_ATTEMPTS", "5"))
HQ_BACKOFF_S = (10, 20, 40, 50)
HQ_BUDGET_S = 120
_unreachable = False  # posledné volanie HQ zlyhalo (výpadok, nie chýbajúce údaje)


def hq_unreachable() -> bool:
    """True, ak posledné volanie HQ zlyhalo aj po opakovaní (HQ nedostupné)."""
    return _unreachable


def _marker(slug: str) -> str:
    return "SG_HQ_CREDS_" + slug.upper().replace("-", "_")


def _get(path: str, params: dict) -> dict | None:
    global _unreachable
    tok = os.environ.get("HQ_SYNC_TOKEN", "").strip()
    if not tok:
        return None
    import time
    url = f"{HQ_URL}{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {tok}", "User-Agent": "smartgaraz-bot"})
    t0 = time.monotonic()
    for n in range(1, HQ_ATTEMPTS + 1):
        retry = True
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                data = json.loads(r.read().decode("utf-8"))
            _unreachable = False
            return data if isinstance(data, dict) else {}
        except urllib.error.HTTPError as e:
            retry = e.code == 429 or e.code >= 500
            why = f"HTTP {e.code}"
        except Exception as e:  # network etc.
            why = type(e).__name__
        wait = HQ_BACKOFF_S[min(n - 1, len(HQ_BACKOFF_S) - 1)]
        if not retry or n == HQ_ATTEMPTS or time.monotonic() - t0 + wait > HQ_BUDGET_S:
            break
        print(f"[hq] {path} {params} -> {why}, pokus {n}/{HQ_ATTEMPTS}, znova o {wait}s", file=sys.stderr)
        time.sleep(wait)
    _unreachable = retry  # 4xx (napr. 401/404) nie je výpadok HQ
    print(f"[hq] {path} {params} -> {why}{' (po ' + str(n) + ' pokusoch)' if retry and n > 1 else ''}, using env fallback", file=sys.stderr)
    return None

def supplier_profile(slug: str) -> dict:
    slug = slug.lower()
    if slug in _cache:
        return _cache[slug]
    ue, pe = ENV_NAMES.get(slug, (f"{slug.upper()}_USER", f"{slug.upper()}_PASSWORD"))
    # Rodičovský proces už načítal login z HQ a dal ho do env (+ značka) → podproces
    # HQ znova nevolá (pri výpadku HQ by inak každý podproces čakal na opakovanie).
    if os.environ.get(_marker(slug)) == "1" and os.environ.get(ue, "").strip() and os.environ.get(pe, "").strip():
        _cache[slug] = {"username": os.environ[ue].strip(), "password": os.environ[pe].strip()}
        return _cache[slug]
    d = _get("/api/sync/credentials", {"supplier": slug})
    if d is None:
        return {}  # zlyhanie sa necachuje – ďalšie volanie to skúsi znova
    _cache[slug] = d
    if d.get("username") and d.get("password"):
        os.environ[ue], os.environ[pe] = str(d["username"]), str(d["password"])
        os.environ[_marker(slug)] = "1"
    return d

def supplier_login(slug: str) -> tuple[str, str]:
    p = supplier_profile(slug)
    ue, pe = ENV_NAMES.get(slug.lower(), (f"{slug.upper()}_USER", f"{slug.upper()}_PASSWORD"))
    user = (p.get("username") or os.environ.get(ue, "") or "").strip()
    pwd = (p.get("password") or os.environ.get(pe, "") or "").strip()
    src = "HQ" if p.get("password") else "env"
    if os.environ.get("HQ_CRED_QUIET") != "1":
        print(f"[hq] {slug}: login from {src}{' (missing!)' if not (user and pwd) else ''}", file=sys.stderr)
    return user, pwd

def bot_settings(workflow_file: str) -> dict:
    d = _get("/api/sync/bot", {"workflow": workflow_file}) or {}
    s = d.get("settings")
    return s if isinstance(s, dict) else {}

def apply_env_overrides(workflow_file: str) -> dict:
    """Export HQ settings as env (BOT_LIMIT, BOT_BATCH, BOT_SUPPLIERS) unless already set."""
    s = bot_settings(workflow_file)
    if s.get("limit"): os.environ.setdefault("BOT_LIMIT", str(s["limit"]))
    if s.get("batch"): os.environ.setdefault("BOT_BATCH", str(s["batch"]))
    if s.get("suppliers"): os.environ.setdefault("BOT_SUPPLIERS", ",".join(s["suppliers"]))
    return s

if __name__ == "__main__":  # CLI: python -m suppliers.hq_credentials (cwd bot/) lkq  -> exports to $GITHUB_ENV (masked)
    ghenv = os.environ.get("GITHUB_ENV")
    for slug in sys.argv[1:]:
        u, p = supplier_login(slug)
        ue, pe = ENV_NAMES.get(slug, (f"{slug.upper()}_USER", f"{slug.upper()}_PASSWORD"))
        for v in (u, p):
            if v: print(f"::add-mask::{v}")
        if ghenv and u and p:
            with open(ghenv, "a") as f:
                f.write(f"{ue}={u}\n{pe}={p}\n")


def export_logins(*slugs: str) -> None:
    """Put HQ logins into os.environ (LKQ_USER/LKQ_PASSWORD …) so legacy scripts
    that read env directly use HQ too. HQ wins; existing env stays when HQ has none."""
    for slug in slugs or tuple(ENV_NAMES):
        p = supplier_profile(slug)
        if p.get("username") and p.get("password"):
            ue, pe = ENV_NAMES.get(slug, (f"{slug.upper()}_USER", f"{slug.upper()}_PASSWORD"))
            os.environ[ue], os.environ[pe] = p["username"], p["password"]
