#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
===============================================================================
Importný bot pre 4CARS (b2b.4cars.sk) → SMARTgaráž.sk (WooCommerce)
===============================================================================

Zdroj:
  - Priame JSON B2B API portálu b2b.4cars.sk (bez spoliehania sa na XML feed).
  - Prihlásenie cez HQ (HQ_SYNC_TOKEN → /api/sync/credentials?supplier=4cars)
    s fallbackom na env premenné FOURCARS_USER / FOURCARS_EMAIL a FOURCARS_PASSWORD.

Pravidlá (SMARTgaráž.sk / Lavro s.r.o.):
  1. Cenotvorba používa výhradne bot/pricing.py (calculate_retail):
     - Nákupná cena je B2B cena s DPH (price_tax_incl, 23 % DPH), pretože
       Lavro s.r.o. nie je platca DPH (COST_HAS_VAT=1, žiadna dvojitá DPH).
     - Štandardná marža +35 % (oleje min. +20 %), paušál +0,60 €/ks,
       zaokrúhlenie na ,90, minimálny zisk 1,50 € a min. 1,20× NC s DPH.
  2. Dodanie od januára (predvolene do 2027-01-12):
     - Riadené parametrom --preorder-until / env FOURCARS_PREORDER_UNTIL.
     - V januári stačí nastaviť prázdnu hodnotu "" (alebo po 2027-01-12 sa
       automaticky prepne na bežné dodanie "2–3 pracovné dni").
  3. Kategorizácia vždy do slovenskej taxonómie SMARTgaráž (bot/taxonomy.py),
     nikdy Uncategorized.
  4. Režimy:
     - --mode import      dávkový import skladových produktov s atomickým stavom
     - --mode sync-stock  rýchla synchronizácia skladu a cien existujúcich 4CARS-* produktov
     + --dry-run (bez zápisu do WooCommerce).
"""

from __future__ import annotations

import argparse
import html
import json
import logging
import os
import re
import sys
import time
import unicodedata
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import requests

_BOT_DIR = os.path.dirname(os.path.abspath(__file__))
if _BOT_DIR not in sys.path:
    sys.path.insert(0, _BOT_DIR)

import pricing  # noqa: E402
import shop_guard  # noqa: E402
import indexnow_ping  # noqa: E402
import taxonomy  # noqa: E402
from suppliers.hq_credentials import supplier_login  # noqa: E402

LOG = logging.getLogger("import_4cars")

B2B_ORIGIN = "https://b2b.4cars.sk"
FALLBACK_API_URL = "https://zhyrjqwfpforobdnnaih.supabase.co/functions/v1/b2b-api"
SUPPLIER_KEY = "4cars"
DEFAULT_STATE_PATH = os.path.join(_BOT_DIR, "data", "4cars_state.json")
DEFAULT_PREORDER_UNTIL = "2027-01-12"
NORMAL_DELIVERY_TEXT = "2–3 pracovné dni"
NORMAL_DELIVERY_DAYS = "2-3"
PREORDER_DELIVERY_DAYS = "14-21"
USER_AGENT = "SmartGarazBot/1.0 (+https://smartgaraz.sk)"


def _fold(text: str) -> str:
    s = unicodedata.normalize("NFKD", str(text or ""))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", s.lower()).strip()


def _strip_html(raw_html: str) -> str:
    if not raw_html:
        return ""
    text = re.sub(r"<br\s*/?>", "\n", raw_html, flags=re.IGNORECASE)
    text = re.sub(r"</(p|div|li|h[1-6]|tr)>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text).replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def _format_sk_date(iso_date: str) -> str:
    try:
        d = date.fromisoformat(iso_date.strip())
        return f"{d.day}. {d.month}. {d.year}"
    except Exception:
        return iso_date.strip()


def resolve_delivery_info(
    preorder_until: Optional[str],
    *,
    today: Optional[date] = None,
) -> Tuple[bool, str, str, str]:
    """Vráti (is_preorder, delivery_text, delivery_days, html_notice).

    Ak je preorder_until prázdne alebo dnešný dátum >= preorder_until,
    automaticky prepne na bežné dodanie 2–3 pracovné dni.
    """
    raw = (preorder_until or "").strip()
    if raw:
        try:
            until_date = date.fromisoformat(raw)
            now_date = today or date.today()
            if now_date < until_date:
                sk_d = _format_sk_date(raw)
                text = f"Odosielame od {sk_d} (podľa dostupnosti u dodávateľa)"
                notice = (
                    f'<p class="sg-4cars-january-notice"><strong>Dostupnosť a odoslanie:</strong> '
                    f"Objednávky s týmto produktom vybavujeme a odosielame od <strong>{sk_d}</strong> "
                    f"podľa dostupnosti u dodávateľa.</p>"
                )
                return True, text, PREORDER_DELIVERY_DAYS, notice
        except ValueError:
            LOG.warning("Neplatný formát FOURCARS_PREORDER_UNTIL=%r (očakávaný YYYY-MM-DD)", raw)
    return False, NORMAL_DELIVERY_TEXT, NORMAL_DELIVERY_DAYS, ""


CATEGORY_ID_MAP: Dict[int, List[str]] = {
    # L2=288 Detailing a autokozmetika
    288: ["Autokozmetika & Detail", "Exteriér & umývanie"],
    289: ["Autokozmetika & Detail", "Exteriér & umývanie"],
    290: ["Autokozmetika & Detail", "Exteriér & umývanie"],
    291: ["Autokozmetika & Detail", "Interiér"],
    292: ["Autokozmetika & Detail", "Exteriér & umývanie"],
    322: ["Autokozmetika & Detail", "Disky & pneumatiky"],
    304: ["Autokozmetika & Detail", "Mikrovlákno & utierky"],
    313: ["Autokozmetika & Detail", "Detailingové náradie"],
    321: ["Autokozmetika & Detail", "Leštenie & vosky"],
    # L2=162 Oleje a kvapaliny
    162: ["Motorové oleje & Kvapaliny", "Motorové oleje"],
    180: ["Motorové oleje & Kvapaliny", "Motorové oleje"],
    346: ["Autochémia & Aditíva", "Aditíva do nafty & benzínu"],
    # L2=159 Elektro a Hifi
    159: ["Autoelektronika & príslušenstvo", "Komfort & doplnky"],
    174: ["Autoelektronika & príslušenstvo", "Audio & multimédiá"],
    175: ["Autoelektronika & príslušenstvo", "Nabíjanie & napájanie"],
    176: ["Autoelektronika & príslušenstvo", "Osvetlenie & výstražné svetlá"],
    # L2=160 Farby a laky
    160: ["Dielenská chémia & Údržba", "Aerosóly & Spreje"],
    177: ["Náradie & Vybavenie", "Karoséria & čalúnenie – náradie"],
    178: ["Dielenská chémia & Údržba", "Aerosóly & Spreje"],
    179: ["Dielenská chémia & Údržba", "Aerosóly & Spreje"],
    # L2=157 Bezpečnosť a povinná výbava
    157: ["Autoelektronika & príslušenstvo", "Komfort & doplnky"],
    170: ["Autoelektronika & príslušenstvo", "Komfort & doplnky"],
    171: ["Autoelektronika & príslušenstvo", "Komfort & doplnky"],
    172: ["Autoelektronika & príslušenstvo", "Autoalarmy & zabezpečenie"],
    347: ["Autoelektronika & príslušenstvo", "Komfort & doplnky"],
    # L2=163 Zimná výbava
    163: ["Autokozmetika & Detail", "Exteriér & umývanie"],
    279: ["Autokozmetika & Detail", "Exteriér & umývanie"],
    # L2=158 Dom a záhrada
    158: ["Autokozmetika & Detail", "Exteriér & umývanie"],
    173: ["Autokozmetika & Detail", "Exteriér & umývanie"],
    # L2=156 Autodoplnky + L3
    156: ["Autoelektronika & príslušenstvo", "Komfort & doplnky"],
    164: ["Autoelektronika & príslušenstvo", "Komfort & doplnky"],
    165: ["Autokozmetika & Detail", "Interiér"],
    166: ["Autoelektronika & príslušenstvo", "Komfort & doplnky"],
    167: ["Autoelektronika & príslušenstvo", "Komfort & doplnky"],
    168: ["Náradie & Vybavenie", "Dielenské vybavenie"],
    169: ["Autokozmetika & Detail", "Exteriér & umývanie"],
    283: ["Autoelektronika & príslušenstvo", "Komfort & doplnky"],
    285: ["Autokozmetika & Detail", "Exteriér & umývanie"],
}


def _validate_taxonomy_path(path: Sequence[str]) -> List[str]:
    if len(path) >= 2 and path[0] in taxonomy.CATEGORY_TREE:
        if path[1] in taxonomy.CATEGORY_TREE[path[0]]:
            return [path[0], path[1]]
    return ["Autoelektronika & príslušenstvo", "Komfort & doplnky"]


def categorize_4cars_product(
    name: str,
    cat_id: Optional[int] = None,
    parent_cat_id: Optional[int] = None,
    cat_name: str = "",
) -> List[str]:
    blob = _fold(f"{name} {cat_name}")

    if any(k in blob for k in ("stierac", "gumicka stierac", "ramienk")):
        return _validate_taxonomy_path(["Náhradné diely", "Karoséria & svetlá"])
    if any(k in blob for k in ("ziarovk", "led h1", "led h4", "led h7", "xenon", "svetlomet", "majak")):
        return _validate_taxonomy_path(["Autoelektronika & príslušenstvo", "Osvetlenie & výstražné svetlá"])
    if any(k in blob for k in ("autokamer", "cuvacia kamera", "parkovaci senzor")):
        return _validate_taxonomy_path(["Autoelektronika & príslušenstvo", "Parkovacie kamery"])
    if any(k in blob for k in ("mikrovlakn", "utierk", "uterak", "susenie")):
        return _validate_taxonomy_path(["Autokozmetika & Detail", "Mikrovlákno & utierky"])
    if any(k in blob for k in ("vosk", "lestenk", "lestiac", "keramik", "sealant", "detailer")):
        return _validate_taxonomy_path(["Autokozmetika & Detail", "Leštenie & vosky"])
    if any(k in blob for k in ("pneumatik", "diskov", "elektron", "puklic")):
        return _validate_taxonomy_path(["Autokozmetika & Detail", "Disky & pneumatiky"])
    if any(k in blob for k in ("folie", "folia", "karbonova folia", "ppf")):
        return _validate_taxonomy_path(["Autofólie & PPF", "Wrap fólie"])
    if pricing.is_oil_product(name=name, category=cat_name):
        return _validate_taxonomy_path(["Motorové oleje & Kvapaliny", "Motorové oleje"])
    if any(k in blob for k in ("brzdova kvapalina", "dot 4", "dot4")):
        return _validate_taxonomy_path(["Motorové oleje & Kvapaliny", "Brzdové kvapaliny"])
    if any(k in blob for k in ("chladiaca kvapalina", "nemrznuc", "g12", "g13")):
        return _validate_taxonomy_path(["Motorové oleje & Kvapaliny", "Chladiace kvapaliny"])
    if any(k in blob for k in ("kluc", "racn", "skrutkovac", "klie", "zdvihak", "gola", "naradi")):
        return _validate_taxonomy_path(["Náradie & Vybavenie", "Dielenské vybavenie"])

    for cid in (cat_id, parent_cat_id):
        if cid is not None and cid in CATEGORY_ID_MAP:
            return _validate_taxonomy_path(CATEGORY_ID_MAP[cid])

    return _validate_taxonomy_path(["Autoelektronika & príslušenstvo", "Komfort & doplnky"])


class FourCarsB2BClient:
    """Autentifikovaný klient pre JSON API portálu b2b.4cars.sk."""

    def __init__(
        self,
        email: str,
        password: str,
        *,
        delay: float = 0.35,
        timeout: float = 30.0,
    ) -> None:
        self.email = email.strip()
        self.password = password.strip()
        self.delay = max(0.1, float(delay))
        self.timeout = float(timeout)
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                ),
                "Accept-Language": "sk-SK,sk;q=0.9,en;q=0.8",
                "Origin": B2B_ORIGIN,
                "Referer": f"{B2B_ORIGIN}/",
                "x-b2b-client": "pwa",
                "Content-Type": "application/json",
            }
        )
        self.api_url = FALLBACK_API_URL
        self.anon_key = ""
        self.session_token = ""
        self._last_req_ts = 0.0
        self._logged_in = False

    def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_req_ts
        if elapsed < self.delay:
            time.sleep(self.delay - elapsed)
        self._last_req_ts = time.monotonic()

    def discover_api_config(self) -> None:
        r = self.session.get(f"{B2B_ORIGIN}/", timeout=self.timeout)
        r.raise_for_status()
        scripts = re.findall(r'src="(/assets/index-[^"]+\.js)"', r.text)
        if not scripts:
            scripts = re.findall(r'src="([^"]+\.js)"', r.text)
        for sc in scripts:
            js_url = sc if sc.startswith("http") else f"{B2B_ORIGIN}{sc}"
            rj = self.session.get(js_url, timeout=self.timeout)
            if rj.status_code != 200:
                continue
            m_url = re.search(r'"(https://[^"]+/functions/v1/b2b-api)"', rj.text)
            m_jwt = re.search(r'"(eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)"', rj.text)
            if m_url:
                self.api_url = m_url.group(1)
            if m_jwt:
                self.anon_key = m_jwt.group(1)
                break
        if not self.anon_key:
            raise RuntimeError("Nepodarilo sa zistiť konfiguráciu API z b2b.4cars.sk")

    def _api_headers(self) -> Dict[str, str]:
        hdrs = {
            "apikey": self.anon_key,
            "Authorization": f"Bearer {self.anon_key}",
            "x-b2b-client": "pwa",
            "Content-Type": "application/json",
        }
        if self.session_token:
            hdrs["x-b2b-session"] = self.session_token
        return hdrs

    def login(self) -> Dict[str, Any]:
        if not self.email or not self.password:
            raise RuntimeError("Chýbajú prihlasovacie údaje pre 4CARS (FOURCARS_EMAIL / FOURCARS_PASSWORD alebo HQ).")
        if not self.anon_key:
            self.discover_api_config()
        self._throttle()
        resp = self.session.post(
            self.api_url,
            json={
                "action": "auth.login",
                "params": {
                    "email": self.email,
                    "password": self.password,
                    "remember": True,
                    "lang": "sk",
                },
            },
            headers=self._api_headers(),
            timeout=self.timeout,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"4CARS B2B login zlyhal (HTTP {resp.status_code})")
        body = resp.json()
        if not body.get("success"):
            raise RuntimeError(f"4CARS B2B login odmietnutý: {body.get('error')}")
        data = body.get("data") or {}
        if data.get("session_token"):
            self.session_token = str(data["session_token"])
        self._logged_in = True
        return data.get("profile") or {}

    def call(
        self,
        action: str,
        params: Optional[Dict[str, Any]] = None,
        *,
        retries: int = 4,
    ) -> Dict[str, Any]:
        if not self._logged_in:
            self.login()
        last_err: Optional[Exception] = None
        relogged = False
        for attempt in range(retries):
            self._throttle()
            try:
                resp = self.session.post(
                    self.api_url,
                    json={"action": action, "params": params or {}},
                    headers=self._api_headers(),
                    timeout=self.timeout,
                )
                if resp.status_code in (401, 403) and not relogged:
                    LOG.warning("4CARS B2B session vypršala (%s), skúšam 1× znova prihlásiť", resp.status_code)
                    relogged = True
                    self.login()
                    continue
                if resp.status_code in (429, 500, 502, 503, 504):
                    wait_s = min(30.0, 2.0 * (attempt + 1))
                    LOG.warning("4CARS B2B HTTP %s pre %s, čakám %.1fs", resp.status_code, action, wait_s)
                    time.sleep(wait_s)
                    continue
                resp.raise_for_status()
                body = resp.json()
                if not body.get("success"):
                    err = body.get("error") or {}
                    code = err.get("code") if isinstance(err, dict) else str(err)
                    if code == "login_required" and not relogged:
                        relogged = True
                        self.login()
                        continue
                    raise RuntimeError(f"4CARS API chyba pre {action}: {err}")
                return body.get("data") or {}
            except Exception as exc:
                last_err = exc
                time.sleep(min(20.0, 1.5 * (attempt + 1)))
        raise RuntimeError(f"4CARS API {action} zlyhalo po {retries} pokusoch: {last_err}")

    def get_categories(self, id_lang: int = 2) -> List[Dict[str, Any]]:
        data = self.call("getCategories", {"id_lang": id_lang})
        return list(data.get("categories") or [])

    def get_manufacturers(self) -> Dict[int, str]:
        data = self.call("getManufacturers", {})
        out: Dict[int, str] = {}
        for m in data.get("manufacturers") or []:
            try:
                out[int(m["id"])] = str(m.get("name") or "").strip()
            except Exception:
                continue
        return out

    def search_products(
        self,
        *,
        category: Optional[int] = None,
        page: int = 1,
        limit: int = 50,
        in_stock: Optional[bool] = None,
        id_lang: int = 2,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {"page": page, "limit": limit, "id_lang": id_lang}
        if category is not None:
            params["category"] = int(category)
        if in_stock is not None:
            params["in_stock"] = bool(in_stock)
        return self.call("searchProducts", params)

    def get_product_by_id(self, product_id: Any, id_lang: int = 2) -> Optional[Dict[str, Any]]:
        data = self.call("getProductById", {"product_id": str(product_id), "id_lang": id_lang})
        p = data.get("product")
        return p if isinstance(p, dict) else None


def _normalize_image_url(url: str) -> str:
    u = str(url or "").strip()
    if not u:
        return ""
    if "action=image" in u and not re.search(r"\.(jpe?g|png|webp)(\?|$)", u, re.I):
        sep = "&" if "?" in u else "?"
        return f"{u}{sep}ext=.jpg"
    return u


def _extract_cost_with_vat(product: Dict[str, Any]) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    tax_rate = float(product.get("tax_rate") or 0.23)
    if tax_rate > 1.0:
        tax_rate = tax_rate / 100.0
    excl = product.get("price_tax_excl")
    if excl is None:
        excl = product.get("price")
    incl = product.get("price_tax_incl")
    try:
        excl_f = float(excl) if excl not in (None, "") else None
    except (TypeError, ValueError):
        excl_f = None
    try:
        incl_f = float(incl) if incl not in (None, "") else None
    except (TypeError, ValueError):
        incl_f = None
    if (incl_f is None or incl_f <= 0) and excl_f and excl_f > 0:
        incl_f = round(excl_f * (1.0 + tax_rate), 4)
    try:
        base_incl = float(product.get("base_tax_incl") or 0) or None
    except (TypeError, ValueError):
        base_incl = None
    return incl_f, excl_f, base_incl


def transform_product(
    product: Dict[str, Any],
    *,
    brand: str = "",
    cat_id: Optional[int] = None,
    parent_cat_id: Optional[int] = None,
    cat_name: str = "",
    status: str = "draft",
    preorder_until: Optional[str] = DEFAULT_PREORDER_UNTIL,
    today: Optional[date] = None,
) -> Optional[Dict[str, Any]]:
    pid = str(product.get("id") or "").strip()
    name = html.unescape(str(product.get("name") or "")).strip()
    if not pid or not name:
        return None

    cost_incl, cost_excl, base_retail_incl = _extract_cost_with_vat(product)
    if cost_incl is None or cost_incl <= 0:
        return None

    try:
        stock_qty = int(float(product.get("stock") or 0))
    except (TypeError, ValueError):
        stock_qty = 0
    in_stock = stock_qty > 0

    supplier_sku = str(product.get("sku") or "").strip() or pid
    ean = str(product.get("ean") or "").strip()
    wc_sku = f"4CARS-{supplier_sku}"

    sg_cat_path = categorize_4cars_product(
        name=name,
        cat_id=cat_id,
        parent_cat_id=parent_cat_id,
        cat_name=cat_name,
    )

    price_res = pricing.calculate_retail(
        cost_incl,
        supplier=SUPPLIER_KEY,
        name=name,
        brand=brand,
        sku=wc_sku,
        category=" > ".join(sg_cat_path),
        cost_has_vat=True,
    )

    is_preorder, delivery_text, delivery_days, preorder_notice = resolve_delivery_info(
        preorder_until, today=today
    )

    raw_short = str(product.get("description_short") or "").strip()
    raw_desc = str(product.get("description") or "").strip()
    short_plain = _strip_html(raw_short) or _strip_html(raw_desc)[:260]
    short_parts = []
    if short_plain:
        short_parts.append(f"<p>{html.escape(short_plain)}</p>")
    if preorder_notice:
        short_parts.append(preorder_notice)
    short_desc = "\n".join(short_parts)

    desc_blocks: List[str] = []
    if raw_desc:
        desc_blocks.append(raw_desc)
    elif short_plain:
        desc_blocks.append(f"<p>{html.escape(short_plain)}</p>")
    if preorder_notice:
        desc_blocks.append(preorder_notice)

    spec_items = []
    if brand:
        spec_items.append(f"<li><strong>Značka:</strong> {html.escape(brand)}</li>")
    spec_items.append(f"<li><strong>Kód produktu:</strong> {html.escape(supplier_sku)}</li>")
    if ean:
        spec_items.append(f"<li><strong>EAN:</strong> {html.escape(ean)}</li>")
    spec_items.append(f"<li><strong>Dodanie:</strong> {html.escape(delivery_text)}</li>")
    desc_blocks.append("<ul>" + "".join(spec_items) + "</ul>")
    long_desc = "\n".join(desc_blocks)

    raw_imgs = list(product.get("images") or [])
    if not raw_imgs and product.get("imageUrl"):
        raw_imgs = [product["imageUrl"]]
    images = []
    seen_img = set()
    for u in raw_imgs:
        nu = _normalize_image_url(u)
        if nu and nu not in seen_img:
            seen_img.add(nu)
            images.append({"src": nu, "alt": name})
    images = images[:6]

    now_str = time.strftime("%Y-%m-%d %H:%M")
    avail_code = "sr" if in_stock else "na"
    meta_data = [
        {"key": "_sg_supplier", "value": SUPPLIER_KEY},
        {"key": "_supplier_source", "value": SUPPLIER_KEY},
        {"key": "_sg_supplier_art_no", "value": supplier_sku},
        {"key": "_sg_4cars_id", "value": pid},
        {"key": "_supplier_sku", "value": supplier_sku},
        {"key": "_mpn", "value": supplier_sku},
        {"key": "_ean", "value": ean},
        {"key": "_sg_ean", "value": ean},
        {"key": "_sg_brand", "value": brand},
        {"key": "_cost_price", "value": f"{cost_incl:.2f}"},
        {"key": "_sg_cost_net", "value": f"{(cost_excl or 0.0):.2f}"},
        {"key": "_sg_base_retail_incl", "value": f"{(base_retail_incl or 0.0):.2f}"},
        {"key": "_delivery_days", "value": delivery_days},
        {"key": "_delivery_text", "value": delivery_text},
        {"key": "_sg_avail", "value": avail_code},
        {"key": "_sg_avail_src", "value": f"4CARS (Zvolen): {delivery_text}"},
        {"key": "_sg_avail_checked", "value": now_str},
        {"key": "_sg_avail_oos", "value": "" if in_stock else "1"},
        {"key": "_sg_preorder_until", "value": (preorder_until or "").strip() if is_preorder else ""},
        {"key": "_supplier_stock", "value": str(max(0, stock_qty))},
        {"key": "_ai_processed", "value": "4cars_b2b_direct"},
    ]

    wc_payload: Dict[str, Any] = {
        "name": name,
        "type": "simple",
        "status": status,
        "sku": wc_sku,
        "regular_price": f"{price_res.retail_price:.2f}",
        "short_description": short_desc,
        "description": long_desc,
        "manage_stock": False,
        "stock_status": "instock" if in_stock else "outofstock",
        "images": images,
        "meta_data": meta_data,
    }

    return {
        "fourcars_id": pid,
        "sku": wc_sku,
        "supplier_sku": supplier_sku,
        "ean": ean,
        "name": name,
        "brand": brand,
        "cost_excl_eur": round(cost_excl or 0.0, 2),
        "cost_incl_eur": round(cost_incl, 2),
        "base_retail_incl_eur": round(base_retail_incl, 2) if base_retail_incl else None,
        "retail_eur": price_res.retail_price,
        "profit_eur": price_res.profit_eur,
        "margin_percent": price_res.margin_percent,
        "in_stock": in_stock,
        "stock_qty": stock_qty,
        "is_preorder": is_preorder,
        "delivery_text": delivery_text,
        "category_4cars": cat_name,
        "category_sk_path": sg_cat_path,
        "images_count": len(images),
        "wc_payload": wc_payload,
    }


def load_state(path: str) -> Dict[str, Any]:
    p = Path(path)
    if not p.exists():
        return {"imported_ids": {}, "last_run_at": ""}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("state not dict")
        data.setdefault("imported_ids", {})
        return data
    except Exception as exc:
        LOG.warning("Stavový súbor %s je poškodený (%s) — štartujem s čistým stavom.", path, exc)
        return {"imported_ids": {}, "last_run_at": ""}


def save_state_atomic(path: str, state: Dict[str, Any]) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    state["last_run_at"] = datetime.now(timezone.utc).isoformat()
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


class SmartGarazWC:
    """Ľahký WooCommerce REST v3 klient s shop_guard.wait_if_slow() a cache kategórií."""

    def __init__(self, url: str, key: str, secret: str, timeout: float = 45.0) -> None:
        self.base = url.rstrip("/") + "/wp-json/wc/v3"
        self.auth = (key, secret)
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})
        self._cat_cache: Dict[Tuple[str, int], int] = {}
        self._cats_loaded = False

    def _req(self, method: str, endpoint: str, **kwargs: Any) -> Any:
        url = f"{self.base}/{endpoint.lstrip('/')}"
        for attempt in range(4):
            shop_guard.wait_if_slow()
            try:
                resp = self.session.request(
                    method, url, auth=self.auth, timeout=self.timeout, **kwargs
                )
                if resp.status_code in (429, 500, 502, 503, 504):
                    time.sleep(min(25.0, 2.0 * (attempt + 1)))
                    continue
                resp.raise_for_status()
                return resp.json()
            except Exception as exc:
                if attempt == 3:
                    raise
                LOG.warning("WC %s %s pokus %d zlyhal: %s", method, endpoint, attempt + 1, exc)
                time.sleep(min(20.0, 2.0 * (attempt + 1)))
        return None

    def _load_categories(self) -> None:
        if self._cats_loaded:
            return
        page = 1
        while True:
            items = self._req("GET", "products/categories", params={"per_page": 100, "page": page}) or []
            if not items:
                break
            for c in items:
                key = (_fold(c.get("name", "")), int(c.get("parent") or 0))
                self._cat_cache[key] = int(c["id"])
            if len(items) < 100:
                break
            page += 1
        self._cats_loaded = True

    def ensure_category_path(self, path: Sequence[str]) -> List[Dict[str, int]]:
        self._load_categories()
        parent_id = 0
        ids: List[Dict[str, int]] = []
        for seg in path:
            key = (_fold(seg), parent_id)
            cid = self._cat_cache.get(key)
            if not cid:
                created = self._req(
                    "POST", "products/categories", json={"name": seg, "parent": parent_id}
                )
                cid = int(created["id"])
                self._cat_cache[key] = cid
            ids.append({"id": cid})
            parent_id = cid
        return ids

    def find_by_sku(self, sku: str) -> Optional[Dict[str, Any]]:
        items = self._req("GET", "products", params={"sku": sku, "per_page": 5}) or []
        for p in items:
            if str(p.get("sku") or "").strip().lower() == sku.strip().lower():
                return p
        return None

    def upsert_product(self, record: Dict[str, Any]) -> Tuple[int, str]:
        payload = dict(record["wc_payload"])
        payload["categories"] = self.ensure_category_path(record["category_sk_path"])
        existing = self.find_by_sku(payload["sku"])
        if existing:
            pid = int(existing["id"])
            upd = {
                "regular_price": payload["regular_price"],
                "stock_status": payload["stock_status"],
                "meta_data": payload["meta_data"],
                "categories": payload["categories"],
            }
            res = self._req("PUT", f"products/{pid}", json=upd)
            self._remember_indexnow(res)
            return pid, "updated"
        created = self._req("POST", "products", json=payload)
        self._remember_indexnow(created)
        return int(created["id"]), "created"

    def _remember_indexnow(self, row: Any) -> None:
        try:
            u = indexnow_ping.url_from_wc_row(row)
            if u:
                if not hasattr(self, "indexnow_urls"):
                    self.indexnow_urls = []
                self.indexnow_urls.append(u)
        except Exception:  # noqa: BLE001
            pass


def build_crawl_categories(
    categories: List[Dict[str, Any]],
    *,
    only_category_id: Optional[int] = None,
) -> List[Tuple[int, Optional[int], str]]:
    by_id: Dict[int, Dict[str, Any]] = {}
    children: Dict[int, List[int]] = {}
    for c in categories:
        try:
            cid = int(c["id"])
            pid = int(c.get("parent_id") or 0)
        except Exception:
            continue
        by_id[cid] = c
        children.setdefault(pid, []).append(cid)

    if only_category_id is not None:
        c = by_id.get(only_category_id)
        if c:
            return [(only_category_id, int(c.get("parent_id") or 0), str(c.get("name") or ""))]
        return [(only_category_id, None, "")]

    out: List[Tuple[int, Optional[int], str]] = []
    for cid, c in by_id.items():
        lvl = int(c.get("level") or 0)
        cnt = int(c.get("product_count") or 0)
        if lvl == 3 and cnt != 0:
            out.append((cid, int(c.get("parent_id") or 0), str(c.get("name") or "")))
    for cid, c in by_id.items():
        lvl = int(c.get("level") or 0)
        if lvl == 2 and not children.get(cid):
            out.append((cid, int(c.get("parent_id") or 0), str(c.get("name") or "")))
    return out


def _resolve_credentials() -> Tuple[str, str]:
    user, pwd = supplier_login("4cars")
    if not user:
        user = (os.getenv("FOURCARS_EMAIL") or os.getenv("FOURCARS_USER") or "").strip()
    if not pwd:
        pwd = (os.getenv("FOURCARS_PASSWORD") or "").strip()
    return user, pwd


def run_import(args: argparse.Namespace) -> Dict[str, Any]:
    email, pwd = _resolve_credentials()
    client = FourCarsB2BClient(email, pwd, delay=args.delay)
    profile = client.login()
    LOG.info("Prihlásený do 4CARS B2B (role=%s)", profile.get("role"))

    manufacturers = client.get_manufacturers()
    categories = client.get_categories()
    crawl_cats = build_crawl_categories(categories, only_category_id=args.category_id)
    LOG.info(
        "Načítaných %d kategórií (%d na prechod) a %d výrobcov",
        len(categories),
        len(crawl_cats),
        len(manufacturers),
    )

    state = load_state(args.state)
    imported_ids: Dict[str, Any] = state.setdefault("imported_ids", {})

    wc: Optional[SmartGarazWC] = None
    if not args.dry_run:
        wc_url = os.getenv("WC_URL", "").strip()
        wc_key = os.getenv("WC_CONSUMER_KEY", "").strip()
        wc_sec = os.getenv("WC_CONSUMER_SECRET", "").strip()
        if not (wc_url and wc_key and wc_sec):
            raise RuntimeError("Chýbajú WC_URL / WC_CONSUMER_KEY / WC_CONSUMER_SECRET pre zápis do WooCommerce.")
        wc = SmartGarazWC(wc_url, wc_key, wc_sec)

    processed = 0
    created = 0
    updated = 0
    skipped = 0
    errors = 0
    seen_pids = set()
    samples: List[Dict[str, Any]] = []

    for cat_id, parent_id, cat_name in crawl_cats:
        if args.limit > 0 and processed >= args.limit:
            break
        page = 1
        while True:
            if args.limit > 0 and processed >= args.limit:
                break
            data = client.search_products(
                category=cat_id,
                page=page,
                limit=min(50, max(10, args.page_size)),
                in_stock=True if args.mode == "import" else None,
            )
            prods = data.get("products") or []
            if not prods:
                break
            for item in prods:
                if args.limit > 0 and processed >= args.limit:
                    break
                pid = str(item.get("id") or "").strip()
                if not pid or pid in seen_pids:
                    continue
                seen_pids.add(pid)
                if args.mode == "import" and pid in imported_ids and not args.reimport:
                    skipped += 1
                    continue

                full_item = item
                if args.mode == "import":
                    try:
                        det = client.get_product_by_id(pid)
                        if det:
                            full_item = {**item, **det}
                    except Exception as exc:
                        LOG.warning("Detail produktu %s zlyhal (%s), použijem listing", pid, exc)

                brand = manufacturers.get(int(full_item.get("manufacturer_id") or 0), "")
                rec = transform_product(
                    full_item,
                    brand=brand,
                    cat_id=cat_id,
                    parent_cat_id=parent_id,
                    cat_name=cat_name,
                    status=args.status,
                    preorder_until=args.preorder_until,
                )
                if not rec:
                    skipped += 1
                    continue

                processed += 1
                if args.dry_run:
                    if len(samples) < 10:
                        samples.append({k: v for k, v in rec.items() if k != "wc_payload"})
                else:
                    assert wc is not None
                    try:
                        wc_id, action = wc.upsert_product(rec)
                        if action == "created":
                            created += 1
                        else:
                            updated += 1
                        imported_ids[pid] = {
                            "wc_id": wc_id,
                            "sku": rec["sku"],
                            "updated_at": datetime.now(timezone.utc).isoformat(),
                        }
                        if processed % 10 == 0:
                            save_state_atomic(args.state, state)
                    except Exception as exc:
                        errors += 1
                        LOG.error("Chyba zápisu WC pre %s (%s): %s", rec["sku"], pid, exc)

            total_pages = int(data.get("totalPages") or 1)
            if page >= total_pages:
                break
            page += 1

    if not args.dry_run:
        save_state_atomic(args.state, state)

    indexnow_sent = 0
    if not args.dry_run and wc is not None:
        indexnow_sent = indexnow_ping.submit(getattr(wc, "indexnow_urls", []))

    summary = {
        "supplier": SUPPLIER_KEY,
        "indexnow_sent": indexnow_sent,
        "mode": args.mode,
        "dry_run": bool(args.dry_run),
        "preorder_until": args.preorder_until,
        "categories_total": len(categories),
        "manufacturers_total": len(manufacturers),
        "processed": processed,
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "errors": errors,
        "samples": samples if args.dry_run else [],
    }
    print("SG_RESULT " + json.dumps(summary, ensure_ascii=False))
    return summary


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Importný bot 4CARS (b2b.4cars.sk) → SMARTgaráž.sk")
    p.add_argument("--mode", choices=["import", "sync-stock"], default="import")
    p.add_argument("--limit", type=int, default=10, help="Max produktov (0 = bez limitu)")
    p.add_argument("--status", choices=["draft", "publish"], default="draft")
    p.add_argument("--dry-run", action="store_true", help="Bez zápisu do WooCommerce")
    p.add_argument("--reimport", action="store_true", help="Spracuj aj už importované ID")
    p.add_argument("--category-id", type=int, default=None, help="Len jedna 4CARS kategória")
    p.add_argument("--page-size", type=int, default=50)
    p.add_argument("--delay", type=float, default=0.35, help="Pauza medzi B2B API volaniami (s)")
    p.add_argument("--state", default=DEFAULT_STATE_PATH)
    p.add_argument(
        "--preorder-until",
        default=os.getenv("FOURCARS_PREORDER_UNTIL", DEFAULT_PREORDER_UNTIL),
        help="Dátum odoslania (YYYY-MM-DD); prázdne = bežné dodanie 2–3 dni",
    )
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    args = build_parser().parse_args(argv)
    run_import(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
