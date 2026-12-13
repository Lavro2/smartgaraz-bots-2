#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SEO pre ideo produkty (SKU IDEO-*): Rank Math title / description / focus keyword, vlastný krátky popis
(nie doslovná kópia ideo.sk, fakty z názvu/rozmerov/balenia zachované), alt obrázkov = názov, IndexNow.

Šablóny (0 € – žiadne AI volania). Spracuje produkty bez meta _sg_seo_v == VERSION (alebo --force).
--apply zapíše; --backup uloží pôvodné hodnoty (JSON) pred zápisom; --indexnow pošle URL zverejnených.
Env: WC_URL, WC_CONSUMER_KEY, WC_CONSUMER_SECRET; voliteľne WP_USER + WP_APP_PASSWORD (alt obrázkov cez wp/v2/media).
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import time
from pathlib import Path

import requests

VERSION = "1"
SITE = "SMARTgaráž"
INDEXNOW_KEY = "8f5418eb2dfb4bff8e89d155f1e143ec"  # verejný kľúč (Rank Math ho servíruje na webe)
HOST = "www.smartgaraz.sk"

KW = {  # kategória (posledná) → (kľúčové slovo, veta o type)
    "Wrap fólie": ("wrap fólia", "Wrap fólia na zmenu farby a celopolep auta"),
    "PPF fólie": ("PPF fólia", "PPF fólia na ochranu laku"),
    "Autofólie na okná": ("autofólia na okná", "Fólia na okná auta"),
    "Špeciality pre autofólie": ("autofólia", "Špeciálna autofólia"),
    "Detailingové náradie": ("náradie na fólie", "Náradie na aplikáciu fólií a detailing"),
    "Chémia pre fólie & PPF": ("chémia na fólie", "Chémia na prípravu a aplikáciu fólií"),
    "Pásky a lepidlá": ("páska", "Páska / lepiaci materiál"),
    "Mikrovlákno & utierky": ("utierka", "Utierka na čistenie"),
    "Exteriér & umývanie": ("autokozmetika", "Autokozmetika na exteriér"),
}
# Vlastné preformulovanie najčastejších skupinových viet z ideo.sk (fakty zachované).
PARA = {
    "Wrapové fólie s kanálikovým polohovateľným lepidlom": "Fólia na celopolep auta s polohovateľným lepidlom s kanálikmi na odvod vzduchu.",
    "Liata fólia pre celopolepy s kanálikovým lepidlom": "Liata fólia na celopolep vozidla, lepidlo s kanálikmi na vytlačenie vzduchu.",
    "Wrapové fólie s kanálikovým a repozičným lepidlom určené pre extrémne tvarovanie": "Fólia na celopolep aj pre veľmi náročné tvarovanie, lepidlo s kanálikmi a možnosťou repozície.",
    "Škrabky na čistenie – rôzne veľkosti a prevedenia": "Škrabka na čistenie povrchu pred aplikáciou fólie.",
    "Farebné PPF na zmenu farby a ochranu laku v jednom kroku s aplikáciou zasucha": "Farebná PPF fólia – naraz zmení farbu auta a chráni lak, aplikuje sa nasucho.",
    "Špeciálne stierky s rôznymi mechanickými a materiálovými vlastnosťami (magnetické, drevené, atď.)": "Špeciálna stierka na aplikáciu fólií.",
    "Vysokohodnotná fólia pre celopolepy vozidiel": "Prémiová fólia na celopolep vozidiel.",
    "Výber pomôcok, ktoré uľahčia aplikáciu (teplomery, brašne, magnety,…)": "Pomôcka, ktorá uľahčí aplikáciu fólií.",
    "Výber stierok vhodných pre aplikácie sklo-dekoratívnych, solárnych a bezpečnostných fólií": "Stierka na aplikáciu dekoratívnych, solárnych a bezpečnostných fólií na sklo.",
    "Náhradné filce na stierky v rôznych formátoch": "Náhradný filc na stierku.",
    "Výber rozprašovačov na vodu, aplikačné tekutiny a chemikálie": "Rozprašovač na vodu, aplikačné roztoky a chémiu.",
    "Výber stierok vhodných pre aplikácie solárnych autofólií": "Stierka na aplikáciu solárnych autofólií.",
    "Nástroje 3M a Igepa určené na aplikáciu fólií": "Nástroj na aplikáciu fólií.",
    "Čistiace doplnky bez ktorých sa pri aplikácii nezaobídete": "Čistiaci doplnok na prípravu povrchu pri aplikácii fólií.",
    "Systém stierok s vymeniteľnými stierkami v rôznych stupňoch tvrdosti.": "Stierka zo systému s vymeniteľnými stierkami rôznej tvrdosti.",
    "Pomôcky OLFA, ktoré oceníte pri práci s rezačmi": "Doplnok OLFA k práci s rezačmi.",
    "Unikátna nemetalická fólia na autosklá s doživotnou zárukou stálosti farby": "Fólia na autosklá bez kovovej vrstvy, s doživotnou zárukou stálosti farby.",
    "Režte precízne a efektívne – čistý rez cez fóliu bez rizika poškodenia povrchu": "Na presný a čistý rez fólie bez poškodenia povrchu pod ňou.",
    "Aplikačné rukavice z bavlny alebo nylonu": "Rukavice na aplikáciu fólií.",
    "Špeciálne rezače lineru a iné ergonomické rezače": "Ergonomický rezač na prácu s fóliami.",
    "Výber univerzálnych stierok pre každodenné": "Univerzálna stierka na každodennú prácu s fóliami.",
    "Inovatívna TPU fólia s farebnou vrstvou.": "TPU fólia s farebnou vrstvou.",
    "Wrapové chrómové fólie s kanálikovým a repozičným lepidlom": "Chrómová fólia na polep, lepidlo s kanálikmi a možnosťou repozície.",
    "Priméry pre dekoratívne fólie Cover Styl": "Primer pre dekoratívne fólie Cover Styl.",
    "Chémia a nástroje na odstraňovanie fólií": "Na odstraňovanie fólií.",
    "Špičková ochranná PU protikamienková fólia – matná": "Ochranná PU fólia proti kamienkom, matná.",
    "Špičková ochranná PU protikamienková fólia – lesklá": "Ochranná PU fólia proti kamienkom, lesklá.",
    "Nová ochranná PU protikamienková fólia – lesklá": "Ochranná PU fólia proti kamienkom, lesklá.",
    "Ultra silná bezpečnostná fólia 200 µm / 56 vrstiev": "Bezpečnostná fólia hrúbky 200 µm s 56 vrstvami.",
    "Štandardná bezpečnostná fólia 350 µm / 1 vrstva": "Bezpečnostná fólia hrúbky 350 µm, jedna vrstva.",
    "Samoregeneračná PU fólia s vrchnou vrstvou proti žltnutiu": "PU fólia so samoregeneráciou a vrchnou vrstvou proti žltnutiu.",
    "Nekovová spektrálne-selektívna okenná fólia": "Spektrálne selektívna okenná fólia bez kovu.",
}
NOTE_RE = re.compile(r"Predáva sa po metroch:.*?z role\.(?: Šírka [^.]*?(?:, dĺžka role [^.]*?)?\.)?", re.S)


def _txt(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def _meta(p):
    return {m["key"]: m.get("value") for m in p.get("meta_data", []) if isinstance(m, dict)}


def _cut(s, n):
    s = s.strip()
    if len(s) <= n:
        return s
    s = s[: n + 1].rsplit(" ", 1)[0].rstrip(",;:–- ")
    return s


def core_name(name):
    n = html.unescape(name)
    n = re.sub(r"\s*[–-]\s*cena za 1 (?:bm|m²)\s*$", "", n)
    n = re.sub(r",\s*šírka [\d,]+ (?:mm|cm|m)\s*$", "", n)
    return re.sub(r"\s+", " ", n).strip()


def width_of(name):
    m = re.search(r"šírka ([\d,]+ (?:mm|cm|m))", name)
    return m.group(1) if m else ""


BRANDS = ["Avery/Mactac", "3M", "Oracal", "Orafol", "Avery", "Mactac", "Metamark", "OLFA", "Olfa", "Yellotools", "YellowTools",
          "SOTT", "Siser", "TESA", "Tesa", "Oratape", "Nitto", "CYS", "RIWAX", "WD", "Hexis", "KPMF", "LLumar", "XPEL", "Igepa",
          "Johnsons", "Cover Styl", "Teckwrap", "Inozetek", "Arlon", "Stek", "SolProtect", "Super Polx", "Scotch-Brite", "Ritrama"]


def brand_of(p, core):
    low = " " + core.lower() + " "
    for b in BRANDS:
        if f" {b.lower()} " in low or low.startswith(f" {b.lower()}"):
            return "OLFA" if b.lower() == "olfa" else b
    return ""


def _dedup(words):
    out = []
    for w in words:
        if not out or out[-1].lower() != w.lower():
            out.append(w)
    return out


def title_core(core, brand, room):
    words = _dedup(core.split())
    full = " ".join(words)
    if len(full) <= room:
        return full
    idx = [i for i, w in enumerate(words) if re.search(r"\d", w) and re.search(r"[A-Za-z]", w) and not re.search(r"[=%;µ×]|\d\s*[×x]\d|^\d+(?:[.,]\d+)?(?:mm|cm|m|ml|l|g|kg|ks)$", w)]
    if idx:
        i = idx[-1]
        tail = words[i:]
        lead = brand if brand and brand.lower() not in " ".join(tail).lower() else ""
        cand = (lead + " " if lead else "")
        out = cand + tail[0]
        for w in tail[1:]:
            if len(out) + 1 + len(w) > room:
                break
            out += " " + w
        if len(out) <= room and len(out) >= 8:
            return out
    return _cut(full, room)


def build(p):
    m = _meta(p)
    cats = [html.unescape(c["name"]) for c in p.get("categories") or []]
    leaf = cats[0] if cats else ""
    kw, kwsent = KW.get(leaf, (leaf.lower() or "príslušenstvo", leaf or "Príslušenstvo"))
    name = html.unescape(p["name"])
    core = core_name(name)
    label = m.get("_sg_unit_label") or ""
    metre = label in ("bm", "m²")
    w = width_of(name)
    brand = brand_of(p, core)
    # --- title (≤ 60)
    suffix = f" | {SITE}"
    tail = f" – {kw} na meter" if metre else f" – {kw}"
    if metre and 60 - len(tail) - len(suffix) < 26:
        tail = f" – {kw}"
    if kw.lower() in core.lower() and not metre:
        tail = ""
    room = 60 - len(tail) - len(suffix)
    title = title_core(core, brand, room) + tail + suffix
    # --- description (≤ 155)
    if metre:
        rest = f" {kw[:1].upper() + kw[1:]} na metre – cena za 1 {label}, rezané na mieru. Doprava Packeta."
        head = core + (f", šírka {w}." if w else ".")
    else:
        dt = str(m.get("_delivery_text") or "")
        avail = "Skladom, expedícia do 2–3 dní." if "2–3" in dt else "Na objednávku."
        rest = f" {avail} Doprava Packeta po celom Slovensku. {SITE}"
        head = core + "."
    if len(head) + len(rest) > 155:
        head = _cut(core, 155 - len(rest) - 1) + "."
    desc = (head + rest)[:155]
    focus = f"{brand} {kw}".strip() if brand and brand.lower() not in kw.lower() else kw
    # --- short description (vlastné slová; fakty z názvu, rozmerov, balenia)
    sd_txt = _txt(p.get("short_description"))
    sd_txt = NOTE_RE.sub("", sd_txt).strip()
    supplier_sent = ""
    for k, v in PARA.items():
        if k[:40] in sd_txt:
            supplier_sent = v
            break
    parts = []
    if metre:
        nm = re.search(r"Predáva sa po metroch:.*?z role\.(?: Šírka [^.]*?(?:, dĺžka role [^.]*?)?\.)?", _txt(p.get("short_description")), re.S)
        if nm:
            parts.append(f"<p>{nm.group(0)}</p>")
    body = [f"{core}."]
    body.append(supplier_sent or f"{kwsent}.")
    for a in p.get("attributes") or []:
        if a.get("name") == "Balenie" and a.get("options"):
            body.append(f"Balenie: {a['options'][0]}.")
    if metre:
        body.append("Objednávate počet metrov – fóliu narežeme z role na mieru a pošleme cez Packetu.")
    else:
        body.append("Doručenie cez Packetu na výdajné miesto alebo kuriérom po celom Slovensku.")
    parts.append("<p>" + " ".join(body) + "</p>")
    return {"title": title, "description": desc, "focus": focus, "short_description": "\n".join(parts) + "\n", "alt": core}


def dedupe_titles(items, prods_by_id):
    """Duplicitné tituly → doplň rozlišujúce slová (šírka / variant), inak kód ART."""
    from collections import defaultdict
    groups = defaultdict(list)
    for it in items:
        groups[it["title"]].append(it)
    suffix = f" | {SITE}"
    for t, grp in groups.items():
        if len(grp) < 2:
            continue
        cores = [_dedup(core_name(html.unescape(prods_by_id[it["id"]]["name"])).split()) for it in grp]
        common = set.intersection(*[set(c) for c in cores])
        for it, c in zip(grp, cores):
            p = prods_by_id[it["id"]]
            kwpart = t[len(t) - len(suffix):] if False else ""
            m = re.search(r"( – [^|]+?)?" + re.escape(suffix) + r"$", t)
            tail = (m.group(1) or "").replace(" na meter", "") if m else ""
            w = width_of(html.unescape(p["name"]))
            diff = [x for x in c if x not in common]
            lead = " ".join(c[:2])
            room = 60 - len(tail) - len(suffix)
            cand = _cut(" ".join([lead] + diff + ([w] if w else [])), room)
            it["title"] = cand + tail + suffix
    seen = defaultdict(int)
    for it in items:
        seen[it["title"]] += 1
    for it in items:
        if seen[it["title"]] > 1:
            art = str(prods_by_id[it["id"]].get("sku", "")).replace("IDEO-", "")
            m = re.search(r"( – [^|]+?)?" + re.escape(suffix) + r"$", it["title"])
            tail = (m.group(1) or "") if m else ""
            base = it["title"][: m.start()] if m else it["title"]
            room = 60 - len(tail) - len(suffix) - len(art) - 1
            it["title"] = _cut(base, room) + " " + art + tail + suffix


def wc():
    s = requests.Session()
    s.auth = (os.environ["WC_CONSUMER_KEY"], os.environ["WC_CONSUMER_SECRET"])
    return s, os.environ["WC_URL"].rstrip("/") + "/wp-json/"


def fetch(s, base, statuses=("publish", "draft")):
    rows = {}
    for st in statuses:
        pg = 1
        while True:
            r = s.get(base + "wc/v3/products", params=dict(per_page=100, page=pg, status=st, search="IDEO-"), timeout=180)
            if r.status_code != 200:
                break
            j = r.json()
            for p in j:
                if str(p.get("sku", "")).upper().startswith("IDEO-"):
                    rows[p["id"]] = p
            if len(j) < 100:
                break
            pg += 1
    return list(rows.values())


def indexnow(urls):
    ok = 0
    for i in range(0, len(urls), 9000):
        r = requests.post("https://api.indexnow.org/indexnow", json={"host": HOST, "key": INDEXNOW_KEY,
                          "keyLocation": f"https://{HOST}/{INDEXNOW_KEY}.txt", "urlList": urls[i:i + 9000]}, timeout=60)
        print("IndexNow", r.status_code, len(urls[i:i + 9000]))
        ok += r.status_code in (200, 202)
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--ids", default="")
    ap.add_argument("--backup", default="")
    ap.add_argument("--indexnow", action="store_true")
    ap.add_argument("--dump", default="")
    ap.add_argument("--workers", type=int, default=2)
    a = ap.parse_args()
    s, base = wc()
    prods = fetch(s, base)
    if a.ids:
        ids = {int(x) for x in a.ids.split(",")}
        prods = [p for p in prods if p["id"] in ids]
    todo = [p for p in prods if a.force or str(_meta(p).get("_sg_seo_v") or "") != VERSION]
    wp = None
    if os.environ.get("WP_USER") and os.environ.get("WP_APP_PASSWORD"):
        wp = requests.Session(); wp.auth = (os.environ["WP_USER"], os.environ["WP_APP_PASSWORD"])
    out, backup, done, err = [], [], [], 0
    byid = {p["id"]: p for p in prods}
    allg = [{"id": p["id"], **build(p)} for p in prods]
    dedupe_titles(allg, byid)
    gmap = {g["id"]: g for g in allg}
    import threading
    from concurrent.futures import ThreadPoolExecutor
    lock = threading.Lock()

    def one(p):
        nonlocal err
        try:
            _one(p)
        except Exception as e:  # noqa: BLE001
            with lock:
                err += 1
            print("ERR", p["id"], str(e)[:120], flush=True)

    def _one(p):
        nonlocal err
        g = gmap[p["id"]]
        with lock:
            out.append(g)
        if not a.apply:
            return
        m = _meta(p)
        with lock:
            backup.append({"id": p["id"], "short_description": p.get("short_description"), "images": [{"id": i.get("id"), "alt": i.get("alt")} for i in p.get("images") or []],
                           "meta": {k: m.get(k) for k in ("rank_math_title", "rank_math_description", "rank_math_focus_keyword", "_sg_seo_v")}})
            if a.backup:
                Path(a.backup).write_text(json.dumps(backup, ensure_ascii=False), "utf-8")
        payload = {"short_description": g["short_description"], "meta_data": [
            {"key": "rank_math_title", "value": g["title"]}, {"key": "rank_math_description", "value": g["description"]},
            {"key": "rank_math_focus_keyword", "value": g["focus"]}, {"key": "_sg_seo_v", "value": VERSION}]}
        r = s.put(base + f"wc/v3/products/{p['id']}", json=payload, timeout=180)
        if r.status_code != 200:
            with lock:
                err += 1
            print("ERR", p["id"], r.status_code, r.text[:150], flush=True)
            return
        if wp:
            for i in p.get("images") or []:
                if i.get("id") and (i.get("alt") or "") != g["alt"]:
                    wp.post(base + f"wp/v2/media/{i['id']}", json={"alt_text": g["alt"]}, timeout=60)
        if p.get("status") == "publish":
            with lock:
                done.append(p["permalink"])

    with ThreadPoolExecutor(max_workers=max(1, a.workers)) as ex:
        list(ex.map(one, todo))
    if a.dump:
        Path(a.dump).write_text(json.dumps(out, ensure_ascii=False, indent=1), "utf-8")
    print(json.dumps({"products": len(prods), "todo": len(todo), "updated": len(done) if a.apply else 0, "errors": err}))
    if a.indexnow and done:
        indexnow(done)
    return 0 if not err else 3


if __name__ == "__main__":
    sys.exit(main())
