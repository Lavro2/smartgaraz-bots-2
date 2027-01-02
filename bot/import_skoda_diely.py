#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Import celého katalógu Škoda-diely.sk → SMARTgaráž (WooCommerce) + párovanie dodávateľov.

  python bot/import_skoda_diely.py crawl   [--limit N] [--delay 2]     # šetrné sťahovanie stránok do cache (checkpoint)
  python bot/import_skoda_diely.py match                              # dokonalá zhoda s existujúcimi produktmi (bez zápisu)
  python bot/import_skoda_diely.py import  [--limit 50] [--apply]      # nové produkty (publikované) / existujúce = len zdroj
  python bot/import_skoda_diely.py prices  [--apply]                  # obnova cien/skladu + pravidlo najrýchlejšieho dodávateľa
  python bot/import_skoda_diely.py rollback --backup FILE [--apply]   # návrat zmien z konkrétnej zálohy

Pravidlá:
- SKU nového produktu = OE číslo (normalizované). Rovnaké OE + rovnaká značka už v obchode → nevytvára sa duplicita,
  Škoda-diely.sk sa len pridá ako zdroj (tabuľka sg_supplier_sources). Zhoda musí byť dokonalá: rovnaké číslo dielu
  A rovnaká značka/výrobca, bez konfliktu strany L/P, balenia, variantu; ak je EAN na oboch stranách, musí byť rovnaký.
  Čokoľvek slabšie ide len do zoznamu na kontrolu (sg_supplier_match_review). Párovanie nikdy nemení údaje produktu.
- NC = cena Škoda-diely.sk s DPH (verejná cena, bez B2B zľavy). PC = pricing.calculate_retail (35 % + paušál 0,60 €, nahor na ,90).
- Pred každým zápisom záloha do /workspace/backups/hk103-skoda/.
"""
from __future__ import annotations

import argparse
import html as _html
import json
import os
import re
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

BOT = Path(__file__).resolve().parent
sys.path.insert(0, str(BOT))

WORK = Path(os.environ.get("HK103_WORK", "/workspace/hk103-skoda"))
CACHE = WORK / "pages"
STATE = WORK / "state"
BACKUP = Path(os.environ.get("SG_SKODA_BACKUP", "/workspace/backups/hk103-skoda"))
for d in (CACHE, STATE, BACKUP):
    d.mkdir(parents=True, exist_ok=True)

SUPPLIER = "koda-diely-sk"       # HQ slug (suppliers.id 14)
SUPPLIER_NAME = "Škoda-diely.sk"
BASE = "https://www.skoda-diely.sk"


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ------------------------------------------------------------------ helpers
def fold(s) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", s).strip()


ORIG = {"originalni dil vag", "originalny diel vag", "vag", "skoda", "oem skoda", "oem vag", "volkswagen oe", "vw oe",
        "oe vag", "original dil vag"}
ALIAS = {"febi bilstein": "febi", "mann-filter": "mann", "mann filter": "mann", "knecht": "mahle", "cina": "cina",
         "lemforder": "lemforder", "schaeffler luk": "luk"}


def brand_key(b) -> str:
    f = fold(b)
    if f in ORIG or "originalni dil vag" in f or "originalny diel vag" in f or f.startswith("oem skoda"):
        return "VAG-ORIGINAL"
    return ALIAS.get(f, f)


def side_of(name) -> str:
    f = fold(name).replace("-", " ")
    both = bool(re.search(r"\bp/l\b|\bl/p\b|lav\w* aj prav\w*|prav\w* aj lav\w*|lavy/pravy|obojstrann", f))
    if both:
        return "LP"
    L = bool(re.search(r"\b(lav\w*|l)\b", f))
    P = bool(re.search(r"\b(prav\w*|p)\b", f))
    if L and P:
        return "LP"
    return "L" if L else ("P" if P else "")


def pack_of(name, meta: Optional[dict] = None) -> set:
    f = fold(name).replace("-", " ")
    vals = set()
    for m in re.finditer(r"(\d+(?:[.,]\d+)?)\s*(l|ml|kg|g|ks|kusov|dielna|dielov)\b", f):
        vals.add(m.group(1).replace(",", ".") + m.group(2))
    meta = meta or {}
    if meta.get("_sg_oil_pack_l"):
        vals.add(str(meta["_sg_oil_pack_l"]).replace(",", ".") + "l")
    if meta.get("_sg_pack_qty") and str(meta.get("_sg_pack_qty")) not in ("", "1", "0"):
        vals.add(str(meta["_sg_pack_qty"]) + "ks")
    if re.search(r"\bsad[ayu]\b", f):
        vals.add("sada")
    return vals


def wc_auth():
    if os.environ.get("WC_URL") and os.environ.get("WC_CONSUMER_KEY"):
        return (os.environ["WC_URL"].rstrip("/"), os.environ["WC_CONSUMER_KEY"], os.environ["WC_CONSUMER_SECRET"])
    d = json.load(open("/workspace/.deploy/hc/wckey.json"))["data"]
    def pick(*ks):
        for k in ks:
            if d.get(k):
                return d[k]
    return ((pick("url", "WC_URL", "site") or "https://smartgaraz.sk").rstrip("/"),
            pick("consumer_key", "key", "WC_CONSUMER_KEY", "ck"), pick("consumer_secret", "secret", "WC_CONSUMER_SECRET", "cs"))


class WC:
    def __init__(self):
        import requests
        self.url, ck, cs = wc_auth()
        self.s = requests.Session()
        self.s.auth = (ck, cs)
        self.s.headers["User-Agent"] = "smartgaraz-bot-skoda-diely"

    def req(self, method, path, **kw):
        for attempt in range(5):
            try:
                r = self.s.request(method, self.url + "/wp-json/wc/v3" + path, timeout=180, **kw)
            except Exception as e:
                log("WC chyba", type(e).__name__)
                time.sleep(10 * (attempt + 1))
                continue
            if r.status_code in (429, 500, 502, 503, 504, 508):
                time.sleep(20 * (attempt + 1))
                continue
            return r
        return r

    def get(self, path, **params):
        return self.req("GET", path, params=params)


def db():
    sys.path.insert(0, "/workspace/4cars-hq")
    from db import conn
    return conn()


def load_catalog() -> List[dict]:
    from suppliers.skoda_diely import norm_code, slug_info
    sm = WORK / "sitemap.xml"
    urls = [u for u in re.findall(r"<loc>(.*?)</loc>", sm.read_text(encoding="utf-8")) if "/nahradny-diel/" in u]
    out = []
    for u in urls:
        si = slug_info(u)
        out.append({"url": u, "oe": norm_code(si["oe"]), "brand_slug": si["brand_slug"], "id": si["id"],
                    "slug": u.rsplit("/", 1)[1][:-5]})
    return out


def cache_path(site_id: str) -> Path:
    return CACHE / f"{site_id}.json"


def load_cached(site_id: str) -> Optional[dict]:
    p = cache_path(site_id)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None
    return None


# ------------------------------------------------------------------ crawl
def cmd_crawl(a) -> int:
    from suppliers.skoda_diely import SkodaDielySupplier, parse_product_html
    sup = SkodaDielySupplier()
    delay = float(a.delay)
    cat = load_catalog()
    todo = [c for c in cat if load_cached(c["id"]) is None]
    if a.priority:
        pri = json.loads((STATE / "priority_ids.json").read_text())
        if a.new_first:
            pri = json.loads((STATE / "new_original_ids.json").read_text()) + pri
        order = {sid: i for i, sid in enumerate(pri)}
        todo.sort(key=lambda c: order.get(c["id"], 10**9))
    log(f"katalóg {len(cat)} URL, v cache {len(cat) - len(todo)}, na stiahnutie {len(todo)}")
    n = 0
    for c in todo:
        if a.limit and n >= a.limit:
            break
        t = time.time()
        try:
            r = sup.http.session.get(c["url"], timeout=60, headers={"User-Agent": "Mozilla/5.0 (compatible; SmartGarazBot/1.0)"})
            code = r.status_code
            final = r.url
            d = parse_product_html(r.text, final) if code == 200 else None
        except Exception as e:
            code, final, d = type(e).__name__, c["url"], None
        rec = {"site_id": c["id"], "sitemap_url": c["url"], "http": code, "fetched_at": datetime.now().isoformat(timespec="seconds")}
        if d:
            d["fitment"] = d.get("fitment", [])[:400]
            rec.update(d)
        elif code in (404, 410):
            rec["gone"] = True
        else:
            log("preskakujem", c["id"], code)
            time.sleep(max(delay, 10))
            continue
        dest = cache_path(c["id"])
        tmp = dest.with_suffix(".tmp")
        tmp.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, dest)
        n += 1
        if n % 50 == 0:
            log(f"stiahnutých {n}")
        time.sleep(max(0.0, delay - (time.time() - t)))
    log(f"hotovo, stiahnutých {n}")
    return 0


# ------------------------------------------------------------------ our products
def load_products() -> List[dict]:
    from suppliers.skoda_diely import norm_code
    c = db()
    cur = c.cursor()
    cur.execute("SELECT id, sku, name, brand, supplier, supplier_sku, status, stock_status, price, supplier_url, raw FROM wc_products")
    prods = []
    for p in cur.fetchall():
        try:
            raw = json.loads(p.pop("raw") or "{}")
        except Exception:
            raw = {}
        meta = {m.get("key"): m.get("value") for m in raw.get("meta_data") or [] if isinstance(m, dict)}
        p["meta"] = meta
        codes = set()
        for v in [p.get("sku"), p.get("supplier_sku"), meta.get("_mpn"), meta.get("_supplier_sku")]:
            nn = norm_code(v)
            if nn and len(nn) >= 4:
                codes.add(nn)
        if p.get("supplier") == "qparts":
            m = re.match(r"QP-[A-Z0-9]+-(.+)$", str(p.get("sku") or ""))
            if m:
                codes.add(norm_code(m.group(1)))
        p["codes"] = codes
        refs = set()
        for k in ("_sg_oe_numbers", "_oem_number", "_oem_numbers"):
            v = meta.get(k)
            if isinstance(v, list):
                v = "|".join(map(str, v))
            for x in re.split(r"[|,;]", str(v or "")):
                nn = norm_code(x)
                if nn and len(nn) >= 4:
                    refs.add(nn)
        p["refs"] = refs
        p["bkey"] = brand_key(p.get("brand") or meta.get("_sg_brand") or "")
        eans = set()
        for k in ("_ean", "_gpg_gtin", "_gtin"):
            e = re.sub(r"\D", "", str(meta.get(k) or ""))
            if len(e) >= 8:
                eans.add(e.lstrip("0"))
        p["eans"] = eans
        p["side"] = side_of(p.get("name"))
        p["pack"] = pack_of(p.get("name"), meta)
        for k in ("price",):
            if p.get(k) is not None:
                p[k] = float(p[k])
        prods.append(p)
    c.close()
    return prods


def index_products(prods):
    idx = defaultdict(list)
    for p in prods:
        for code in p["codes"] | p["refs"]:
            idx[code].append(p)
    return idx


def compare(cat_oe: str, cat_brand: str, cat_name: str, cat_eans: set, p: dict) -> List[str]:
    """Prázdny zoznam = dokonalá zhoda; inak dôvody, prečo nie."""
    reasons = []
    if not cat_brand or not p["bkey"] or p["bkey"] != cat_brand:
        reasons.append("iná alebo neznáma značka")
    if cat_oe not in p["codes"]:
        reasons.append("zhoda len cez OE krížový odkaz")
    cs, ps = side_of(cat_name), p["side"]
    if cs and ps and cs != ps and "LP" not in (cs, ps):
        reasons.append("iná strana L/P")
    cp, pp = pack_of(cat_name), p["pack"]
    if cp and pp and cp != pp:
        reasons.append("iné balenie")
    if cat_eans and p["eans"] and not (cat_eans & p["eans"]):
        reasons.append("iný EAN")
    return reasons


def catalog_brand(rec: dict) -> str:
    if rec.get("original"):
        return "VAG-ORIGINAL"
    if rec.get("brand"):
        return brand_key(rec["brand"])
    b = rec.get("brand_slug", "")
    return "VAG-ORIGINAL" if b in ("skoda", "oe") else brand_key(b)


def match_catalog(prods, only_cached=True):
    idx = index_products(prods)
    cat = load_catalog()
    perfect, review, new = [], [], []
    for c in cat:
        rec = load_cached(c["id"])
        if rec is None:
            if only_cached:
                continue
            rec = dict(c)
        if rec.get("gone"):
            continue
        oe = rec.get("oe") or c["oe"]
        from suppliers.skoda_diely import norm_code
        oe = norm_code(oe)
        brand = catalog_brand({**c, **rec})
        name = (rec.get("name") or "") + " " + c["slug"].replace("-", " ")
        eans = set()
        cands = idx.get(oe, [])
        hits, revs = [], []
        seen = set()
        for p in cands:
            if p["id"] in seen:
                continue
            seen.add(p["id"])
            rs = compare(oe, brand, name, eans, p)
            row = {"site_id": c["id"], "cat_url": rec.get("url") or c["url"], "cat_oe": oe, "cat_brand": brand,
                   "cat_name": rec.get("name") or c["slug"], "pid": p["id"], "sku": p["sku"], "supplier": p["supplier"],
                   "brand": p["brand"], "name": p["name"], "status": p["status"], "stock_status": p["stock_status"],
                   "reasons": rs, "cached": bool(rec.get("fetched_at"))}
            (revs if rs else hits).append(row)
        if hits:
            perfect.extend(hits)
        if revs:
            review.extend(revs)
        if not hits:
            new.append({**c, "oe_n": oe, "brand_n": brand, "review_pids": [r["pid"] for r in revs]})
    return perfect, review, new


def cmd_match(a) -> int:
    prods = load_products()
    perfect, review, new = match_catalog(prods, only_cached=not a.all_sitemap)
    out = {"perfect": perfect, "review": review, "new_count": len(new)}
    (STATE / "match.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    log("perfect", len(perfect), "products", len({r["pid"] for r in perfect}), "review", len(review), "new candidates", len(new))
    return 0


# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["crawl", "match", "import", "prices", "rollback"])
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--delay", type=float, default=2.0)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--all-sitemap", action="store_true")
    ap.add_argument("--backup", default="")
    ap.add_argument("--priority", action="store_true")
    ap.add_argument("--new-first", action="store_true")
    a = ap.parse_args()
    if a.cmd == "crawl":
        return cmd_crawl(a)
    if a.cmd == "match":
        return cmd_match(a)
    from import_skoda_diely_write import dispatch
    return dispatch(a)


if __name__ == "__main__":
    sys.exit(main() or 0)
