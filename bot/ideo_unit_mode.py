#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ideo: predaj po metroch (1 ks = 1 bm / 1 m²) pre existujúce produkty + doplnenie overenej jednotky ceny.

Pre každý ideo produkt vo WooCommerce (SKU IDEO-…) načíta živú stránku rodiny na ideo.sk,
zistí jednotku ceny (bm / m / m² / ks / rol …) a:
  • bm/m/m² → názov „… šírka X – cena za 1 bm“, krátky popis (predaj po metroch, rezané na mieru),
    atribút „Jednotka ceny“, meta _sg_price_unit/_sg_unit_label/_sg_unit_verified/_sg_dimension;
  • ostatné jednotky → len meta _sg_price_unit (overená jednotka), nič iné.
Cena sa NEMENÍ (len sa porovná s pravidlom ideo: náklad s DPH × 1,30 nahor na ,90; nezhody do reportu).
--apply zapíše zmeny; pred zápisom uloží pôvodný stav každého produktu do --backup (JSON) a vyrobí rollback.
Env: WC_URL, WC_CONSUMER_KEY, WC_CONSUMER_SECRET, IDEO_USER, IDEO_PASSWORD.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from suppliers.ideo import IdeoSupplier, metre_label, metre_name, metre_note, split_dimension  # noqa: E402
from pricing import calculate_retail  # noqa: E402

MARK = "Predáva sa po metroch:"
NOTE_RE = re.compile(r"^\s*(?:<p[^>]*>)?\s*Predáva sa po metroch:.*?tovar sa reže na mieru z role\.(?: Šírka [^.]*?(?:, dĺžka role [^.]*?)?\.)?\s*(?:</p>)?\s*", re.S)
ATTR = "Jednotka ceny"


def wc_session():
    s = requests.Session()
    s.auth = (os.environ["WC_CONSUMER_KEY"], os.environ["WC_CONSUMER_SECRET"])
    return s, os.environ["WC_URL"].rstrip("/") + "/wp-json/wc/v3/"


def fetch_ideo_products(s, base):
    rows = {}
    for st in ("publish", "draft", "pending", "private"):
        pg = 1
        while True:
            r = s.get(base + "products", params=dict(per_page=100, page=pg, status=st, search="IDEO-"), timeout=180)
            if r.status_code != 200:
                print("ERR", st, pg, r.status_code)
                break
            j = r.json()
            for p in j:
                if str(p.get("sku", "")).upper().startswith("IDEO-"):
                    rows[p["id"]] = p
            if len(j) < 100:
                break
            pg += 1
    return list(rows.values())


def meta_of(p):
    return {m["key"]: m.get("value") for m in p.get("meta_data", []) if isinstance(m, dict)}


def build_update(p, v):
    """Payload pre WC (len zmeny) alebo None."""
    ex = v.raw_extra
    unit = ex.get("_sg_price_unit") or ""
    label = metre_label(unit)
    meta = meta_of(p)
    upd_meta = []

    def setm(k, val):
        if str(meta.get(k) or "") != str(val):
            upd_meta.append({"key": k, "value": str(val)})

    setm("_sg_price_unit", unit)
    if unit:
        setm("_sg_unit_verified", "1")
    payload = {}
    if label:
        dim = ex.get("_sg_dimension") or meta.get("_sg_dimension") or ""
        setm("_sg_dimension", dim)
        setm("_sg_unit_label", label)
        new_name = metre_name(p["name"], dim, label)
        if new_name != p["name"]:
            payload["name"] = new_name
        sd = NOTE_RE.sub("", p.get("short_description") or "", count=1)
        new_sd = "<p>" + metre_note(dim, label) + "</p>\n" + (sd if sd.strip() else "")
        if new_sd.strip() != (p.get("short_description") or "").strip():
            payload["short_description"] = new_sd
        attrs = [a for a in (p.get("attributes") or []) if a.get("name") != ATTR]
        want = f"1 {label} – predaj po metroch, rezané na mieru"
        attrs.append({"name": ATTR, "visible": True, "variation": False, "options": [want]})
        old = [a for a in (p.get("attributes") or []) if a.get("name") == ATTR]
        if not old or old[0].get("options") != [want]:
            payload["attributes"] = [
                {k: a[k] for k in ("id", "name", "position", "visible", "variation", "options") if k in a} for a in attrs
            ]
    if upd_meta:
        payload["meta_data"] = upd_meta
    return payload or None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--ids", default="")
    ap.add_argument("--backup", default="")
    ap.add_argument("--report", default="")
    ap.add_argument("--max-families", type=int, default=0)
    ap.add_argument("--max-errors", type=int, default=25)
    a = ap.parse_args()
    s, base = wc_session()
    prods = fetch_ideo_products(s, base)
    if a.ids:
        want = {int(x) for x in a.ids.split(",") if x.strip()}
        prods = [p for p in prods if p["id"] in want]
    fams = {}
    for p in prods:
        u = str(meta_of(p).get("supplier_url") or "").split("#", 1)[0]
        if u:
            fams.setdefault(u, []).append(p)
    sup = IdeoSupplier(credentials={"user": os.environ.get("IDEO_USER", ""), "password": os.environ.get("IDEO_PASSWORD", "")})
    sup.http.delay = max(sup.http.delay, 1.0)
    if not sup.ensure_login():
        print("::error::ideo login zlyhal")
        return 1
    rep = {"products": len(prods), "families": len(fams), "metre": [], "other_unit": 0, "no_family_match": [], "price_mismatch": [], "updated": 0, "errors": []}
    backup = []
    n = 0
    for url, plist in fams.items():
        n += 1
        if a.max_families and n > a.max_families:
            break
        vs = None
        last_err = None
        for attempt in range(2):
            try:
                vs = {v.sku: v for v in sup.parse_variants(url)}
                break
            except Exception as e:  # noqa: BLE001
                last_err = e
                if attempt == 0 and "404" not in str(e):
                    time.sleep(2.0)
                    continue
                break
        if vs is None:
            rep["errors"].append(f"{url}: {last_err}")
            continue
        for p in plist:
            v = vs.get(str(p.get("sku", "")).upper())
            if not v:
                rep["no_family_match"].append([p["id"], p["sku"], url])
                continue
            unit = v.raw_extra.get("_sg_price_unit") or ""
            label = metre_label(unit)
            gross = float(v.cost_price)
            exp = calculate_retail(gross, supplier="ideo").retail_price
            try:
                cur = float(p.get("regular_price") or 0)
            except ValueError:
                cur = 0.0
            if label:
                rep["metre"].append({"id": p["id"], "sku": p["sku"], "status": p["status"], "unit": unit, "ideo_gross": gross,
                                     "expected": exp, "wc_price": cur, "name": p["name"]})
            else:
                rep["other_unit"] += 1
            if abs(cur - exp) > 0.011:
                rep["price_mismatch"].append([p["id"], p["sku"], p["status"], unit, gross, exp, cur])
            upd = build_update(p, v)
            if not upd:
                continue
            if a.apply:
                backup.append({k: p.get(k) for k in ("id", "sku", "status", "name", "short_description", "attributes", "meta_data", "regular_price")})
                if a.backup:
                    Path(a.backup).write_text(json.dumps(backup, ensure_ascii=False), "utf-8")
                r = s.put(base + f"products/{p['id']}", json=upd, timeout=120)
                if r.status_code == 200:
                    rep["updated"] += 1
                else:
                    rep["errors"].append(f"PUT {p['id']}: {r.status_code} {r.text[:120]}")
                time.sleep(0.15)
    print(json.dumps({k: (v if not isinstance(v, list) else len(v)) for k, v in rep.items()}, ensure_ascii=False))
    if rep["errors"]:
        for err in rep["errors"][:25]:
            print(f"::warning::ideo_unit_mode error: {err}")
        if len(rep["errors"]) > 25:
            print(f"::warning::ideo_unit_mode: ... a ďalších {len(rep['errors']) - 25} chýb")
    if a.report:
        Path(a.report).write_text(json.dumps(rep, ensure_ascii=False, indent=1), "utf-8")
    if rep["errors"] and len(rep["errors"]) <= a.max_errors:
        print(f"::warning::ideo_unit_mode: {len(rep['errors'])} chýb (<= limit {a.max_errors}), pokračujem na publish/SEO")
        return 0
    return 0 if not rep["errors"] else 3


if __name__ == "__main__":
    sys.exit(main())
