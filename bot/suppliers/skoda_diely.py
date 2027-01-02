#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Škoda-diely.sk (https://www.skoda-diely.sk) — originálne diely Škoda + značkové diely.

Verejné stránky produktov (ceny sú verejné, náš účet nemá B2B zľavu) → bez prihlásenia.
robots.txt: nič nezakazuje; katalóg = sitemap.xml (≈35 tis. URL /nahradny-diel/…).
Šetrné tempo: predvolene ≥ 2 s medzi požiadavkami (SKODA_DIELY_DELAY).

Stránka produktu:
  h1 span.title            názov
  #product-id ul li        OE čísla (prvé = hlavné, ďalšie = nahradené/alternatívne)
  .var                     „Varianta dielu: Škoda (originálny diel)“ / „Bosch …“ / „Čína …“
  .availability            schema.org InStock/OutOfStock + text „SKLADOM N ks“ / „Posledný 1 kus SKLADOM“
                           + „doručený najneskôr do troch pracovných dní“
  itemprop=price           cena s DPH; <small> „30,63 € bez DPH“
  itemprop=description     krátky popis
  .suitablefor             vhodnosť pre modely Škoda + motory
  .appearance              kategórie (drobčeky)
  .thumbs a.fancy-product  fotky
"""
from __future__ import annotations

import html as _html
import os
import re
import time
from typing import Dict, Iterator, List, Optional
from urllib.parse import urljoin

from .base import BaseSupplier, HttpClient, ProductRaw

BASE = "https://www.skoda-diely.sk"
SITEMAP = BASE + "/sitemap.xml"
SUPPLIER_KEY = "koda-diely-sk"   # slug v HQ (suppliers.id 14) — vznikol bez „Š“
UA = "Mozilla/5.0 (compatible; SmartGarazBot/1.0; +https://www.smartgaraz.sk)"

_SK_WORDS = {"jedneho": 1, "jedného": 1, "dvoch": 2, "troch": 3, "styroch": 4, "štyroch": 4, "piatich": 5,
             "siestich": 6, "šiestich": 6, "siedmich": 7, "osmich": 8, "ôsmich": 8, "deviatich": 9, "desiatich": 10}


def norm_code(s: str) -> str:
    """Normalizovaný kód: veľké písmená, bez medzier, bodiek, pomlčiek, lomiek; bez prefixu VAG/OE/ŠKODA."""
    s = _html.unescape(str(s or "")).replace("\xa0", " ").upper().strip()
    s = re.sub(r"^(VAG|OE|OEM|SKODA|ŠKODA|QP-OEMSKODA-|QP-OEMSKODA)[\s\-_:]*", "", s)
    return re.sub(r"[^A-Z0-9]", "", s)


def _txt(s: str) -> str:
    s = re.sub(r"<[^>]+>", " ", s or "")
    return re.sub(r"\s+", " ", _html.unescape(s).replace("\xa0", " ")).strip()


def _money(s: str) -> Optional[float]:
    try:
        return round(float(str(s).replace("\xa0", "").replace(" ", "").replace(",", ".")), 2)
    except (TypeError, ValueError):
        return None


def slug_info(url: str) -> Dict[str, str]:
    slug = url.rstrip("/").rsplit("/", 1)[-1]
    slug = slug[:-5] if slug.endswith(".html") else slug
    parts = slug.split("-")
    return {"oe": parts[0].upper(), "brand_slug": parts[-2] if len(parts) > 2 else "", "id": parts[-1]}


def parse_delivery_days(text: str) -> Optional[int]:
    t = (text or "").lower()
    m = re.search(r"do\s+(\d+)\s*(?:pracovn\w*\s+)?(?:dní|dni|dni|dňa)", t)
    if m:
        return int(m.group(1))
    m = re.search(r"do\s+([a-záäčďéíĺľňóôŕšťúýž]+)\s+(?:pracovn\w*\s+)?(?:dní|dni)", t)
    if m and m.group(1) in _SK_WORDS:
        return _SK_WORDS[m.group(1)]
    m = re.search(r"do\s+(\d+)\s*(?:týždňov|týždne|týždeň)", t)
    if m:
        return int(m.group(1)) * 7
    return None


def parse_product_html(html: str, url: str) -> Optional[Dict]:
    if not html or 'itemtype="https://schema.org/Product"' not in html:
        return None
    h = re.sub(r"<(svg|script|style)\b.*?</\1>", "", html, flags=re.S | re.I)
    out: Dict = {"url": url}
    m = re.search(r'<h1>\s*<span class="title"[^>]*>(.*?)</span>', h, re.S)
    out["name"] = _txt(m.group(1)) if m else _txt((re.search(r"<title>(.*?)</title>", h, re.S) or re.match("", "")).group(1))
    pid = re.search(r'id="product-id">(.*?)</ul>', h, re.S)
    oes: List[str] = []
    if pid:
        for li in re.findall(r"<li>(.*?)</li>", pid.group(1), re.S):
            c = norm_code(li and _txt(li))
            if c and c not in oes:
                oes.append(c)
    si = slug_info(url)
    if not oes and si["oe"]:
        oes = [si["oe"]]
    out["oe"] = oes[0] if oes else ""
    out["oe_numbers"] = oes
    v = re.search(r'<div class="var">\s*<span>(.*?)</span>', h, re.S)
    variant = _txt(v.group(1)) if v else ""
    variant = re.sub(r"^Varianta dielu:\s*", "", variant)
    out["variant"] = variant
    brand = variant.split("(")[0].strip() if variant else ""
    if not brand:
        brand = si["brand_slug"].capitalize()
    out["brand"] = brand
    out["original"] = bool(re.search(r"originálny diel", variant, re.I)) or brand.lower() in ("škoda", "skoda")
    av = re.search(r'<div class="availability">(.*?)</div\s*>', h, re.S)
    av_html = av.group(1) if av else ""
    av_text = _txt(av_html)
    out["availability_text"] = av_text
    schema_in = "schema.org/InStock" in av_html
    qty = None
    m = re.search(r"SKLADOM\s+(\d+)\s*ks", av_text, re.I) or re.search(r"Posledný\s+(\d+)\s*kus", av_text, re.I)
    if m:
        qty = int(m.group(1))
    oos = bool(re.search(r"nie je skladom|nedostupn|vypredan|na objednávku|schema\.org/OutOfStock|Discontinued", av_html, re.I)) and not schema_in
    out["in_stock"] = bool(schema_in and not oos)
    out["stock_qty"] = qty if out["in_stock"] else 0
    out["delivery_days"] = parse_delivery_days(av_text)
    dm = re.search(r"(doručený[^.]*\.)", av_text)
    out["delivery_text"] = dm.group(1).strip() if dm else ""
    p = re.search(r'itemprop="price"\s+content="([\d.]+)"', h)
    out["price_vat"] = _money(p.group(1)) if p else None
    n = re.search(r"<small>\s*([\d\s\xa0,\.]+)\s*€\s*&nbsp;<span>bez", h)
    out["price_net"] = _money(n.group(1)) if n else (round(out["price_vat"] / 1.23, 2) if out["price_vat"] else None)
    d = re.search(r'itemprop="description"[^>]*>(.*?)</span>', h, re.S)
    out["description"] = _txt(d.group(1)) if d else ""
    imgs = []
    th = re.search(r'<div class="thumbs">(.*?)<!-- /\.thumbs -->', h, re.S)
    for u in re.findall(r'href="(/data/items/[^"]+?_(?:xl|l)\.jpg)"', th.group(1) if th else ""):
        a = urljoin(BASE, u)
        if a not in imgs:
            imgs.append(a)
    if not imgs:
        for u in re.findall(r'<img src="(/data/items/[^"]+?\.jpg)"[^>]*itemprop="image"', h):
            imgs.append(urljoin(BASE, u))
    out["images"] = imgs
    models: List[str] = []
    fit: List[Dict[str, str]] = []
    sf = re.search(r'<div class="suitablefor">(.*?)<span class="close">', h, re.S)
    if sf:
        for o in re.findall(r"<option[^>]*>(.*?)</option>", sf.group(1), re.S):
            t = _txt(o)
            if t and t not in models:
                models.append(t)
        for blk in re.finditer(r"<strong>(Diel je vhodný pre .*?)</strong>\s*<table>(.*?)</table>", sf.group(1), re.S):
            model = re.sub(r"\s*s motormi:?\s*$", "", _txt(blk.group(1)).replace("Diel je vhodný pre ", ""))
            for tr in re.findall(r"<tr>(.*?)</tr>", blk.group(2), re.S):
                tds = [_txt(x) for x in re.findall(r"<td>(.*?)</td>", tr, re.S)]
                if len(tds) >= 4:
                    fit.append({"model": model, "engine": tds[0], "power": tds[1], "code": tds[2], "years": tds[3]})
    out["models"] = models
    out["fitment"] = fit
    cats: List[str] = []
    ap = re.search(r'<div class="appearance">(.*?)</div>', h, re.S)
    if ap:
        spans = re.findall(r"<span>(.*?)</span>", ap.group(1), re.S)
        if spans:
            cats = [c.strip() for c in _txt(spans[0]).split("→") if c.strip()]
    out["categories"] = cats
    can = re.search(r'itemprop="url" content="([^"]+)"', h)
    if can:
        out["url"] = urljoin(BASE, can.group(1))
    out["site_id"] = si["id"]
    return out


class SkodaDielySupplier(BaseSupplier):
    source_name = SUPPLIER_KEY

    def __init__(self, http: Optional[HttpClient] = None, credentials: Optional[Dict[str, str]] = None):
        delay = float(os.getenv("SKODA_DIELY_DELAY", "2.0"))
        super().__init__(http=http or HttpClient(delay=delay), credentials=credentials)
        self._public_only = True
        try:
            self.http.session.headers["User-Agent"] = UA
        except Exception:
            pass

    def ensure_login(self) -> bool:  # verejné stránky, bez prihlásenia
        return True

    def _get(self, url: str) -> Optional[str]:
        for attempt in range(3):
            try:
                r = self.http.get(url, timeout=60)
            except Exception:
                time.sleep(5 * (attempt + 1))
                continue
            if r.status_code == 200:
                return r.text
            if r.status_code in (404, 410):
                return None
            if r.status_code in (403, 429, 503):
                time.sleep(30 * (attempt + 1))
                continue
            time.sleep(5)
        return None

    def discover_product_urls(self, limit: Optional[int] = None) -> List[str]:
        xml = self._get(SITEMAP) or ""
        urls = [u for u in re.findall(r"<loc>(.*?)</loc>", xml) if "/nahradny-diel/" in u]
        return urls[:limit] if limit else urls

    def lookup(self, url: str) -> Optional[Dict]:
        html = self._get(url)
        return parse_product_html(html, url) if html else None

    def search(self, oe: str) -> List[str]:
        """Vyhľadanie podľa OE čísla (vyhľadávanie webu)."""
        q = norm_code(oe)
        html = self._get(f"{BASE}/vyhladavanie.html?q={q}") or self._get(f"{BASE}/hledani.html?q={q}") or ""
        found = []
        for u in re.findall(r'href="(/nahradny-diel/[^"#?]+\.html)"', html):
            a = urljoin(BASE, u)
            if a not in found:
                found.append(a)
        return found

    def parse_product(self, url: str) -> Optional[ProductRaw]:
        d = self.lookup(url)
        if not d:
            return None
        return ProductRaw(
            source=SUPPLIER_KEY,
            source_url=d["url"],
            sku=d["oe"],
            name=d["name"],
            brand=d["brand"],
            price=d["price_vat"],
            currency="EUR",
            in_stock=d["in_stock"],
            stock_qty=d["stock_qty"],
            description=d["description"],
            images=d["images"],
            oe_numbers=d["oe_numbers"],
            raw_extra=d,
        )

    def iter_catalog(self, limit: Optional[int] = None) -> Iterator[ProductRaw]:
        for u in self.discover_product_urls():
            p = self.parse_product(u)
            if p:
                yield p
