"""Produkt u dodávateľa už nie je v ponuke (HK99, 2.1.2027).

Keď dodávateľská stránka zmizne (HTTP 404/410, LKQ „Tento produkt již není aktuální.“,
ideo presmeruje na /404) alebo variant zmizne zo stránky rodiny, synchronizácia cien/skladu
to doteraz počítala ako chybu a produkt ostal v pôvodnom stave (často „skladom“).
Teraz sa taký produkt nastaví na Nedostupné (outofstock), stránka ostáva zverejnená a indexovateľná.
Blokácie (401/403/429/468/503), timeouty a chyby siete NIKDY neznamenajú „vypredané“.
"""
from __future__ import annotations

import re
import time
from typing import Any, Dict, Optional

GONE_META = "_sg_supplier_gone"
_GONE_TEXT = ("není aktuální", "nie je aktuálny", "nie je aktualny")
_BLOCK = {401, 403, 429, 468, 503}


def _status_of(exc: BaseException) -> Optional[int]:
    resp = getattr(exc, "response", None)
    code = getattr(resp, "status_code", None)
    return int(code) if isinstance(code, int) else None


def _page_gone(status: int, final_url: str, text: str) -> Optional[bool]:
    if status in _BLOCK:
        return None
    import html as _html
    low = _html.unescape(text or "").lower()
    if status in (404, 410):
        # LKQ 404 „stránka neexistuje“ pri zlom slugu nie je dôkaz; „není aktuální“ áno.
        if "lkq.sk" in (final_url or ""):
            return any(t in low for t in _GONE_TEXT)
        return True
    if status == 200:
        if re.search(r"/404/?$", final_url or ""):
            return True
        return False
    return None


def _ideo_variant_gone(url: str, text: str) -> Optional[bool]:
    base, _, art = url.partition("#")
    if not art:
        return None
    if "table-variant" not in text:
        return None
    titles = set(re.findall(r'<strong title="([^"]+)"', text))
    if not titles:
        return None
    return art.strip() not in titles


def check_gone(url: str, exc: Optional[BaseException] = None, session: Any = None) -> Optional[bool]:
    """True = dodávateľ produkt už neponúka, False = stránka existuje, None = nevieme (nič nemeniť)."""
    if not url:
        return None
    if exc is not None:
        st = _status_of(exc)
        if st in _BLOCK:
            return None
        if st is None and exc.__class__.__name__ not in ("HTTPError",):
            return None
    import requests
    sess = session or requests.Session()
    try:
        r = sess.get(url.split("#")[0], timeout=30, allow_redirects=True,
                     headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"})
    except Exception:  # noqa: BLE001
        return None
    verdict = _page_gone(r.status_code, str(r.url), r.text)
    if verdict is False and "ideo.sk" in url:
        vg = _ideo_variant_gone(url, r.text)
        if vg is not None:
            return vg
    return verdict


def gone_payload(product: Dict[str, Any], supplier: str, reason: str = "") -> Dict[str, Any]:
    """WC update: Nedostupné, bez zmeny stavu publikovania."""
    now = time.strftime("%Y-%m-%d %H:%M")
    label = (supplier or "dodávateľ").upper() if supplier else "Dodávateľ"
    return {
        "id": int(product["id"]),
        "stock_status": "outofstock",
        "manage_stock": False,
        "meta_data": [
            {"key": "_sg_avail", "value": "na"},
            {"key": "_sg_avail_src", "value": f"{label}: {reason or 'produkt už nie je v ponuke dodávateľa'}"[:190]},
            {"key": "_sg_avail_checked", "value": now},
            {"key": "_sg_avail_oos", "value": "1"},
            {"key": GONE_META, "value": f"{supplier} {now}".strip()},
        ],
    }


def already_gone(product: Dict[str, Any]) -> bool:
    m = {x.get("key"): x.get("value") for x in (product.get("meta_data") or []) if isinstance(x, dict)}
    return product.get("stock_status") == "outofstock" and bool(m.get(GONE_META))


def clear_gone_meta(payload: Dict[str, Any], product: Dict[str, Any]) -> None:
    """Dodávateľ produkt znova ponúka → zruš príznak."""
    m = {x.get("key"): x.get("value") for x in (product.get("meta_data") or []) if isinstance(x, dict)}
    if m.get(GONE_META):
        payload.setdefault("meta_data", []).append({"key": GONE_META, "value": ""})
