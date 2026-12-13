#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Doplnenie fotiek k ZVEREJNENÝM (a konceptom) produktom bez obrázka z overeného zdroja dodávateľa.

Zdroj = meta _sg_pending_image, ktorú pri importe uložil importér dodávateľa (LKQ B2B: content.lkq.cz /
autokelly.sk = LKQ skupina; Szekop/Nextis: TecDoc digital-assets.tecalliance.services). Iné hosty (napr. cudzie
e-shopy) sa NEPOUŽÍVAJÚ. Ceny/názvy/stav sa nemenia. Alt = názov produktu.
Šetrne: batch 10, pauza, shop_guard. Stav (kurzor stránky) v bot/data/photo_backfill_state.json.
Audit: meta _sg_photo_added (URL) + _sg_photo_added_at → rollback: --rollback (zmaže pridané obrázky, vráti _sg_pending_image).
  python bot/photo_backfill.py --budget-min 50 [--status publish] [--limit N] [--ids 1,2]
"""
from __future__ import annotations
import argparse, json, logging, os, sys, time
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
try:
    from shop_guard import wait_if_slow  # noqa: E402
except Exception:  # noqa: BLE001
    def wait_if_slow():
        return None

LOGGER = logging.getLogger("photo_backfill")
STATE = ROOT / "data" / "photo_backfill_state.json"
ALLOWED = {"content.lkq.cz", "digital-assets.tecalliance.services"}  # autokelly.sk dáva len logo AKXX → nie
# Obrázky zdieľané ≥3 rôznymi produktmi (logá / zástupné obrázky) – nikdy nepoužiť (zámena je horšia ako žiadna fotka).
try:
    BLOCK = set(json.loads((ROOT / "data" / "photo_url_blocklist.json").read_text()))
except Exception:  # noqa: BLE001
    BLOCK = set()


def bad_url(u: str) -> bool:
    lu = u.lower()
    return u in BLOCK or "logo" in lu or "/file/akxx/" in lu or "noimage" in lu or "no_image" in lu


def meta_of(p):
    return {m.get("key"): m.get("value") for m in p.get("meta_data") or []}


def main() -> int:
    import requests
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)-7s | %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--budget-min", type=float, default=50)
    ap.add_argument("--batch", type=int, default=10)
    ap.add_argument("--status", default="publish")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--ids", default="")
    ap.add_argument("--rollback", action="store_true")
    ap.add_argument("--sleep", type=float, default=3.0)
    a = ap.parse_args()
    base = os.environ["WC_URL"].rstrip("/") + "/wp-json/"
    url = base + "wc/v3/products"
    s = requests.Session()
    s.auth = (os.environ["WC_CONSUMER_KEY"], os.environ["WC_CONSUMER_SECRET"])
    if a.rollback:
        return rollback(s, base, a)
    st = json.loads(STATE.read_text()) if STATE.exists() else {}
    page = int(st.get(a.status, 1))
    deadline = time.time() + a.budget_min * 60
    done = skipped = 0
    seen: dict = {}
    while time.time() < deadline:
        wait_if_slow()
        params = {"status": a.status, "per_page": 100, "page": page, "orderby": "id", "order": "desc",
                  "_fields": "id,name,images,meta_data"}
        if a.ids:
            params = {"include": a.ids, "per_page": 100, "_fields": "id,name,images,meta_data"}
        r = s.get(url, timeout=180, params=params)
        if not r.ok:
            LOGGER.warning("list %s", r.status_code); time.sleep(60); continue
        rows = r.json()
        todo = []
        for p in rows:
            if p.get("images"):
                continue
            m = meta_of(p)
            pend = str(m.get("_sg_pending_image") or "")
            if not pend:
                continue
            if urlparse(pend).netloc not in ALLOWED or bad_url(pend):
                skipped += 1
                continue
            seen[pend] = seen.get(pend, 0) + 1
            if seen[pend] > 1:
                skipped += 1
                continue
            todo.append({"id": p["id"], "images": [{"src": pend, "alt": p["name"], "name": p["name"][:120]}],
                         "meta_data": [{"key": "_sg_pending_image", "value": ""}, {"key": "_sg_photo_added", "value": pend},
                                       {"key": "_sg_photo_added_at", "value": time.strftime("%Y-%m-%d %H:%M")}]})
        if a.limit:
            todo = todo[: max(0, a.limit - done)]
        for i in range(0, len(todo), a.batch):
            if time.time() > deadline:
                break
            wait_if_slow()
            chunk = todo[i:i + a.batch]
            try:
                b = s.post(url + "/batch", json={"update": chunk}, timeout=600)
                ok = b.ok
                if ok:
                    for u in b.json().get("update", []):
                        if u.get("error") or not u.get("images"):
                            LOGGER.warning("bez obrázka #%s %s", u.get("id"), json.dumps(u.get("error"))[:150])
                        else:
                            done += 1
            except Exception as e:  # noqa: BLE001
                ok = False
                LOGGER.warning("batch chyba %s", str(e)[:150])
            LOGGER.info("batch %d → %s (spolu %d)", len(chunk), "OK" if ok else "ERR", done)
            time.sleep(a.sleep if ok else 60)
        if a.ids or (a.limit and done >= a.limit):
            break
        if len(rows) < 100:
            page = 1
            st[a.status] = 1
            STATE.parent.mkdir(parents=True, exist_ok=True); STATE.write_text(json.dumps(st))
            break
        if not any(t for t in todo):
            page += 1
        else:
            # obrázky pribudli → rovnaká stránka sa (zoradené podľa id) nemení; ideme ďalej
            page += 1
        st[a.status] = page
        STATE.parent.mkdir(parents=True, exist_ok=True); STATE.write_text(json.dumps(st))
    print("SG_RESULT " + json.dumps({"ok": True, "images": done, "skipped_foreign_host": skipped, "page": page}), flush=True)
    return 0


def rollback(s, base, a):
    """Odstráni obrázky pridané týmto skriptom (podľa meta _sg_photo_added) a vráti _sg_pending_image."""
    wp = None
    if os.environ.get("WP_USER") and os.environ.get("WP_APP_PASSWORD"):
        import requests
        wp = requests.Session(); wp.auth = (os.environ["WP_USER"], os.environ["WP_APP_PASSWORD"])
    ids = [int(x) for x in a.ids.split(",") if x.strip()] if a.ids else []
    n = 0
    for st in ("publish", "draft"):
        page = 1
        while True:
            params = {"status": st, "per_page": 100, "page": page, "_fields": "id,images,meta_data"}
            if ids:
                params = {"include": ",".join(map(str, ids)), "per_page": 100, "_fields": "id,images,meta_data"}
            rows = s.get(base + "wc/v3/products", params=params, timeout=180).json()
            for p in rows:
                m = meta_of(p)
                if not m.get("_sg_photo_added"):
                    continue
                s.put(base + f"wc/v3/products/{p['id']}", json={"images": [], "meta_data": [
                    {"key": "_sg_pending_image", "value": m["_sg_photo_added"]}, {"key": "_sg_photo_added", "value": ""}]}, timeout=120)
                if wp:
                    for im in p.get("images") or []:
                        wp.delete(base + f"wp/v2/media/{im['id']}", params={"force": "true"}, timeout=60)
                n += 1
            if ids or len(rows) < 100:
                break
            page += 1
        if ids:
            break
    print("rollback", n)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
