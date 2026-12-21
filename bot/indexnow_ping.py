"""Best-effort IndexNow hlásenie zverejnených produktových URL (Bing, Seznam, Yandex...).

Chyba IndexNow nikdy nezastaví import: všetko je v try/except a len sa zaloguje.
Kľúč je rovnaký ako v ideo_seo.py (Rank Math ho servíruje na webe).
"""
from __future__ import annotations

import logging
from typing import Any, Iterable, List, Optional

LOG = logging.getLogger("indexnow")

HOST = "www.smartgaraz.sk"
INDEXNOW_KEY = "8f5418eb2dfb4bff8e89d155f1e143ec"
ENDPOINT = "https://api.indexnow.org/indexnow"
CHUNK = 9000


def url_from_wc_row(row: Any) -> Optional[str]:
    """Vráti permalink, ak je produkt zverejnený a URL patrí nášmu webu."""
    if not isinstance(row, dict):
        return None
    if str(row.get("status") or "") != "publish":
        return None
    if str(row.get("catalog_visibility") or "visible") == "hidden":
        return None
    url = str(row.get("permalink") or "")
    if not url.startswith(f"https://{HOST}/") or "?" in url:
        return None
    return url


def submit(urls: Iterable[str], *, dry_run: bool = False, session: Any = None) -> int:
    """Odošle URL na IndexNow. Vracia počet odoslaných URL (0 pri dry-run/chybe)."""
    try:
        uniq: List[str] = sorted({u for u in urls if u})
        if not uniq:
            return 0
        if dry_run:
            LOG.info("IndexNow: dry-run, neodosielam %d URL", len(uniq))
            return 0
        if session is None:
            import requests

            session = requests
        sent = 0
        for i in range(0, len(uniq), CHUNK):
            part = uniq[i : i + CHUNK]
            try:
                r = session.post(
                    ENDPOINT,
                    json={
                        "host": HOST,
                        "key": INDEXNOW_KEY,
                        "keyLocation": f"https://{HOST}/{INDEXNOW_KEY}.txt",
                        "urlList": part,
                    },
                    timeout=60,
                )
                code = int(getattr(r, "status_code", 0) or 0)
                LOG.info("IndexNow HTTP %s pre %d URL", code, len(part))
                if code in (200, 202):
                    sent += len(part)
            except Exception as exc:  # noqa: BLE001
                LOG.warning("IndexNow zlyhal (import pokračuje): %s", exc)
        return sent
    except Exception as exc:  # noqa: BLE001
        LOG.warning("IndexNow zlyhal (import pokračuje): %s", exc)
        return 0
