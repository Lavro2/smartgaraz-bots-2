#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Obnova cien a skladu Škoda-diely.sk + pravidlo najrýchlejšieho dodávateľa skladom.

- Prejde všetky zdroje Škoda-diely.sk v sg_supplier_sources (šetrne, predvolene 2 s medzi požiadavkami).
- Aktualizuje zdroj (NC, sklad, dodanie). Fotky zo Škoda-diely.sk sa NIKDY nenahrávajú.
- Produkty, ktorých vlastný dodávateľ je Škoda-diely.sk: NC (_cost_price) a PC podľa rovnakých cenových pravidiel.
- Existujúce produkty iných dodávateľov: mení sa len sklad/dodanie podľa najrýchlejšieho dodávateľa; stav publikovania nikdy.
- Pred zápisom záloha do /workspace/backups/hk103-skoda/.
"""
from __future__ import annotations

import json
import time
from datetime import datetime

import import_skoda_diely_write as W
from import_skoda_diely import BACKUP, SUPPLIER, WC, db, load_products


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def cmd_prices(a) -> int:
    from suppliers.skoda_diely import SkodaDielySupplier, parse_product_html
    from pricing import calculate_retail
    W.ensure_tables()
    wc = WC()
    sup = SkodaDielySupplier()
    c = db()
    cur = c.cursor()
    cur.execute("SELECT * FROM sg_supplier_sources WHERE supplier=%s ORDER BY checked_at ASC", (SUPPLIER,))
    rows = cur.fetchall()
    if a.limit:
        rows = rows[:a.limit]
    log(f"zdrojov Škoda-diely.sk na obnovu: {len(rows)}")
    prods = {p["id"]: p for p in load_products()}
    refreshed, gone, failed = [], [], []
    own_changes = []
    for s in rows:
        url = s.get("url")
        if not url:
            continue
        t = time.time()
        try:
            r = sup.http.session.get(url, timeout=60, headers={"User-Agent": "Mozilla/5.0 (compatible; SmartGarazBot/1.0)"})
            code = r.status_code
            d = parse_product_html(r.text, r.url) if code == 200 else None
        except Exception as e:
            code, d = type(e).__name__, None
        if code in (404, 410):
            gone.append(s)
        elif not d:
            failed.append((s["product_id"], code))
            time.sleep(max(a.delay, 10))
            continue
        else:
            rec = dict(d)
            rec.setdefault("url", url)
            refreshed.append((s, rec))
        time.sleep(max(0.0, a.delay - (time.time() - t)))
    log(f"obnovené {len(refreshed)}, vyradené {len(gone)}, chyby {len(failed)}")
    if not a.apply:
        print(json.dumps({"sources": len(rows), "refreshed": len(refreshed), "gone": len(gone), "failed": len(failed),
                          "apply": False}, ensure_ascii=False))
        return 0
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    (BACKUP / f"sources-before-prices-{stamp}.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    pids = set()
    for s, rec in refreshed:
        ns = W.skoda_source(s["product_id"], rec, s.get("match_type") or "perfect")
        ns["supplier_code"] = s["supplier_code"]
        W.upsert_source(cur, ns)
        pids.add(s["product_id"])
        p = prods.get(s["product_id"])
        if p and p.get("supplier") == SUPPLIER and s.get("match_type") == "primary" and rec.get("price_vat"):
            nc = float(rec["price_vat"])
            pc = calculate_retail(nc, supplier=SUPPLIER, name=p.get("name") or "").retail_price
            own_changes.append((p, nc, pc, bool(rec.get("in_stock"))))
    for s in gone:
        cur.execute("UPDATE sg_supplier_sources SET in_stock=0, avail='na', delivery_days=NULL, checked_at=NOW() "
                    "WHERE product_id=%s AND supplier=%s AND supplier_code=%s", (s["product_id"], SUPPLIER, s["supplier_code"]))
        pids.add(s["product_id"])
    c.commit()
    own_done = 0
    if own_changes:
        W.backup_products(wc, [p["id"] for p, *_ in own_changes], "prices-own")
        for p, nc, pc, in_stock in own_changes:
            payload = {"regular_price": f"{pc:.2f}", "stock_status": "instock" if in_stock else "outofstock",
                       "meta_data": [{"key": "_cost_price", "value": f"{nc:.2f}"}]}
            r = wc.req("PUT", f"/products/{p['id']}", json=payload)
            own_done += r.status_code == 200
            time.sleep(0.5)
    prods2 = {p["id"]: p for p in load_products()}
    multi = []
    for pid in sorted(pids):
        cur.execute("SELECT COUNT(DISTINCT supplier) n FROM sg_supplier_sources WHERE product_id=%s", (pid,))
        if cur.fetchone()["n"] >= 2:
            multi.append(pid)
    fr = W.apply_fastest(wc, multi, prods2, True, tag="fastest-prices")
    out = {"sources": len(rows), "refreshed": len(refreshed), "gone": len(gone), "failed": len(failed),
           "own_price_updates": own_done, "fastest": {k: v for k, v in fr.items() if k != "examples"}}
    print(json.dumps(out, ensure_ascii=False, default=str))
    c.close()
    return 0
