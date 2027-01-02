#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zápisová časť importu Škoda-diely.sk (volá ju import_skoda_diely.py)."""
from __future__ import annotations

import html as _html
import json
import re
import time
from collections import Counter, defaultdict
from datetime import datetime
from typing import Dict, List, Optional

import import_skoda_diely as M
from import_skoda_diely import (BACKUP, STATE, SUPPLIER, SUPPLIER_NAME, WC, brand_key, db, load_cached, load_catalog,
                                load_products, log, match_catalog, pack_of, side_of)

DDL = [
    """CREATE TABLE IF NOT EXISTS sg_supplier_sources (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        product_id INT NOT NULL,
        supplier VARCHAR(40) NOT NULL,
        supplier_code VARCHAR(100) DEFAULT '',
        brand VARCHAR(120) DEFAULT '',
        url VARCHAR(1000) DEFAULT '',
        nc DECIMAL(12,2) NULL,
        stock_qty INT NULL,
        in_stock TINYINT(1) NULL,
        delivery_days INT NULL,
        delivery_text VARCHAR(200) DEFAULT '',
        avail VARCHAR(10) DEFAULT '',
        match_type VARCHAR(20) NOT NULL DEFAULT 'primary',
        matched_product_id INT NULL,
        is_buy_source TINYINT(1) NOT NULL DEFAULT 0,
        checked_at DATETIME NULL,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        UNIQUE KEY uq_prod_sup_code (product_id, supplier, supplier_code),
        KEY k_prod (product_id), KEY k_sup (supplier)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS sg_supplier_match_review (
        id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        product_id INT NOT NULL,
        supplier VARCHAR(40) NOT NULL,
        supplier_code VARCHAR(100) DEFAULT '',
        brand VARCHAR(120) DEFAULT '',
        url VARCHAR(1000) DEFAULT '',
        candidate_product_id INT NULL,
        reasons VARCHAR(300) DEFAULT '',
        status VARCHAR(20) NOT NULL DEFAULT 'review',
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE KEY uq_rev (product_id, supplier, supplier_code, candidate_product_id),
        KEY k_prod (product_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
]


def ensure_tables():
    c = db()
    cur = c.cursor()
    for s in DDL:
        cur.execute(s)
    c.commit()
    c.close()


def esc(s) -> str:
    return _html.escape(str(s or ""), quote=False)


def fmt_oe(oe: str) -> str:
    return oe


# ------------------------------------------------------------------ delivery model
def days_from_text(text: str, avail: str = "", stock_status: str = "") -> Optional[int]:
    t = M.fold(text)
    if avail == "na" or stock_status == "outofstock":
        return None
    m = re.search(r"(\d+)\s*(?:-\s*(\d+))?\s*h\b", t)
    if m:
        h = int(m.group(2) or m.group(1))
        return max(1, -(-h // 24))
    m = re.search(r"(\d+)\s*(?:-|–|az)?\s*(\d+)?\s*(?:pracovn\w*\s+)?(?:dni|dni|den)", t)
    if m:
        return int(m.group(2) or m.group(1))
    words = {"jedneho": 1, "dvoch": 2, "troch": 3, "styroch": 4, "piatich": 5}
    m = re.search(r"(jedneho|dvoch|troch|styroch|piatich)\s+(?:pracovn\w*\s+)?dn", t)
    if m:
        return words[m.group(1)]
    if avail == "sr":
        return 3
    if avail == "eu":
        return 10
    if stock_status == "onbackorder":
        return 10
    if stock_status == "instock":
        return 7
    return None


def own_source(p: dict) -> dict:
    meta = p["meta"]
    avail = str(meta.get("_sg_avail") or "")
    gone = bool(str(meta.get("_sg_supplier_gone") or "").strip())
    in_stock = p["stock_status"] in ("instock", "onbackorder") and avail != "na" and not gone
    dd = days_from_text(str(meta.get("_delivery_text") or ""), avail, p["stock_status"]) if in_stock else None
    nc = meta.get("_cost_price")
    try:
        nc = float(nc) if nc not in (None, "") else None
    except Exception:
        nc = None
    qty = meta.get("_supplier_stock")
    try:
        qty = int(float(qty)) if qty not in (None, "") else None
    except Exception:
        qty = None
    return {"product_id": p["id"], "supplier": p["supplier"] or "", "supplier_code": p.get("supplier_sku") or p.get("sku") or "",
            "brand": p.get("brand") or "", "url": p.get("supplier_url") or meta.get("supplier_url") or "", "nc": nc,
            "stock_qty": qty, "in_stock": 1 if in_stock else 0, "delivery_days": dd,
            "delivery_text": str(meta.get("_delivery_text") or "")[:200], "avail": avail or ("na" if not in_stock else ""),
            "match_type": "primary", "matched_product_id": None}


def skoda_source(pid: int, rec: dict, match_type: str) -> dict:
    in_stock = bool(rec.get("in_stock"))
    dd = rec.get("delivery_days") or (3 if in_stock else None)
    avail = "na" if not in_stock else ("sr" if (dd or 3) <= 3 else "eu")
    return {"product_id": pid, "supplier": SUPPLIER, "supplier_code": rec.get("oe") or "", "brand": rec.get("brand") or "",
            "url": rec.get("url") or rec.get("sitemap_url") or "", "nc": rec.get("price_vat"),
            "stock_qty": rec.get("stock_qty"), "in_stock": 1 if in_stock else 0, "delivery_days": dd if in_stock else None,
            "delivery_text": (f"do {dd} pracovných dní" if dd else "") if in_stock else "nie je skladom",
            "avail": avail, "match_type": match_type, "matched_product_id": None}


def upsert_source(cur, s: dict):
    cur.execute(
        """INSERT INTO sg_supplier_sources (product_id, supplier, supplier_code, brand, url, nc, stock_qty, in_stock,
             delivery_days, delivery_text, avail, match_type, matched_product_id, checked_at)
           VALUES (%(product_id)s, %(supplier)s, %(supplier_code)s, %(brand)s, %(url)s, %(nc)s, %(stock_qty)s, %(in_stock)s,
             %(delivery_days)s, %(delivery_text)s, %(avail)s, %(match_type)s, %(matched_product_id)s, NOW())
           ON DUPLICATE KEY UPDATE brand=VALUES(brand), url=VALUES(url), nc=VALUES(nc), stock_qty=VALUES(stock_qty),
             in_stock=VALUES(in_stock), delivery_days=VALUES(delivery_days), delivery_text=VALUES(delivery_text),
             avail=VALUES(avail), match_type=IF(match_type='primary','primary',VALUES(match_type)),
             matched_product_id=VALUES(matched_product_id), checked_at=NOW()""", s)


# ------------------------------------------------------------------ fastest supplier
def choose_fastest(sources: List[dict], current_supplier: str) -> Optional[dict]:
    ok = [s for s in sources if s.get("in_stock") and s.get("delivery_days")]
    if not ok:
        return None
    ok.sort(key=lambda s: (int(s["delivery_days"]), 0 if s["supplier"] == current_supplier else 1,
                           float(s["nc"]) if s.get("nc") else 1e9))
    return ok[0]


def backup_products(wc: WC, ids: List[int], tag: str) -> str:
    data = {}
    for pid in ids:
        r = wc.get(f"/products/{pid}", context="edit")
        if r.status_code == 200:
            p = r.json()
            data[str(pid)] = {k: p.get(k) for k in ("id", "sku", "status", "stock_status", "manage_stock", "stock_quantity",
                                                     "regular_price", "catalog_visibility")}
            data[str(pid)]["meta_data"] = [m for m in p.get("meta_data", []) if m.get("key") in (
                "_supplier_source", "_sg_supplier", "_cost_price", "_delivery_days", "_delivery_text", "_sg_avail",
                "_sg_avail_src", "_sg_avail_oos", "_sg_supplier_gone", "_supplier_stock", "supplier_url", "_supplier_sku",
                "_sg_buy_supplier", "_sg_buy_supplier_nc", "_sg_buy_supplier_url", "_sg_supplier_sources")]
    path = BACKUP / f"{tag}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return str(path)


def apply_fastest(wc: WC, pids: List[int], products_by_id: Dict[int, dict], apply: bool, tag: str = "fastest") -> dict:
    """Pre produkty s viacerými zdrojmi: sklad + dodanie podľa najrýchlejšieho dodávateľa, ktorý má skladom.
    Mení len sklad/dostupnosť/dodanie a interné meta o dodávateľovi nákupu. Nikdy nemení stav publikovania ani cenu."""
    c = db()
    cur = c.cursor()
    changes = []
    for pid in pids:
        cur.execute("SELECT * FROM sg_supplier_sources WHERE product_id=%s", (pid,))
        srcs = cur.fetchall()
        if len(srcs) < 2:
            continue
        p = products_by_id.get(pid)
        if not p:
            continue
        best = choose_fastest(srcs, p["supplier"])
        meta = p["meta"]
        cur_av = str(meta.get("_sg_avail") or "")
        if best is None:
            target = {"stock_status": "outofstock", "avail": "na", "supplier": None}
        else:
            # Dostupnosť pre zákazníka = štítok najrýchlejšieho dodávateľa skladom; ak chýba/neznámy, odvodí sa z dní.
            bav = best["avail"] if best["avail"] in ("sr", "eu") else ("sr" if int(best["delivery_days"]) <= 3 else "eu")
            target = {"stock_status": "instock", "avail": bav, "supplier": best["supplier"],
                      "days": best["delivery_days"], "nc": best["nc"], "url": best["url"]}
        need = False
        if best is None and p["stock_status"] != "outofstock":
            need = True
        if best is not None and (p["stock_status"] == "outofstock" or cur_av != target["avail"]):
            need = True
        # Produkt bez jasného štítku dostupnosti, ktorého najrýchlejší je jeho vlastný dodávateľ → nemeníme.
        if best is not None and cur_av not in ("sr", "eu", "na") and best["supplier"] == p["supplier"] and p["stock_status"] != "outofstock":
            need = False
        elif best is not None and best["supplier"] != str(meta.get("_sg_buy_supplier") or p["supplier"]):
            need = True
        changes.append({"pid": pid, "sku": p["sku"], "current_supplier": p["supplier"], "stock_status": p["stock_status"],
                        "avail": cur_av, "best": best and {k: best[k] for k in ("supplier", "delivery_days", "nc", "stock_qty")},
                        "sources": [{k: s[k] for k in ("supplier", "in_stock", "delivery_days", "nc")} for s in srcs],
                        "need": need, "target": target})
    todo = [ch for ch in changes if ch["need"]]
    res = {"multi_source": len(changes), "to_change": len(todo), "changed": 0, "backup": None, "examples": todo[:5]}
    if apply and todo:
        res["backup"] = backup_products(wc, [ch["pid"] for ch in todo], tag)
        for ch in todo:
            pid = ch["pid"]
            t = ch["target"]
            payload = {"meta_data": []}
            if t["supplier"] is None:
                payload["stock_status"] = "outofstock"
                payload["meta_data"] += [{"key": "_sg_avail", "value": "na"}, {"key": "_sg_avail_oos", "value": "1"},
                                         {"key": "_sg_avail_src", "value": "Žiadny dodávateľ nemá skladom"}]
            else:
                payload["stock_status"] = "instock"
                payload["manage_stock"] = False
                dtxt = "2–3 pracovné dni" if t["avail"] == "sr" else "5–10 pracovných dní"
                payload["meta_data"] += [
                    {"key": "_sg_avail", "value": t["avail"]}, {"key": "_sg_avail_oos", "value": ""},
                    {"key": "_sg_avail_src", "value": f"Najrýchlejší skladom: {SUPPLIER_NAME if t['supplier']==SUPPLIER else t['supplier']} ({t['days']} dní)"},
                    {"key": "_delivery_days", "value": str(t["days"])},
                    {"key": "_sg_buy_supplier", "value": t["supplier"]},
                    {"key": "_sg_buy_supplier_nc", "value": "" if t["nc"] is None else f"{float(t['nc']):.2f}"},
                    {"key": "_sg_buy_supplier_url", "value": t["url"] or ""},
                ]
            r = wc.req("PUT", f"/products/{pid}", json=payload)
            if r.status_code == 200:
                res["changed"] += 1
                for _try in range(3):
                    try:
                        cur.execute("UPDATE sg_supplier_sources SET is_buy_source = (supplier=%s) WHERE product_id=%s",
                                    (t["supplier"] or "", pid))
                        c.commit()
                        break
                    except Exception as e:  # spojenie s DB môže vypadnúť – obnoviť a skúsiť znova
                        log("DB update zlyhalo", pid, type(e).__name__)
                        time.sleep(5)
                        try:
                            c = db()
                            cur = c.cursor()
                        except Exception:
                            pass
            else:
                log("PUT zlyhalo", pid, r.status_code, r.text[:200])
            time.sleep(0.5)
        c.commit()
    c.close()
    return res


# ------------------------------------------------------------------ product building

CAT_RULES = [
    (r"spreje|opravne tuzky|lakov", ["Dielenská chémia & Údržba", "Aerosóly & Spreje"]),
    (r"autokozmetik|cistice|sampon|starostlivost o interier", ["Autokozmetika & Detail"]),
    (r"chladiac|nemrznuc", ["Motorové oleje & Kvapaliny", "Chladiace kvapaliny"]),
    (r"brzdov\w* kvapalin", ["Motorové oleje & Kvapaliny", "Brzdové kvapaliny"]),
    (r"motorov\w* olej", ["Motorové oleje & Kvapaliny", "Motorové oleje"]),
    (r"adblue|ad-blue|ad blue", ["Autochémia & Aditíva", "AdBlue & SCR"]),
    (r"multimedi|telefon|usb|navigac", ["Autoelektronika & príslušenstvo", "Audio & multimédiá"]),
    (r"nosic|nosice|boxy|bicykl", ["Autoelektronika & príslušenstvo", "Komfort & doplnky"]),
    (r"povinna vybava|vesta|lekarn", ["Autoelektronika & príslušenstvo", "Komfort & doplnky"]),
    (r"autobater", ["Náhradné diely", "Elektro & senzory"]),
    (r"skrutky kol|krytky|koles", ["Náhradné diely", "Náprava & podvozok"]),
    (r"svetlomet|svetlo|hmlov|ziarovk|osvetlenie", ["Náhradné diely", "Karoséria & svetlá"]),
    (r"elektrick|snimac|spinac|rele|poistk|kabl|svorkovnic|pin", ["Náhradné diely", "Elektro & senzory"]),
    (r"prevodovk|diferencial|spojk", ["Náhradné diely", "Spojka & prevodovka"]),
    (r"brzd", ["Náhradné diely", "Brzdy"]),
    (r"chladenie|kurenie|chladic", ["Náhradné diely", "Chladenie & kúrenie"]),
    (r"filtr", ["Náhradné diely", "Filtre"]),
    (r"vyfuk|katalyzator|lambda", ["Náhradné diely", "Výfuk & DPF diely"]),
    (r"podvozok|naprav|tlmic|pruzin|poloos", ["Náhradné diely", "Náprava & podvozok"]),
    (r"riadenie|radenie|pedal", ["Náhradné diely", "Riadenie"]),
    (r"motor|remen|kladk|vstrekov|mazanie|zotrvacnik|vackov", ["Náhradné diely", "Motor & sanie"]),
    (r"karoseri|dvere|naraznik|zrkadl|kapot| blatnik|interier|airbag|pas", ["Náhradné diely", "Karoséria & svetlá"]),
    (r"prislusenstvo|interier|kober", ["Autoelektronika & príslušenstvo", "Komfort & doplnky"]),
]


def category_for(rec: dict) -> List[str]:
    import taxonomy
    name = rec.get("name") or ""
    cats = M.fold(" ".join(rec.get("categories") or [])) + " " + M.fold(name)
    for rx, path in CAT_RULES:
        if re.search(rx, cats):
            s = taxonomy.sanitize_category_path(list(path))
            if s:
                return s
    path = taxonomy.match_keyword_category({"name": name, "sku": rec.get("oe") or "", "brand": ""})
    return path or ["Náhradné diely"]


def clean_base_name(rec: dict) -> str:
    n = re.sub(r"\s+", " ", rec.get("name") or "").strip()
    b = (rec.get("brand") or "").strip()
    if b:
        n = re.sub(r"\s+" + re.escape(b) + r"$", "", n).strip()
    n = re.sub(r"\s+(Škoda|Skoda)$", "", n).strip()
    return n


def _old_category_for(rec: dict) -> List[str]:
    import taxonomy
    name = rec.get("name") or ""
    path = taxonomy.match_keyword_category({"name": name, "sku": rec.get("oe") or "", "brand": rec.get("brand") or ""})
    if path:
        return path
    cats = " ".join(rec.get("categories") or [])
    path = taxonomy.match_keyword_category({"name": f"{name} {cats}"})
    return path or []


_cat_cache: Dict = {}


def cat_ids(wc: WC, path: List[str]) -> List[dict]:
    if not path:
        return []
    if not _cat_cache:
        page = 1
        while True:
            r = wc.get("/products/categories", per_page=100, page=page)
            items = r.json() if r.status_code == 200 else []
            for c in items:
                _cat_cache[(M.fold(_html.unescape(c["name"])), int(c.get("parent") or 0))] = int(c["id"])
            if len(items) < 100:
                break
            page += 1
    parent = 0
    out = []
    for seg in path[:3]:
        cid = _cat_cache.get((M.fold(seg), parent))
        if cid is None:
            return out
        out.append({"id": cid})
        parent = cid
    return out[-1:] if out else []


def build_payload(wc: WC, rec: dict) -> dict:
    import pricing
    oe = rec["oe"]
    orig = bool(rec.get("original"))
    brand = "Originálny diel Škoda" if orig else (rec.get("brand") or "")
    base_name = clean_base_name(rec)
    models = rec.get("models") or []
    model_txt = ""
    if models:
        model_txt = ", ".join(m.replace("Škoda ", "") for m in models[:2])
        if len(models) > 3:
            model_txt += " a ďalšie"
    name = base_name
    if oe and oe.lower() not in name.lower():
        name += f" {oe}"
    if orig and "origin" not in M.fold(name):
        name = f"{name} – originál Škoda"
    if model_txt and M.fold(model_txt.split(",")[0]) not in M.fold(name):
        name += f" ({model_txt})"
    nc = float(rec["price_vat"])
    pr = pricing.calculate_retail(nc, supplier="skoda-diely", name=name, brand=brand)
    in_stock = bool(rec.get("in_stock"))
    dd = rec.get("delivery_days") or 3
    avail = "na" if not in_stock else ("sr" if dd <= 3 else "eu")
    desc_src = rec.get("description") or ""
    rows = [("Výrobca", brand), ("Originálne číslo dielu (OE)", oe)]
    others = [o for o in rec.get("oe_numbers") or [] if o != oe]
    if others:
        rows.append(("Nahradené / alternatívne čísla", ", ".join(others)))
    if rec.get("variant"):
        rows.append(("Variant", rec["variant"]))
    fit_rows = ""
    if models:
        fit_rows = "<h3>Vhodné pre vozidlá</h3><ul>" + "".join(f"<li>{esc(m)}</li>" for m in models[:30]) + "</ul>"
    description = (f"<h2>{esc(name)}</h2>" + (f"<p>{esc(desc_src)}</p>" if desc_src else "") +
                   "<h3>Identifikačné údaje</h3><ul>" + "".join(f"<li><strong>{esc(k)}:</strong> {esc(v)}</li>" for k, v in rows) +
                   "</ul>" + fit_rows)
    short = f"<p>{esc(desc_src or base_name)}. {'Originálny diel Škoda.' if orig else ''}</p>"
    path = category_for(rec)
    cats = cat_ids(wc, path)
    leaf = _html.unescape(path[-1]) if path else "náhradný diel"
    title = f"{base_name} {oe} | SMARTgaráž"
    if len(title) > 60:
        title = f"{base_name[:60 - len(oe) - 15].strip()} {oe} | SMARTgaráž"
    md = (f"{base_name} {oe}" + (f" pre Škoda {model_txt}" if model_txt else "") + ". " +
          ("Skladom, expedícia do 2–3 dní. " if in_stock else "") + "Doprava Packeta po celom Slovensku. SMARTgaráž")[:155]
    meta = [
        {"key": "_supplier_source", "value": SUPPLIER},
        {"key": "_sg_supplier", "value": SUPPLIER},
        {"key": "_supplier_sku", "value": oe},
        {"key": "_mpn", "value": oe},
        {"key": "_sg_oe_numbers", "value": "|".join(rec.get("oe_numbers") or [oe])},
        {"key": "_cost_price", "value": f"{nc:.2f}"},
        {"key": "_sg_cost_net", "value": "" if rec.get("price_net") is None else f"{float(rec['price_net']):.2f}"},
        {"key": "supplier_url", "value": rec.get("url") or ""},
        {"key": "_supplier_stock", "value": str(rec.get("stock_qty") or 0)},
        {"key": "_delivery_days", "value": str(dd) if in_stock else ""},
        {"key": "_delivery_text", "value": (f"do {dd} pracovných dní" if in_stock else "nie je skladom")},
        {"key": "_sg_avail", "value": avail},
        {"key": "_sg_avail_src", "value": f"Škoda-diely.sk: {rec.get('availability_text','')[:120]}"},
        {"key": "_sg_avail_checked", "value": time.strftime("%Y-%m-%d %H:%M")},
        {"key": "_sg_avail_oos", "value": "" if in_stock else "1"},
        {"key": "_sg_quality_tier", "value": "oem" if orig else "aftermarket"},
        {"key": "_sg_skoda_diely_id", "value": str(rec.get("site_id") or "")},
        {"key": "rank_math_title", "value": title},
        {"key": "rank_math_description", "value": md},
        {"key": "rank_math_focus_keyword", "value": f"{base_name} {oe}"},
    ]
    if models:
        meta.append({"key": "_sg_fit_make", "value": "Škoda"})
        meta.append({"key": "_sg_fit_model", "value": ", ".join(m.replace("Škoda ", "") for m in models[:10])})
        veh = [{"make": "Škoda", "model": mm.replace("Škoda ", ""), "engine": f["engine"], "code": f["code"], "years": f["years"]}
               for mm in models for f in (rec.get("fitment") or []) if f.get("model") == mm and f.get("engine") != "Objem"][:200]
        meta.append({"key": "_sg_fit_vehicles", "value": json.dumps(veh, ensure_ascii=False)})
    payload = {
        "name": name, "type": "simple", "status": "publish", "sku": oe if orig else f"{oe}-{M.fold(brand).replace(' ', '')}",
        "regular_price": f"{pr.retail_price:.2f}", "short_description": short, "description": description,
        "manage_stock": False, "stock_status": "instock" if in_stock else "outofstock",
        "catalog_visibility": "visible",
        # Fotky zo skoda-diely.sk nesú ich logo/vodoznak → nikdy ich nepoužívame (Samuel 2.1.2027).
        # Fotka sa doplní len z iného nášho dodávateľa s rovnakým číslom dielu (pozri attach_other_supplier_photo).
        "images": [],
        "meta_data": meta,
    }
    if cats:
        payload["categories"] = cats
    return {"payload": payload, "category_path": path, "retail": pr.retail_price, "nc": nc}


# ------------------------------------------------------------------ import
def cmd_import(a) -> int:
    ensure_tables()
    wc = WC()
    prods = load_products()
    by_id = {p["id"]: p for p in prods}
    perfect, review, new = match_catalog(prods, only_cached=True)
    perf_by_site = defaultdict(list)
    for r in perfect:
        perf_by_site[r["site_id"]].append(r)
    rev_by_site = defaultdict(list)
    for r in review:
        rev_by_site[r["site_id"]].append(r)
    cat = load_catalog()
    cached = [c for c in cat if load_cached(c["id"]) and not load_cached(c["id"]).get("gone")]
    log(f"v cache {len(cached)} stránok; dokonalé zhody {len(perfect)}; na kontrolu {len(review)}")

    # 1) zdroje pre dokonalé zhody (iba pridanie zdroja)
    linked = []
    c = db()
    cur = c.cursor()
    for sid, rows in perf_by_site.items():
        rec = load_cached(sid)
        if not rec or rec.get("price_vat") is None:
            continue
        for r in rows:
            p = by_id.get(r["pid"])
            if not p:
                continue
            linked.append((p, rec))
    if a.apply:
        for p, rec in linked:
            # Dostupnosť produktu po aplikovaní pravidla je spoločná → neprepisujeme ňou pôvodného dodávateľa.
            src_text = str(p["meta"].get("_sg_avail_src") or "")
            derived = src_text.startswith("Najrýchlejší skladom:") or src_text == "Žiadny dodávateľ nemá skladom"
            own = own_source(p)
            cur.execute("SELECT id FROM sg_supplier_sources WHERE product_id=%s AND supplier=%s AND supplier_code=%s",
                        (p["id"], own["supplier"], own["supplier_code"]))
            exists = cur.fetchone()
            if not exists:
                upsert_source(cur, own)
# The crawl cache is older than the scheduled refresh; never overwrite an existing source with it.
            sk = skoda_source(p["id"], rec, "perfect")
            cur.execute("SELECT id FROM sg_supplier_sources WHERE product_id=%s AND supplier=%s AND supplier_code=%s",
                        (p["id"], sk["supplier"], sk["supplier_code"]))
            if not cur.fetchone():
                upsert_source(cur, sk)
        for sid, rows in rev_by_site.items():
            for r in rows:
                # do kontroly len zmysluplné prípady: rovnaké číslo ako hlavný kód, ale iná značka / konflikt atribútov
                if r["reasons"] == ["zhoda len cez OE krížový odkaz"] or "zhoda len cez OE krížový odkaz" in r["reasons"]:
                    continue
                cur.execute("""INSERT IGNORE INTO sg_supplier_match_review (product_id, supplier, supplier_code, brand, url, reasons)
                               VALUES (%s,%s,%s,%s,%s,%s)""",
                            (r["pid"], SUPPLIER, r["cat_oe"], r["cat_brand"], r["cat_url"], "; ".join(r["reasons"])))
        c.commit()
    log(f"zdroje Škoda-diely.sk pridané k existujúcim produktom: {len(linked)} (apply={a.apply})")

    # 2) nové produkty – jedno OE + značka = jeden produkt; originálne Škoda prednostne
    existing_skus = {M.norm_code_sku(p.get("sku")) for p in prods}
    done_file = STATE / "imported.json"
    imported = json.loads(done_file.read_text()) if done_file.exists() else {}
    groups = defaultdict(list)
    new_sites = {n["id"] for n in new}
    for cc in cached:
        if cc["id"] not in new_sites or cc["id"] in imported:
            continue
        rec = load_cached(cc["id"])
        if not rec or not rec.get("oe") or rec.get("price_vat") in (None, 0):
            continue
        groups[(rec["oe"], catalog_brand_of(rec))].append(rec)
    plan = []
    for key, recs in groups.items():
        recs.sort(key=lambda r: (not r.get("in_stock"), float(r["price_vat"])))
        rec = recs[0]
        sku = rec["oe"] if rec.get("original") else f"{rec['oe']}-{M.fold(rec.get('brand')).replace(' ', '')}"
        if M.norm_code_sku(sku) in existing_skus:
            continue
        plan.append(rec)
    # testovacia dávka: najprv skladom a s fotkou
    plan.sort(key=lambda r: (not r.get("in_stock"), not r.get("images")))
    if a.limit:
        plan = plan[:a.limit]
    log(f"nových produktov na vytvorenie v tejto dávke: {len(plan)} (skupín celkom {len(groups)})")
    created = []
    preview = []
    for rec in plan:
        b = build_payload(wc, rec)
        preview.append({"site_id": rec["site_id"], "sku": b["payload"]["sku"], "name": b["payload"]["name"], "nc": b["nc"],
                        "pc": b["retail"], "cat": b["category_path"], "stock": b["payload"]["stock_status"],
                        "images": len(b["payload"]["images"]), "url": rec.get("url")})
    (STATE / "import_preview.json").write_text(json.dumps(preview, ensure_ascii=False, indent=1), encoding="utf-8")
    if a.apply and plan:
        bpath = BACKUP / f"import-created-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
        for rec, pv in zip(plan, preview):
            b = build_payload(wc, rec)
            r = wc.req("POST", "/products", json=b["payload"])
            if r.status_code in (200, 201):
                p = r.json()
                created.append({"id": p["id"], "sku": p.get("sku"), "permalink": p.get("permalink"), "status": p.get("status"),
                                "stock_status": p.get("stock_status"), **{k: pv[k] for k in ("nc", "pc", "site_id")}})
                imported[rec["site_id"]] = p["id"]
                upsert_source(cur, skoda_source(p["id"], rec, "primary") | {"product_id": p["id"]})
                c.commit()
            else:
                log("POST zlyhalo", rec["site_id"], r.status_code, r.text[:300])
            tmp_done = done_file.with_suffix(".tmp")
            tmp_done.write_text(json.dumps(imported), encoding="utf-8")
            __import__("os").replace(tmp_done, done_file)
            bpath.write_text(json.dumps(created, ensure_ascii=False, indent=1), encoding="utf-8")
            time.sleep(1.0)
        log(f"vytvorených {len(created)}; zoznam {bpath}")
    c.close()

    # 3) najrýchlejší dodávateľ pre produkty s viacerými zdrojmi
    prods2 = load_products() if a.apply else prods
    by2 = {p["id"]: p for p in prods2}
    fr = apply_fastest(wc, sorted({p["id"] for p, _ in linked}), by2, a.apply, tag="fastest-linked")
    summary = {"linked": len(linked), "linked_products": len({p['id'] for p, _ in linked}), "planned_new": len(plan),
               "created": len(created), "created_list": created, "fastest": fr, "preview": preview[:60]}
    (STATE / f"import_summary_{'apply' if a.apply else 'dry'}.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k not in ("created_list", "preview")}, ensure_ascii=False, default=str, indent=1))
    return 0


def catalog_brand_of(rec):
    return M.catalog_brand(rec)


def cmd_rollback(a) -> int:
    data = json.loads(open(a.backup, encoding="utf-8").read())
    wc = WC()
    n = 0
    for pid, b in data.items():
        if "meta_data" not in b:
            continue
        payload = {"stock_status": b["stock_status"], "manage_stock": b["manage_stock"], "meta_data": b["meta_data"]}
        if b.get("stock_quantity") is not None:
            payload["stock_quantity"] = b["stock_quantity"]
        if a.apply:
            r = wc.req("PUT", f"/products/{pid}", json=payload)
            n += r.status_code == 200
    # vytvorené produkty: záloha je zoznam
    if isinstance(data, list):
        for row in data:
            if a.apply:
                r = wc.req("DELETE", f"/products/{row['id']}", params={"force": "true"})
                n += r.status_code == 200
    log(f"rollback {'vykonaný' if a.apply else 'nasucho'}: {n if a.apply else len(data)} produktov")
    return 0


def dispatch(a) -> int:
    M.norm_code_sku = lambda s: re.sub(r"[^A-Z0-9]", "", str(s or "").upper())
    if a.cmd == "import":
        return cmd_import(a)
    if a.cmd == "rollback":
        return cmd_rollback(a)
    if a.cmd == "prices":
        from import_skoda_diely_prices import cmd_prices
        return cmd_prices(a)
    return 1
