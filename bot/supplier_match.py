#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Párovanie dodávateľov naprieč všetkými dodávateľmi + obnova cien/skladu Škoda-diely.sk.

  python bot/supplier_match.py cross [--apply]      # párovanie existujúcich produktov medzi dodávateľmi
  python bot/supplier_match.py skoda [--apply]      # Škoda-diely.sk (stiahnuté stránky) vs. existujúce produkty
  python bot/supplier_match.py fastest [--apply]    # sklad/dodanie podľa najrýchlejšieho dodávateľa skladom
  python bot/supplier_match.py report               # počty

Dokonalá zhoda = rovnaké normalizované číslo dielu (hlavný kód/SKU/MPN, nie len OE krížový odkaz)
A rovnaká značka/výrobca, bez konfliktu strany L/P, balenia; ak je EAN na oboch stranách, musí byť zhodný.
Slabšie zhody → sg_supplier_match_review. Párovanie iba pridáva zdroje (sg_supplier_sources), nemení produkt.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime

import import_skoda_diely as M
from import_skoda_diely import BACKUP, SUPPLIER, WC, db, load_cached, load_catalog, load_products, log, match_catalog
from import_skoda_diely_write import apply_fastest, ensure_tables, own_source, skoda_source, upsert_source


def cross(apply: bool) -> dict:
    ensure_tables()
    prods = load_products()
    bycode = defaultdict(list)
    for p in prods:
        for c in p["codes"]:
            bycode[c].append(p)
    perfect, review, seen = [], [], set()
    for c, lst in bycode.items():
        if len(lst) < 2:
            continue
        for i in range(len(lst)):
            for j in range(i + 1, len(lst)):
                a, b = lst[i], lst[j]
                if a["id"] == b["id"]:
                    continue
                key = tuple(sorted((a["id"], b["id"])))
                if key in seen:
                    continue
                seen.add(key)
                reasons = []
                if a["supplier"] == b["supplier"]:
                    reasons.append("rovnaký dodávateľ")
                if not a["bkey"] or not b["bkey"] or a["bkey"] != b["bkey"]:
                    reasons.append("iná alebo neznáma značka")
                if a["eans"] and b["eans"] and not (a["eans"] & b["eans"]):
                    reasons.append("iný EAN")
                if a["side"] and b["side"] and a["side"] != b["side"] and "LP" not in (a["side"], b["side"]):
                    reasons.append("iná strana L/P")
                if a["pack"] and b["pack"] and a["pack"] != b["pack"]:
                    reasons.append("iné balenie")
                (review if reasons else perfect).append((c, a, b, reasons))
    if apply:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        c = db()
        cur = c.cursor()
        cur.execute("SELECT COUNT(*) n FROM sg_supplier_sources")
        before = cur.fetchone()["n"]
        (BACKUP / f"sources-before-cross-{stamp}.json").write_text(json.dumps({"rows_before": before}), encoding="utf-8")
        for code, a, b, _ in perfect:
            for x, y in ((a, b), (b, a)):
                upsert_source(cur, own_source(x))
                s = own_source(y)
                s["product_id"] = x["id"]
                s["match_type"] = "perfect"
                s["matched_product_id"] = y["id"]
                upsert_source(cur, s)
        for code, a, b, reasons in review:
            if "rovnaký dodávateľ" in reasons:
                continue
            cur.execute("""INSERT IGNORE INTO sg_supplier_match_review (product_id, supplier, supplier_code, brand, url,
                           candidate_product_id, reasons) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                        (a["id"], b["supplier"] or "", b.get("supplier_sku") or b.get("sku") or "", b.get("brand") or "",
                         b.get("supplier_url") or "", b["id"], "; ".join(reasons)))
        c.commit()
        c.close()
    involved = {p["id"] for _, a, b, _ in perfect for p in (a, b)}
    res = {"perfect_pairs": len(perfect), "products_with_2plus_suppliers_cross": len(involved),
           "pair_suppliers": Counter(" + ".join(sorted((a["supplier"], b["supplier"]))) for _, a, b, _ in perfect).most_common(),
           "review_pairs": len(review),
           "review_reasons": Counter("; ".join(r) for *_, r in review).most_common(8)}
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return res


def skoda(apply: bool) -> dict:
    ensure_tables()
    prods = load_products()
    by_id = {p["id"]: p for p in prods}
    perfect, review, new = match_catalog(prods, only_cached=True)
    if apply:
        c = db()
        cur = c.cursor()
        for r in perfect:
            rec = load_cached(r["site_id"])
            p = by_id.get(r["pid"])
            if not rec or not p or rec.get("price_vat") is None:
                continue
            upsert_source(cur, own_source(p))
            upsert_source(cur, skoda_source(p["id"], rec, "perfect"))
        for r in review:
            if "zhoda len cez OE krížový odkaz" in r["reasons"]:
                continue
            cur.execute("""INSERT IGNORE INTO sg_supplier_match_review (product_id, supplier, supplier_code, brand, url, reasons)
                           VALUES (%s,%s,%s,%s,%s,%s)""",
                        (r["pid"], SUPPLIER, r["cat_oe"], r["cat_brand"], r["cat_url"], "; ".join(r["reasons"])))
        c.commit()
        c.close()
    res = {"perfect": len(perfect), "perfect_products": len({r["pid"] for r in perfect}), "review": len(review),
           "by_supplier": Counter(r["supplier"] for r in perfect).most_common()}
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return res


def fastest(apply: bool) -> dict:
    ensure_tables()
    c = db()
    cur = c.cursor()
    cur.execute("SELECT product_id FROM sg_supplier_sources GROUP BY product_id HAVING COUNT(DISTINCT supplier) >= 2")
    pids = [r["product_id"] for r in cur.fetchall()]
    c.close()
    prods = {p["id"]: p for p in load_products()}
    res = apply_fastest(WC(), pids, prods, apply, tag="fastest")
    print(json.dumps(res, ensure_ascii=False, indent=1, default=str))
    return res


def report() -> dict:
    c = db()
    cur = c.cursor()
    out = {}
    cur.execute("SELECT COUNT(*) n FROM sg_supplier_sources")
    out["source_rows"] = cur.fetchone()["n"]
    cur.execute("""SELECT COUNT(*) n FROM (SELECT product_id FROM sg_supplier_sources GROUP BY product_id
                   HAVING COUNT(DISTINCT supplier) >= 2) t""")
    out["products_2plus_suppliers"] = cur.fetchone()["n"]
    cur.execute("""SELECT supplier, match_type, COUNT(*) n FROM sg_supplier_sources GROUP BY supplier, match_type ORDER BY n DESC""")
    out["by_supplier"] = cur.fetchall()
    cur.execute("SELECT supplier, COUNT(*) n FROM sg_supplier_match_review GROUP BY supplier")
    out["review"] = cur.fetchall()
    cur.execute("SELECT COUNT(*) n, SUM(is_buy_source) b FROM sg_supplier_sources WHERE supplier=%s", (SUPPLIER,))
    out["skoda_rows"] = cur.fetchone()
    c.close()
    print(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["cross", "skoda", "fastest", "report"])
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    return {"cross": lambda: cross(a.apply), "skoda": lambda: skoda(a.apply), "fastest": lambda: fastest(a.apply),
            "report": report}[a.cmd]()


if __name__ == "__main__":
    sys.exit(main() or 0)
