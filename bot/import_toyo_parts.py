#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
===============================================================================
Importný bot pre toyo-parts.pl → SMARTgaráž.sk (WooCommerce)
===============================================================================

Zdroj:
  - https://toyo-parts.pl/wp-json/wc/store/v1/products?per_page=100
  - Bez TecDocu (vlastné dáta a fotky z toyo-parts.pl).

Pravidlá (Samuel Lavrinčík):
  1. Ceny na toyo-parts.pl sú v PLN s DPH (Lavro s.r.o. nie je platca DPH,
     nepridáva sa žiadna ďalšia DPH):
       eur_nc = pln_with_vat / ecb_pln_eur_rate
       predajná = (eur_nc + 0,60) × 2,00  (100 % marža), nahor na ,90
     Kurz PLN/EUR sa sťahuje z ECB eurofxref-daily.xml (fallback 4,25).
  2. Dodanie: 7–14 dní (Sklad v EÚ, _sg_avail="eu", _delivery_text="7–14 dní").
  3. Stav produktu sa deteguje z atribútu „Stan“, názvu a popisu:
       - Nový diel („Nowy“) → BEZ upozornenia pre použité diely
       - Použitý diel („Używany“) → s presnou právnou formulkou pre použitý diel
       - Repasovaný diel („Regenerowany“) → označený ako Repasovaný diel
  4. Kategorizácia vždy do slovenskej taxonómie SMARTgaráž (bot/taxonomy.py),
     nikdy surové poľské kategórie ani Uncategorized.
  5. Dva režimy:
       --mode import      dávkový import skladových produktov s atomickým stavom
       --mode sync-stock  rýchla synchronizácia skladu (predané → outofstock)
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
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import requests

# Umožni priame spustenie python bot/import_toyo_parts.py aj import z balíka bot
_BOT_DIR = os.path.dirname(os.path.abspath(__file__))
if _BOT_DIR not in sys.path:
    sys.path.insert(0, _BOT_DIR)

import pricing  # noqa: E402
import shop_guard  # noqa: E402
import indexnow_ping  # noqa: E402
import pl_sk_translate  # noqa: E402
import taxonomy  # noqa: E402

LOG = logging.getLogger("import_toyo_parts")

TOYO_STORE_API = "https://toyo-parts.pl/wp-json/wc/store/v1/products"
ECB_DAILY_XML_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
DEFAULT_PLN_EUR_RATE = 4.25
DELIVERY_TEXT_SK = "7–14 dní"
DELIVERY_DAYS_VAL = "7-14"
SUPPLIER_KEY = "toyo-parts"
DEFAULT_STATE_PATH = os.path.join(_BOT_DIR, "data", "toyo_parts_state.json")

# Presná právna formulka od Samuela — vkladať VÝLUČNE k POUŽITÝM dielom (NIKDY k novým!)
USED_PART_LEGAL_NOTICE = (
    "Upozornenie — použitý diel: Ide o originálny použitý autodiel z demontáže vozidla. "
    "Stav a prípadné známky používania zodpovedajú fotografiám a popisu pri produkte. "
    "Predávajúci neposkytuje zmluvnú záruku a nezodpovedá za bežné opotrebenie ani za vady, "
    "ktoré mal diel v čase predaja a na ktoré bol kupujúci upozornený. Pri nákupe na firmu (IČO) "
    "sa diel predáva bez záruky (v stave „ako stojí a leží“). Pri nákupe spotrebiteľom je zákonná "
    "doba zodpovednosti za vady použitých vecí v súlade s § 619 Občianskeho zákonníka skrátená "
    "na 12 mesiacov; montáž odporúčame vykonať v odbornom servise."
)

USER_AGENT = "SmartGarazBot/1.0 (+https://smartgaraz.sk)"


# ---------------------------------------------------------------------------
# Pomocné textové funkcie
# ---------------------------------------------------------------------------
def _fold(text: str) -> str:
    """Odstráni diakritiku a znormalizuje na malé písmená."""
    s = unicodedata.normalize("NFKD", str(text or ""))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.replace("ł", "l").replace("Ł", "l")
    return re.sub(r"\s+", " ", s.lower()).strip()


def _strip_html(raw_html: str) -> str:
    if not raw_html:
        return ""
    text = re.sub(r"<br\s*/?>", "\n", raw_html, flags=re.IGNORECASE)
    text = re.sub(r"</(p|div|li|h[1-6]|tr)>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = text.replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def _attr_map(product: Dict[str, Any]) -> Dict[str, List[str]]:
    out: Dict[str, List[str]] = {}
    for attr in product.get("attributes") or []:
        if not isinstance(attr, dict):
            continue
        name = str(attr.get("name") or "").strip()
        if not name:
            continue
        terms = [
            html.unescape(str(t.get("name") or "")).strip()
            for t in (attr.get("terms") or [])
            if isinstance(t, dict) and str(t.get("name") or "").strip()
        ]
        if terms:
            out[_fold(name)] = terms
    return out


# ---------------------------------------------------------------------------
# Kurz ECB PLN / EUR
# ---------------------------------------------------------------------------
def fetch_ecb_pln_eur_rate(
    session: Optional[requests.Session] = None,
    timeout: float = 15.0,
    fallback: float = DEFAULT_PLN_EUR_RATE,
) -> Tuple[float, str]:
    """Načíta aktuálny referenčný kurz PLN/EUR z ECB eurofxref-daily.xml.

    Vráti (rate, source), napr. (4.4383, 'ecb:2026-12-18') alebo (4.25, 'fallback').
    """
    env_override = os.getenv("TOYO_PLN_EUR_RATE", "").strip()
    if env_override:
        try:
            val = float(env_override.replace(",", "."))
            if 3.0 <= val <= 6.0:
                return val, "env"
        except ValueError:
            LOG.warning("Neplatná hodnota TOYO_PLN_EUR_RATE=%r, ignorujem.", env_override)

    sess = session or requests.Session()
    try:
        resp = sess.get(
            ECB_DAILY_XML_URL,
            headers={"User-Agent": USER_AGENT},
            timeout=timeout,
        )
        resp.raise_for_status()
        root = ET.fromstring(resp.content)
        rate_date = ""
        for node in root.iter():
            tag = node.tag.rsplit("}", 1)[-1]
            if tag == "Cube":
                if node.attrib.get("time"):
                    rate_date = node.attrib["time"]
                if node.attrib.get("currency", "").upper() == "PLN":
                    raw_rate = node.attrib.get("rate", "")
                    val = float(raw_rate)
                    if 3.0 <= val <= 6.0:
                        src = f"ecb:{rate_date}" if rate_date else "ecb"
                        return val, src
    except Exception as exc:
        LOG.warning("ECB kurz PLN/EUR sa nepodarilo načítať (%s) — používam fallback %.4f", exc, fallback)
    return float(fallback), "fallback"


def parse_store_price_pln(product: Dict[str, Any]) -> Optional[float]:
    """Vytiahne cenu v PLN s DPH zo Store API objektu prices."""
    prices = product.get("prices")
    if not isinstance(prices, dict):
        return None
    raw = prices.get("price") or prices.get("regular_price")
    if raw in (None, ""):
        return None
    try:
        minor = int(prices.get("currency_minor_unit", 2))
        val = float(raw) / (10 ** minor)
        return round(val, 2) if val > 0 else None
    except (TypeError, ValueError):
        return None


def compute_toyo_pricing(
    pln_with_vat: float,
    pln_eur_rate: float,
    *,
    condition: str = "used",
) -> Tuple[float, pricing.PricingResult]:
    """Prepočíta PLN s DPH → EUR nákup s DPH a EUR predajnú cenu.

    Vzorec:
      eur_nc = pln_with_vat / pln_eur_rate
      nové diely (condition == "new"): (eur_nc + 0,60) × 1,50 (+50 %), nahor na ,90
      použité / repasované diely:      (eur_nc + 0,60) × 2,00 (+100 %), nahor na ,90
    """
    if pln_with_vat <= 0 or pln_eur_rate <= 0:
        raise ValueError(f"Neplatná cena/kurz: pln={pln_with_vat}, rate={pln_eur_rate}")
    eur_nc = float(pln_with_vat) / float(pln_eur_rate)
    res = pricing.calculate_retail(eur_nc, supplier=SUPPLIER_KEY, condition=condition)
    return round(eur_nc, 2), res


# ---------------------------------------------------------------------------
# Detekcia stavu produktu: Nový / Použitý / Repasovaný
# ---------------------------------------------------------------------------
def detect_condition(product: Dict[str, Any]) -> Tuple[str, str, str]:
    """Zistí skutočný stav produktu z atribútu „Stan“, názvu a popisu.

    Vráti trojicu (code, sk_label, source):
      - ('new', 'Nový diel', ...)
      - ('used', 'Použitý diel', ...)
      - ('refurbished', 'Repasovaný diel', ...)
    """
    attrs = _attr_map(product)
    stan_vals = attrs.get("stan") or []
    stan_blob = _fold(" ".join(stan_vals))
    if stan_blob:
        if any(k in stan_blob for k in ("regenerowan", "odnowion", "refurbished")):
            return "refurbished", "Repasovaný diel", "attr:Stan"
        if any(k in stan_blob for k in ("nowy", "nowa", "nowe", "fabrycznie", "new")):
            return "new", "Nový diel", "attr:Stan"
        if any(k in stan_blob for k in ("uzywan", "demontaz", "used")):
            return "used", "Použitý diel", "attr:Stan"

    title_folded = _fold(html.unescape(str(product.get("name") or "")))
    desc_folded = _fold(_strip_html(str(product.get("description") or "")))
    short_folded = _fold(_strip_html(str(product.get("short_description") or "")))
    combined = f"{title_folded} {short_folded} {desc_folded}"

    # Najprv explicitné regenerované
    if re.search(r"\b(regenerowan[yae]|po\s+regeneracji|repasovan[yae])\b", combined):
        return "refurbished", "Repasovaný diel", "text"

    # Explicitný NOVÝ diel (vyhneme sa falošným zhodám ako „nowy model / typ / rok“)
    new_patterns = (
        r"\bfabrycznie\s+now[yae]\b",
        r"\bstan\s*[:\-]?\s*now[yae]\b",
        r"\bnow[yae]\s+(?:oryginal|czesc|diel|produkt|komplet)\b",
        r"\boryginal\w*\s+now[yae]\b",
        r"\bnowy\s+nieuzywany\b",
        r"\bbrand\s+new\b",
    )
    if any(re.search(pat, combined) for pat in new_patterns):
        return "new", "Nový diel", "text"
    # Samostatné „nowy/nowa/nowe“ v názve (nie „nowy model/typ/rok“)
    if re.search(r"\bnow[yae]\b(?!\s+(?:model|typ|rok|generacj|lift|wz[oó]r))", title_folded):
        return "new", "Nový diel", "title"

    # Explicitný POUŽITÝ diel
    if re.search(r"\b(uzywan[yae]|z\s+demontazu|stan\s+jak\s+na\s+zdjeciach|uzywka|pouzit[yae])\b", combined):
        return "used", "Použitý diel", "text"

    # Konzervatívny fallback pre toyo-parts.pl (prevažne demontáž Toyota/Lexus)
    return "used", "Použitý diel", "default"


# ---------------------------------------------------------------------------
# Extrakcia OEM čísla a čistenie Allegro vaty
# ---------------------------------------------------------------------------
_INTERNAL_SKU_RE = re.compile(r"^OYT\d+[A-Z0-9]*$", re.IGNORECASE)
_OEM_TOKEN_RE = re.compile(r"\b[A-Z0-9]{2,6}(?:[-][A-Z0-9]{2,6}){1,3}\b|\b\d{5}[A-Z0-9]{4,8}\b")


def _clean_oem_token(tok: str) -> str:
    t = re.sub(r"[^A-Za-z0-9\-/]", "", (tok or "").strip()).upper()
    t = t.strip("-/")
    if len(t) < 5 or len(t) > 28:
        return ""
    if not any(ch.isdigit() for ch in t):
        return ""
    return t


def extract_oem_numbers(product: Dict[str, Any]) -> Tuple[str, List[str]]:
    """Vytiahne primárne OEM číslo a zoznam všetkých OEM kódov z atribútov a popisu.

    Ignoruje interné skladové kódy OYT... ako primárne OEM (tie ostávajú v _sg_supplier_art_no).
    """
    attrs = _attr_map(product)
    candidates: List[str] = []

    def add_candidate(raw_val: str) -> None:
        for part in re.split(r"[,;/\s]+", str(raw_val or "")):
            tok = _clean_oem_token(part)
            if not tok or _INTERNAL_SKU_RE.match(tok):
                continue
            if tok not in candidates:
                candidates.append(tok)

    # 1. Atribút „Numer katalogowy oryginału“ (najspoľahlivejší zdroj OE čísla)
    for k in ("numer katalogowy oryginalu", "numery katalogowe zamiennikow", "numer oe", "oem"):
        for val in attrs.get(k) or []:
            add_candidate(val)

    # 2. Atribút „Numer katalogowy części“ (ak to nie je interný OYT kód)
    for val in attrs.get("numer katalogowy czesci") or []:
        add_candidate(val)

    # 3. Popis produktu: hľadáme „NUMER CZĘŚCI: ...“, „NUMER OE: ...“, „NR CZĘŚCI: ...“
    plain_desc = _strip_html(str(product.get("description") or ""))
    for m in re.finditer(
        r"(?:NUMER\s+(?:CZ[EĘ][SŚ]CI|OE|KATALOGOWY|ORYGINA[ŁL]U)|NR\s+(?:CZ[EĘ][SŚ]CI|OE|KATALOGOWY)|OEM)\s*[:\-]?\s*([^\n]{3,80})",
        plain_desc,
        flags=re.IGNORECASE,
    ):
        line_val = m.group(1).strip()
        if re.match(r"^(KOLOR|ROK|STAN|ELEMENT|DO|UWAGA)\b", line_val, flags=re.IGNORECASE):
            continue
        add_candidate(line_val)

    # 4. Názov produktu (niekedy obsahuje priamo Toyota OEM kód ako 87130-42491)
    title_plain = html.unescape(str(product.get("name") or ""))
    for m in _OEM_TOKEN_RE.finditer(title_plain):
        tok = _clean_oem_token(m.group(0))
        if tok and not _INTERNAL_SKU_RE.match(tok) and not re.fullmatch(r"(19|20)\d{2}", tok):
            if tok not in candidates:
                candidates.append(tok)

    primary = candidates[0] if candidates else ""
    return primary, candidates


_ALLEGRO_NOISE_PATTERNS = (
    re.compile(r"^\s*witam[!.\s]*$", re.IGNORECASE),
    re.compile(r"dzi[sś]\s+w\s+naszej\s+ofercie", re.IGNORECASE),
    re.compile(r"do\s+sprzedania\s*:?", re.IGNORECASE),
    re.compile(r"zapraszamy\s+na\s+(?:nasze\s+)?pozosta[łl]e\s+aukcje", re.IGNORECASE),
    re.compile(r"element\s+w\s+stanie\s+jak\s+na\s+zdj[eę]ciach", re.IGNORECASE),
    re.compile(r"stan\s+jak\s+na\s+zdj[eę]ciach", re.IGNORECASE),
    re.compile(r"prosimy\s+o\s+dok[łl]adne\s+sprawdzenie", re.IGNORECASE),
    re.compile(r"w\s+razie\s+pyta[nń]\s+prosimy\s+o\s+kontakt", re.IGNORECASE),
    re.compile(r"toyo[\-\s]?parts\.pl", re.IGNORECASE),
    re.compile(r"allegro", re.IGNORECASE),
)


def extract_description_facts(raw_html: str) -> Dict[str, str]:
    """Vyčistí Allegro vatu a vytiahne štruktúrované fakty (vozidlo, rok, farba, poznámky)."""
    plain = _strip_html(raw_html)
    facts: Dict[str, str] = {}

    m_year = re.search(
        r"ROK\s+PRODUKCJI\s*[:\-]?\s*((?:19|20)\d{2}(?:\s*[-–/]\s*(?:19|20)\d{2})?)",
        plain,
        flags=re.IGNORECASE,
    )
    if m_year:
        facts["year"] = m_year.group(1).strip()

    m_color = re.search(r"KOLOR\s+NADWOZIA\s*[:\-]?\s*([^\n]{2,60})", plain, flags=re.IGNORECASE)
    if m_color:
        facts["color_pl"] = re.sub(r"\s+", " ", m_color.group(1)).strip()

    lines = [ln.strip() for ln in plain.splitlines() if ln.strip()]
    for idx, ln in enumerate(lines):
        if ln.upper() == "DO" and idx + 1 < len(lines):
            veh = lines[idx + 1].strip("•*- ")
            if veh and not re.match(r"^(ROK|ELEMENT|NUMER|KOLOR)\b", veh, flags=re.IGNORECASE):
                words = veh.split()
                dedup: List[str] = []
                seen_w = set()
                for w in words:
                    wl = w.lower()
                    if wl not in seen_w:
                        dedup.append(w)
                        seen_w.add(wl)
                facts["vehicle"] = " ".join(dedup)
            break

    cleaned_lines: List[str] = []
    for ln in lines:
        if any(pat.search(ln) for pat in _ALLEGRO_NOISE_PATTERNS):
            continue
        if re.search(r"(@|\+48|\btel\.?\s*\d{3})", ln, flags=re.IGNORECASE):
            continue
        cleaned_lines.append(ln)
    facts["cleaned_text"] = "\n".join(cleaned_lines)
    return facts


# ---------------------------------------------------------------------------
# Preklad PL → SK (autodielový slovník)
# ---------------------------------------------------------------------------
PL_TO_SK_PHRASES: List[Tuple[str, str]] = [
    ("lampka oświetlenia tablicy rejestracyjnej", "lampička osvetlenia ŠPZ"),
    ("lampka oswietlenia tablicy rejestracyjnej", "lampička osvetlenia ŠPZ"),
    ("oświetlenie tablicy rejestracyjnej", "osvetlenie ŠPZ"),
    ("oswietlenie tablicy rejestracyjnej", "osvetlenie ŠPZ"),
    ("krzyżak przegub łącznik kolumny kierowniczej", "kĺb / spojka stĺpika riadenia"),
    ("krzyzak przegub lacznik kolumny kierowniczej", "kĺb / spojka stĺpika riadenia"),
    ("łącznik kolumny kierowniczej", "spojka stĺpika riadenia"),
    ("lacznik kolumny kierowniczej", "spojka stĺpika riadenia"),
    ("kolumna kierownicza", "stĺpik riadenia"),
    ("przekładnia kierownicza maglownica", "hrebeňové riadenie (prevodka riadenia)"),
    ("przekladnia kierownicza maglownica", "hrebeňové riadenie (prevodka riadenia)"),
    ("przekładnia kierownicza", "prevodka riadenia"),
    ("przekladnia kierownicza", "prevodka riadenia"),
    ("nagrzewnica powietrza climatronic wentylator", "kúrenie / ventilátor Climatronic"),
    ("nagrzewnica powietrza", "kúrenie"),
    ("poduszka powietrzna airbag fotela fotelowa kierowcy lewa", "bočný airbag sedadla vodiča (ľavý)"),
    ("poduszka powietrzna airbag fotela fotelowa pasażera prawa", "bočný airbag sedadla spolujazdca (pravý)"),
    ("poduszka powietrzna airbag", "airbag"),
    ("poduszka powietrzna", "airbag"),
    ("kurtyna powietrzna", "hlavový airbag (záclona)"),
    ("czujnik położenia wałka rozrządu", "snímač polohy vačkového hriadeľa"),
    ("czujnik położenia wału korbowego", "snímač polohy kľukového hriadeľa"),
    ("czujnik spalania stukowego", "snímač klepania motora"),
    ("czujnik ciśnienia w kolektorze", "snímač tlaku v saní (MAP)"),
    ("czujnik ciśnienia spalin", "snímač tlaku výfukových plynov"),
    ("czujnik ciśnienia oleju", "snímač tlaku oleja"),
    ("czujnik temperatury płynu", "snímač teploty chladiacej kvapaliny"),
    ("czujnik temperatury zewnętrznej", "snímač vonkajšej teploty"),
    ("czujnik parkowania", "parkovací senzor"),
    ("czujnik uderzenia", "nárazový senzor"),
    ("czujnik pasa ruchu", "senzor udržiavania v pruhu"),
    ("czujnik deszczu", "dažďový senzor"),
    ("czujnik kąta skrętu", "snímač uhla natočenia volantu"),
    ("czujnik abs", "ABS senzor"),
    ("cewka zapłonowa", "zapaľovacia cievka"),
    ("cewki zapłonowe", "zapaľovacie cievky"),
    ("chłodnica wody", "chladič vody"),
    ("chłodnica oleju", "chladič oleja"),
    ("chłodnica spalin", "chladič výfukových plynov (EGR)"),
    ("chłodnica klimatyzacji", "kondenzátor klimatizácie"),
    ("wentylator chłodnicy", "ventilátor chladiča"),
    ("zbiorniczek wyrównawczy", "expanzná nádobka"),
    ("pompa wody", "vodná pumpa"),
    ("pompa paliwa", "palivové čerpadlo"),
    ("pompa wspomagania", "čerpadlo posilňovača riadenia"),
    ("pompa hamulcowa", "hlavný brzdový valec"),
    ("pompa abs", "ABS jednotka / čerpadlo"),
    ("zacisk hamulcowy", "brzdový strmeň"),
    ("tarcza hamulcowa", "brzdový kotúč"),
    ("klocki hamulcowe", "brzdové doštičky"),
    ("dźwignia hamulca ręcznego", "páka ručnej brzdy"),
    ("belka zawieszenia", "nápravnica"),
    ("belka przednia", "predná nápravnica / výstuha"),
    ("belka tylna", "zadná náprava / výstuha"),
    ("drążek stabilizatora", "tyč stabilizátora"),
    ("łącznik stabilizatora", "tyčka stabilizátora"),
    ("drążek kierowniczy", "riadiaca tyč"),
    ("końcówka drążka", "čap riadenia"),
    ("wahacz dolny", "spodné rameno nápravy"),
    ("wahacz górny", "horné rameno nápravy"),
    ("piasta koła", "náboj kolesa"),
    ("łożysko koła", "ložisko kolesa"),
    ("zwrotnica koła", "tehlica kolesa"),
    ("półoś napędowa", "poloos"),
    ("skrzynia biegów", "prevodovka"),
    ("docisk sprzęgła", "prítlačný tanier spojky"),
    ("koło zamachowe", "zotrvačník"),
    ("koło dwumasowe", "dvojhmotný zotrvačník"),
    ("kolektor ssący", "sacie potrubie"),
    ("kolektor wydechowy", "výfukové potrubie"),
    ("przepustnica", "škrtiaca klapka"),
    ("zawór egr", "EGR ventil"),
    ("turbosprężarka", "turbodúchadlo"),
    ("filtr cząstek stałych", "DPF filter"),
    ("sonda lambda", "lambda sonda"),
    ("tłumik końcowy", "koncový tlmič výfuku"),
    ("sterownik silnika", "riadiaca jednotka motora (ECU)"),
    ("komputer silnika", "riadiaca jednotka motora (ECU)"),
    ("moduł komfortu", "komfortná riadiaca jednotka"),
    ("skrzynka bezpieczników", "poistková skrinka"),
    ("wiązka elektryczna", "elektrický zväzok"),
    ("stacyjka", "spínacia skrinka"),
    ("zamek drzwi", "zámok dverí"),
    ("klamka zewnętrzna", "vonkajšia kľučka"),
    ("klamka wewnętrzna", "vnútorná kľučka"),
    ("podnośnik szyby", "sťahovač okna"),
    ("silniczek szyby", "motorček sťahovania okna"),
    ("lusterko zewnętrzne", "vonkajšie spätné zrkadlo"),
    ("lusterko wewnętrzne", "vnútorné spätné zrkadlo"),
    ("lusterko wsteczne", "spätné zrkadlo"),
    ("reflektor przedni", "predný svetlomet"),
    ("lampa przednia", "predný svetlomet"),
    ("lampa tylna", "zadné svetlo"),
    ("światło stop", "brzdové svetlo"),
    ("halogeny przeciwmgielne", "hmlové svetlá"),
    ("atrapa chłodnicy", "mriežka chladiča"),
    ("zderzak przedni", "predný nárazník"),
    ("zderzak tylny", "zadný nárazník"),
    ("błotnik przedni", "predný blatník"),
    ("błotnik tylny", "zadný blatník"),
    ("maska silnika", "predná kapota"),
    ("klapa bagażnika", "piate dvere / veko kufra"),
    ("deska rozdzielcza", "palubná doska"),
    ("konsola środkowa", "stredová konzola"),
    ("boczek drzwi", "tapacír dverí"),
    ("boczek bagażnika", "obloženie batožinového priestoru"),
    ("pas bezpieczeństwa", "bezpečnostný pás"),
    ("siłownik klapy", "plynová vzpera kufra"),
    ("ramię wycieraczki", "ramienko stierača"),
    ("mechanizm wycieraczek", "mechanizmus stieračov"),
    ("silniczek wycieraczek", "motorček stieračov"),
    ("wygłuszenie maski", "odhlučnenie kapoty"),
    ("osłona silnika", "kryt motora"),
    ("nadkole przednie", "predný podblatník"),
    ("nadkole tylne", "zadný podblatník"),
    ("szyba przednia", "čelné sklo"),
    ("szyba tylna", "zadné sklo"),
    ("szyba boczna", "bočné sklo"),
    ("blok silnika", "blok motora"),
    ("głowica silnika", "hlava valcov"),
    ("miska olejowa", "olejová vaňa"),
    ("poduszka silnika", "silentblok / uloženie motora"),
    ("poduszka skrzyni", "uloženie prevodovky"),
    ("listwa wtryskowa", "vstrekovacia lišta"),
    ("wtryskiwacz", "vstrekovač"),
    ("rozrusznik", "štartér"),
    ("alternator", "alternátor"),
    ("sprężarka klimatyzacji", "kompresor klimatizácie"),
    ("kompresor klimatyzacji", "kompresor klimatizácie"),
    ("przewód klimatyzacji", "hadica / trubka klimatizácie"),
    ("bagnet oleju", "mierka oleja"),
    ("korek wlewu", "viečko plnenia"),
    ("akumulator", "autobatéria"),
]

PL_TO_SK_WORDS: Dict[str, str] = {
    "hybryda": "Hybrid",
    "kompletna": "kompletná",
    "kompletny": "kompletný",
    "kompletne": "kompletné",
    "komplet": "komplet",
    "lewa": "ľavá",
    "lewy": "ľavý",
    "lewe": "ľavé",
    "prawa": "pravá",
    "prawy": "pravý",
    "prawe": "pravé",
    "przód": "predný",
    "przod": "predný",
    "przedni": "predný",
    "przednia": "predná",
    "przednie": "predné",
    "tył": "zadný",
    "tyl": "zadný",
    "tylny": "zadný",
    "tylna": "zadná",
    "tylne": "zadné",
    "górny": "horný",
    "gorny": "horný",
    "górna": "horná",
    "gorna": "horná",
    "dolny": "spodný",
    "dolna": "spodná",
    "środkowy": "stredný",
    "srodkowy": "stredný",
    "kierowcy": "vodiča",
    "pasażera": "spolujazdca",
    "pasazera": "spolujazdca",
    "fotela": "sedadla",
    "fotelowa": "sedadlová",
    "drzwi": "dvere",
    "błotnik": "blatník",
    "blotnik": "blatník",
    "zderzak": "nárazník",
    "maska": "kapota",
    "klapa": "veko kufra",
    "dach": "strecha",
    "szyba": "sklo",
    "lusterko": "zrkadlo",
    "lampa": "svetlo",
    "lampka": "lampička",
    "reflektor": "svetlomet",
    "kierunkowskaz": "smerovka",
    "zamek": "zámok",
    "klamka": "kľučka",
    "podnośnik": "sťahovač",
    "podnosnik": "sťahovač",
    "siłownik": "vzpera",
    "silownik": "vzpera",
    "amortyzator": "tlmič",
    "sprężyna": "pružina",
    "sprezyna": "pružina",
    "wahacz": "rameno nápravy",
    "zwrotnica": "tehlica",
    "piasta": "náboj",
    "łożysko": "ložisko",
    "lozysko": "ložisko",
    "półoś": "poloos",
    "polos": "poloos",
    "przegub": "kĺb",
    "krzyżak": "kĺb",
    "krzyzak": "kĺb",
    "łącznik": "spojka",
    "lacznik": "spojka",
    "maglownica": "hrebeňové riadenie",
    "nagrzewnica": "kúrenie",
    "dmuchawa": "ventilátor kúrenia",
    "wentylator": "ventilátor",
    "chłodnica": "chladič",
    "chlodnica": "chladič",
    "termostat": "termostat",
    "wąż": "hadica",
    "waz": "hadica",
    "przewód": "hadica",
    "przewod": "hadica",
    "czujnik": "senzor",
    "sterownik": "riadiaca jednotka",
    "moduł": "modul",
    "modul": "modul",
    "przekaźnik": "relé",
    "przekaznik": "relé",
    "bezpiecznik": "poistka",
    "wiązka": "zväzok",
    "wiazka": "zväzok",
    "przełącznik": "prepínač",
    "przelacznik": "prepínač",
    "panel": "panel",
    "wyświetlacz": "displej",
    "wyswietlacz": "displej",
    "licznik": "prístrojový panel",
    "zegary": "prístrojový panel",
    "kierownica": "volant",
    "fotel": "sedadlo",
    "kanapa": "zadná lavica",
    "podłokietnik": "lakťová opierka",
    "podlokietnik": "lakťová opierka",
    "schowek": "odkladacia schránka",
    "dywanik": "koberček",
    "roleta": "roleta",
    "półka": "plato",
    "polka": "plato",
    "felga": "disk kolesa",
    "koło": "koleso",
    "kolo": "koleso",
    "emblemat": "znak",
    "znaczek": "znak",
    "atrapa": "mriežka",
    "kratka": "mriežka",
    "zaślepka": "záslepka",
    "zaslepka": "záslepka",
    "osłona": "kryt",
    "oslona": "kryt",
    "uchwyt": "držiak",
    "wspornik": "držiak",
    "mocowanie": "držiak",
    "belka": "výstuha",
    "absorber": "absorbér nárazu",
    "nadkole": "podblatník",
    "antena": "anténa",
    "głośnik": "reproduktor",
    "glosnik": "reproduktor",
    "radio": "autorádio",
    "kamera": "kamera",
    "silnik": "motor",
    "silniczek": "motorček",
    "pompa": "čerpadlo",
    "zbiornik": "nádrž",
    "zbiorniczek": "nádržka",
    "bagnet": "mierka oleja",
    "wygłuszenie": "odhlučnenie",
    "wygluszenie": "odhlučnenie",
    "nowy": "nový",
    "nowa": "nová",
    "nowe": "nové",
    "używany": "použitý",
    "uzywana": "použitá",
    "używane": "použité",
    "oryginał": "originál",
    "oryginal": "originál",
}

_PRESERVE_UPPER = {
    "RAV4", "C-HR", "CHR", "ABS", "ESP", "EGR", "DPF", "FAP", "LED", "ECU",
    "ŠPZ", "OEM", "OE", "SUV", "4X4", "AWD", "4WD", "VVTI", "VVT-I", "D-4D",
    "D4D", "HSD", "PHEV", "EV", "AC", "DC", "USB", "ISOFIX", "UX", "NX", "RX",
    "IS", "ES", "GS", "LS", "CT", "LC", "LX", "GX", "GT86", "GR86", "MR2",
    "E21", "E210", "E15", "E18", "XA50", "XA40", "XA30", "XP13", "XP21",
    "T25", "T27", "II", "III", "IV", "V", "VI", "VII", "MAP", "MAF", "TPMS",
    "SRS", "CAN", "LIN", "CVT", "ATF",
}


def translate_pl_to_sk(title_pl: str) -> str:
    """Preloží poľský názov dielu z toyo-parts.pl do čistej slovenčiny."""
    return pl_sk_translate.translate_pl_to_sk(title_pl)

# ---------------------------------------------------------------------------
# Presná kategorizácia do slovenskej taxonómie SMARTgaráž (bot/taxonomy.py)
# ---------------------------------------------------------------------------
PL_CATEGORY_TO_SG_PATH: Dict[str, List[str]] = {
    "lampki tablicy rejestracyjnej": ["Náhradné diely", "Karoséria & svetlá", "Svetlomety & svetlá"],
    "reflektory": ["Náhradné diely", "Karoséria & svetlá", "Svetlomety & svetlá"],
    "lampy przednie": ["Náhradné diely", "Karoséria & svetlá", "Svetlomety & svetlá"],
    "lampy tylne": ["Náhradné diely", "Karoséria & svetlá", "Svetlomety & svetlá"],
    "kierunkowskazy": ["Náhradné diely", "Karoséria & svetlá", "Svetlomety & svetlá"],
    "oświetlenie": ["Náhradné diely", "Karoséria & svetlá", "Svetlomety & svetlá"],
    "oswietlenie": ["Náhradné diely", "Karoséria & svetlá", "Svetlomety & svetlá"],
    "halogeny": ["Náhradné diely", "Karoséria & svetlá", "Svetlomety & svetlá"],
    "światła stop": ["Náhradné diely", "Karoséria & svetlá", "Svetlomety & svetlá"],
    "przekładnie kierownicze": ["Náhradné diely", "Riadenie", "Hrebene riadenia"],
    "przekladnie kierownicze": ["Náhradné diely", "Riadenie", "Hrebene riadenia"],
    "maglownice": ["Náhradné diely", "Riadenie", "Hrebene riadenia"],
    "kolumny kierownicze": ["Náhradné diely", "Riadenie", "Riadiace tyče & čapy"],
    "drążki kierownicze": ["Náhradné diely", "Riadenie", "Riadiace tyče & čapy"],
    "drazki kierownicze": ["Náhradné diely", "Riadenie", "Riadiace tyče & čapy"],
    "pompy wspomagania": ["Náhradné diely", "Riadenie", "Čerpadlá posilňovača"],
    "układ kierowniczy": ["Náhradné diely", "Riadenie"],
    "uklad kierowniczy": ["Náhradné diely", "Riadenie"],
    "nagrzewnice": ["Náhradné diely", "Chladenie & kúrenie", "Kúrenie & výparníky"],
    "dmuchawy": ["Náhradné diely", "Chladenie & kúrenie", "Kúrenie & výparníky"],
    "chłodnice": ["Náhradné diely", "Chladenie & kúrenie", "Chladiče motora"],
    "chlodnice": ["Náhradné diely", "Chladenie & kúrenie", "Chladiče motora"],
    "chłodnice wody": ["Náhradné diely", "Chladenie & kúrenie", "Chladiče motora"],
    "chlodnice wody": ["Náhradné diely", "Chladenie & kúrenie", "Chladiče motora"],
    "chłodnice oleju": ["Náhradné diely", "Chladenie & kúrenie", "Chladiče motora"],
    "chlodnice oleju": ["Náhradné diely", "Chladenie & kúrenie", "Chladiče motora"],
    "chłodnice spalin": ["Náhradné diely", "Motor & sanie", "EGR / škrtiaca klapka"],
    "chlodnice spalin": ["Náhradné diely", "Motor & sanie", "EGR / škrtiaca klapka"],
    "wentylatory": ["Náhradné diely", "Chladenie & kúrenie", "Ventilátory & spojky"],
    "termostaty": ["Náhradné diely", "Chladenie & kúrenie", "Termostaty"],
    "zbiorniczki wyrównawcze": ["Náhradné diely", "Chladenie & kúrenie", "Expanzné nádoby"],
    "klimatyzacja": ["Náhradné diely", "Chladenie & kúrenie", "Diely klimatizácie"],
    "sprężarki klimatyzacji": ["Náhradné diely", "Chladenie & kúrenie", "Diely klimatizácie"],
    "przewody klimatyzacji": ["Náhradné diely", "Chladenie & kúrenie", "Diely klimatizácie"],
    "poduszki powietrzne": ["Náhradné diely", "Karoséria & svetlá", "Interiér & obloženie"],
    "deski rozdzielcze, konsole": ["Náhradné diely", "Karoséria & svetlá", "Interiér & obloženie"],
    "boczki bagażnika": ["Náhradné diely", "Karoséria & svetlá", "Interiér & obloženie"],
    "boczki drzwi": ["Náhradné diely", "Karoséria & svetlá", "Interiér & obloženie"],
    "fotele": ["Náhradné diely", "Karoséria & svetlá", "Interiér & obloženie"],
    "pasy bezpieczeństwa": ["Náhradné diely", "Karoséria & svetlá", "Interiér & obloženie"],
    "wyposażenie wnętrza": ["Náhradné diely", "Karoséria & svetlá", "Interiér & obloženie"],
    "wygłuszenia": ["Náhradné diely", "Karoséria & svetlá", "Odhlučnenie"],
    "błotniki": ["Náhradné diely", "Karoséria & svetlá", "Blatníky & mriežky"],
    "blotniki": ["Náhradné diely", "Karoséria & svetlá", "Blatníky & mriežky"],
    "atrapy chłodnicy": ["Náhradné diely", "Karoséria & svetlá", "Blatníky & mriežky"],
    "atrapy, zaślepki": ["Náhradné diely", "Karoséria & svetlá", "Blatníky & mriežky"],
    "nadkola": ["Náhradné diely", "Karoséria & svetlá", "Blatníky & mriežky"],
    "zderzaki": ["Náhradné diely", "Karoséria & svetlá", "Nárazníky & držiaky"],
    "absorbery": ["Náhradné diely", "Karoséria & svetlá", "Nárazníky & držiaky"],
    "belki": ["Náhradné diely", "Karoséria & svetlá", "Nárazníky & držiaky"],
    "belki przednie": ["Náhradné diely", "Karoséria & svetlá", "Nárazníky & držiaky"],
    "belki tylne": ["Náhradné diely", "Karoséria & svetlá", "Nárazníky & držiaky"],
    "lusterka": ["Náhradné diely", "Karoséria & svetlá", "Spätné zrkadlá"],
    "wycieraczki": ["Náhradné diely", "Karoséria & svetlá", "Stierače"],
    "szyby": ["Náhradné diely", "Karoséria & svetlá", "Autosklá"],
    "podnośniki szyb": ["Náhradné diely", "Karoséria & svetlá", "Sťahovače okien"],
    "siłowniki klapy": ["Náhradné diely", "Karoséria & svetlá", "Plynové vzpery"],
    "zamki": ["Náhradné diely", "Karoséria & svetlá", "Zámky & kľúče"],
    "klamki": ["Náhradné diely", "Karoséria & svetlá", "Zámky & kľúče"],
    "drzwi": ["Náhradné diely", "Karoséria & svetlá"],
    "dachy": ["Náhradné diely", "Karoséria & svetlá"],
    "maski": ["Náhradné diely", "Karoséria & svetlá"],
    "klapy bagażnika": ["Náhradné diely", "Karoséria & svetlá"],
    "emblematy": ["Náhradné diely", "Karoséria & svetlá"],
    "części karoserii": ["Náhradné diely", "Karoséria & svetlá"],
    "czesci karoserii": ["Náhradné diely", "Karoséria & svetlá"],
    "amortyzatory": ["Náhradné diely", "Náprava & podvozok", "Tlmiče & pružiny"],
    "amortyzatory i elementy": ["Náhradné diely", "Náprava & podvozok", "Tlmiče & pružiny"],
    "sprężyny": ["Náhradné diely", "Náprava & podvozok", "Tlmiče & pružiny"],
    "wahacze": ["Náhradné diely", "Náprava & podvozok", "Ramena & čapy"],
    "belki zawieszenia": ["Náhradné diely", "Náprava & podvozok", "Ramena & čapy"],
    "drążki stabilizatora": ["Náhradné diely", "Náprava & podvozok", "Stabilizátory"],
    "drazki stabilizatora": ["Náhradné diely", "Náprava & podvozok", "Stabilizátory"],
    "łączniki stabilizatora": ["Náhradné diely", "Náprava & podvozok", "Stabilizátory"],
    "łożyska": ["Náhradné diely", "Náprava & podvozok", "Ložiská kolies"],
    "piasty": ["Náhradné diely", "Náprava & podvozok", "Ložiská kolies"],
    "zwrotnice": ["Náhradné diely", "Náprava & podvozok", "Ramena & čapy"],
    "zawieszenie": ["Náhradné diely", "Náprava & podvozok"],
    "zaciski hamulcowe": ["Náhradné diely", "Brzdy", "Brzdové strmene"],
    "tarcze hamulcowe": ["Náhradné diely", "Brzdy", "Brzdové kotúče"],
    "klocki hamulcowe": ["Náhradné diely", "Brzdy", "Brzdové doštičky"],
    "pompy hamulcowe": ["Náhradné diely", "Brzdy", "Brzdové hadice & valčeky"],
    "przewody hamulcowe": ["Náhradné diely", "Brzdy", "Brzdové hadice & valčeky"],
    "dźwignie hamulca ręcznego": ["Náhradné diely", "Brzdy", "Ručná brzda & laná"],
    "dzwignie hamulca recznego": ["Náhradné diely", "Brzdy", "Ručná brzda & laná"],
    "czujniki abs": ["Náhradné diely", "Brzdy", "ABS senzory & čidlá"],
    "układ hamulcowy": ["Náhradné diely", "Brzdy"],
    "blok silnika": ["Náhradné diely", "Motor & sanie"],
    "bagnety": ["Náhradné diely", "Motor & sanie", "Oleové pumpy & vypúšťacie skrutky"],
    "miski olejowe": ["Náhradné diely", "Motor & sanie", "Oleové pumpy & vypúšťacie skrutky"],
    "elementy napędu paska osprzętu": ["Náhradné diely", "Motor & sanie", "Klinové remene"],
    "rozrząd": ["Náhradné diely", "Motor & sanie", "Rozvody & remene"],
    "turbosprężarki": ["Náhradné diely", "Motor & sanie", "Turbá & sanie"],
    "kolektory ssące": ["Náhradné diely", "Motor & sanie", "Turbá & sanie"],
    "przepustnice": ["Náhradné diely", "Motor & sanie", "EGR / škrtiaca klapka"],
    "zawory egr": ["Náhradné diely", "Motor & sanie", "EGR / škrtiaca klapka"],
    "pompy paliwa": ["Náhradné diely", "Motor & sanie", "Palivové čerpadlá & vstreky"],
    "wtryskiwacze": ["Náhradné diely", "Motor & sanie", "Palivové čerpadlá & vstreky"],
    "poduszki silnika": ["Náhradné diely", "Motor & sanie", "Uloženie motora"],
    "pompy wody": ["Náhradné diely", "Motor & sanie", "Vodné pumpy"],
    "uszczelki": ["Náhradné diely", "Motor & sanie", "Tesnenia motora & sania"],
    "dociski sprzęgła": ["Náhradné diely", "Spojka & prevodovka", "Prítlačné taniere & kotúče"],
    "dociski sprzegla": ["Náhradné diely", "Spojka & prevodovka", "Prítlačné taniere & kotúče"],
    "sprzęgła": ["Náhradné diely", "Spojka & prevodovka", "Spojkové sady"],
    "koła zamachowe": ["Náhradné diely", "Spojka & prevodovka", "Zotrvačníky"],
    "półosie": ["Náhradné diely", "Spojka & prevodovka", "Poloosi & kĺby"],
    "przeguby": ["Náhradné diely", "Spojka & prevodovka", "Poloosi & kĺby"],
    "skrzynie biegów": ["Náhradné diely", "Spojka & prevodovka"],
    "katalizatory": ["Náhradné diely", "Výfuk & DPF diely", "Katalyzátory"],
    "filtry dpf": ["Náhradné diely", "Výfuk & DPF diely", "DPF / FAP filtre"],
    "sondy lambda": ["Náhradné diely", "Výfuk & DPF diely", "Lambda sondy"],
    "tłumiki": ["Náhradné diely", "Výfuk & DPF diely", "Tlmiče výfuku"],
    "układ wydechowy": ["Náhradné diely", "Výfuk & DPF diely"],
    "cewki zapłonowe": ["Náhradné diely", "Elektro & senzory", "Zapaľovacie cievky"],
    "cewki zaplonowe": ["Náhradné diely", "Elektro & senzory", "Zapaľovacie cievky"],
    "alternatory": ["Náhradné diely", "Elektro & senzory", "Štartéry & alternátory"],
    "alternatory kompletne": ["Náhradné diely", "Elektro & senzory", "Štartéry & alternátory"],
    "rozruszniki": ["Náhradné diely", "Elektro & senzory", "Štartéry & alternátory"],
    "akumulatory": ["Náhradné diely", "Elektro & senzory", "Autobatérie"],
    "bezpieczniki": ["Náhradné diely", "Elektro & senzory", "Relé & poistky"],
    "przekaźniki": ["Náhradné diely", "Elektro & senzory", "Relé & poistky"],
    "centralne zamki": ["Náhradné diely", "Elektro & senzory", "Imobilizéry & centrálne zamykanie"],
    "stacyjki": ["Náhradné diely", "Elektro & senzory", "Štartovanie bez kľúča & spínacie skrinky"],
    "sterowniki": ["Náhradné diely", "Elektro & senzory", "Riadiace jednotky"],
    "moduły": ["Náhradné diely", "Elektro & senzory", "Riadiace jednotky"],
    "wiązki": ["Náhradné diely", "Elektro & senzory", "Káble & konektory"],
    "czujniki położenia wałka rozrządu": ["Náhradné diely", "Elektro & senzory", "ABS / otáčkové senzory"],
    "czujniki położenia wału korbowego": ["Náhradné diely", "Elektro & senzory", "ABS / otáčkové senzory"],
    "czujniki prędkości": ["Náhradné diely", "Elektro & senzory", "ABS / otáčkové senzory"],
    "czujniki esp": ["Náhradné diely", "Elektro & senzory", "ABS / otáčkové senzory"],
    "czujniki ciśnienia w kolektorze (map)": ["Náhradné diely", "Elektro & senzory", "Teplotné & tlakové čidlá"],
    "czujniki ciśnienia spalin": ["Náhradné diely", "Elektro & senzory", "Teplotné & tlakové čidlá"],
    "czujniki ciśnienia oleju": ["Náhradné diely", "Elektro & senzory", "Teplotné & tlakové čidlá"],
    "czujniki temperatury płynu": ["Náhradné diely", "Elektro & senzory", "Teplotné & tlakové čidlá"],
    "czujniki temperatury zewnętrznej": ["Náhradné diely", "Elektro & senzory", "Teplotné & tlakové čidlá"],
    "czujniki spalania stukowego": ["Náhradné diely", "Elektro & senzory", "Teplotné & tlakové čidlá"],
    "czujniki uderzenia": ["Náhradné diely", "Elektro & senzory", "Teplotné & tlakové čidlá"],
    "czujniki deszczu": ["Náhradné diely", "Elektro & senzory", "Teplotné & tlakové čidlá"],
    "czujniki drzwi": ["Náhradné diely", "Elektro & senzory", "Teplotné & tlakové čidlá"],
    "czujniki kąta skrętu": ["Náhradné diely", "Elektro & senzory", "ABS / otáčkové senzory"],
    "czujniki": ["Náhradné diely", "Elektro & senzory", "Teplotné & tlakové čidlá"],
    "czujniki parkowania": ["Autoelektronika & príslušenstvo", "Parkovacie senzory"],
    "czujniki pasa ruchu": ["Autoelektronika & príslušenstvo", "Asistenčné systémy"],
    "kamery": ["Autoelektronika & príslušenstvo", "Parkovacie kamery"],
    "car audio": ["Autoelektronika & príslušenstvo", "Audio & multimédiá"],
    "anteny": ["Autoelektronika & príslušenstvo", "Audio & multimédiá"],
    "elektronika samochodowa": ["Náhradné diely", "Elektro & senzory"],
    "filtry powietrza": ["Náhradné diely", "Filtre", "Vzduchové filtre"],
    "filtry oleju": ["Náhradné diely", "Filtre", "Olejové filtre"],
    "filtry paliwa": ["Náhradné diely", "Filtre", "Palivové filtre"],
    "filtry kabinowe": ["Náhradné diely", "Filtre", "Kabínové filtre"],
    "felgi": ["Náradie & Vybavenie", "Pneumatiky & disky – náradie"],
}

_PL_CAT_FOLDED: Dict[str, List[str]] = {_fold(k): v for k, v in PL_CATEGORY_TO_SG_PATH.items()}

_TITLE_KEYWORD_TO_SG: List[Tuple[Tuple[str, ...], List[str]]] = [
    (("maglownic", "przekladnia kierownicz", "hrebenove riadenie", "prevodka riadenia"), ["Náhradné diely", "Riadenie", "Hrebene riadenia"]),
    (("kolumn", "stlpik riadenia", "drazek kierownicz", "riadiaca tyc"), ["Náhradné diely", "Riadenie", "Riadiace tyče & čapy"]),
    (("pompa wspomagan", "cerpadlo posilnovac"), ["Náhradné diely", "Riadenie", "Čerpadlá posilňovača"]),
    (("nagrzewnic", "dmuchaw", "kurenie", "ventilator kurenia"), ["Náhradné diely", "Chladenie & kúrenie", "Kúrenie & výparníky"]),
    (("chlodnic", "chladic"), ["Náhradné diely", "Chladenie & kúrenie", "Chladiče motora"]),
    (("wentylator", "ventilator"), ["Náhradné diely", "Chladenie & kúrenie", "Ventilátory & spojky"]),
    (("termostat",), ["Náhradné diely", "Chladenie & kúrenie", "Termostaty"]),
    (("zbiornicz", "expanzn"), ["Náhradné diely", "Chladenie & kúrenie", "Expanzné nádoby"]),
    (("klimatyzac", "klimatizac"), ["Náhradné diely", "Chladenie & kúrenie", "Diely klimatizácie"]),
    (("lampk", "reflektor", "lampa ", "svetlomet", "osvetlenia spz", "kierunkowskaz", "halogen"), ["Náhradné diely", "Karoséria & svetlá", "Svetlomety & svetlá"]),
    (("airbag", "poduszka powietrzn", "kurtyna", "deska rozdzielcz", "konsola", "fotel", "boczek", "pas bezpieczen"), ["Náhradné diely", "Karoséria & svetlá", "Interiér & obloženie"]),
    (("zderzak", "naraznik", "absorber"), ["Náhradné diely", "Karoséria & svetlá", "Nárazníky & držiaky"]),
    (("blotnik", "blatnik", "atrapa", "mriezka", "nadkole", "podblatnik"), ["Náhradné diely", "Karoséria & svetlá", "Blatníky & mriežky"]),
    (("lusterk", "zrkadl"), ["Náhradné diely", "Karoséria & svetlá", "Spätné zrkadlá"]),
    (("wycieracz", "stierac"), ["Náhradné diely", "Karoséria & svetlá", "Stierače"]),
    (("szyb", "sklo"), ["Náhradné diely", "Karoséria & svetlá", "Autosklá"]),
    (("podnosnik szyb", "stahovac okn"), ["Náhradné diely", "Karoséria & svetlá", "Sťahovače okien"]),
    (("silownik klap", "plynova vzpera"), ["Náhradné diely", "Karoséria & svetlá", "Plynové vzpery"]),
    (("zamek", "zamok", "klamk", "klucka"), ["Náhradné diely", "Karoséria & svetlá", "Zámky & kľúče"]),
    (("wygluszen", "odhlucnen"), ["Náhradné diely", "Karoséria & svetlá", "Odhlučnenie"]),
    (("amortyzat", "tlmic", "sprezyna", "pruzina"), ["Náhradné diely", "Náprava & podvozok", "Tlmiče & pružiny"]),
    (("wahacz", "rameno naprav", "zwrotnic", "tehlica", "belka zawieszen"), ["Náhradné diely", "Náprava & podvozok", "Ramena & čapy"]),
    (("stabilizator",), ["Náhradné diely", "Náprava & podvozok", "Stabilizátory"]),
    (("lozysk", "piasta", "naboj"), ["Náhradné diely", "Náprava & podvozok", "Ložiská kolies"]),
    (("zacisk hamulc", "brzdovy strmen"), ["Náhradné diely", "Brzdy", "Brzdové strmene"]),
    (("tarcza hamulc", "brzdovy kotuc"), ["Náhradné diely", "Brzdy", "Brzdové kotúče"]),
    (("klocki hamulc", "brzdove dostick"), ["Náhradné diely", "Brzdy", "Brzdové doštičky"]),
    (("hamulca reczn", "rucnej brzdy"), ["Náhradné diely", "Brzdy", "Ručná brzda & laná"]),
    (("czujnik abs", "abs senzor"), ["Náhradné diely", "Brzdy", "ABS senzory & čidlá"]),
    (("cewka zaplon", "zapalovacia cievk"), ["Náhradné diely", "Elektro & senzory", "Zapaľovacie cievky"]),
    (("alternator", "rozrusznik", "starter"), ["Náhradné diely", "Elektro & senzory", "Štartéry & alternátory"]),
    (("sterownik", "komputer silnika", "modul ", "riadiaca jednotka"), ["Náhradné diely", "Elektro & senzory", "Riadiace jednotky"]),
    (("bezpiecznik", "przekaznik", "poistk", "rele"), ["Náhradné diely", "Elektro & senzory", "Relé & poistky"]),
    (("wiazka", "zvazok", "konektor"), ["Náhradné diely", "Elektro & senzory", "Káble & konektory"]),
    (("czujnik parkowan", "parkovaci senzor"), ["Autoelektronika & príslušenstvo", "Parkovacie senzory"]),
    (("kamera",), ["Autoelektronika & príslušenstvo", "Parkovacie kamery"]),
    (("czujnik", "senzor", "snimac"), ["Náhradné diely", "Elektro & senzory", "Teplotné & tlakové čidlá"]),
    (("przepustnic", "skrtiaca klapka", "egr"), ["Náhradné diely", "Motor & sanie", "EGR / škrtiaca klapka"]),
    (("turbo", "kolektor ssac", "sacie potrubie"), ["Náhradné diely", "Motor & sanie", "Turbá & sanie"]),
    (("wtryskiwacz", "vstrekovac", "pompa paliw", "palivove cerpadlo"), ["Náhradné diely", "Motor & sanie", "Palivové čerpadlá & vstreky"]),
    (("poduszka silnik", "ulozenie motora"), ["Náhradné diely", "Motor & sanie", "Uloženie motora"]),
    (("polos", "przegub", "poloos"), ["Náhradné diely", "Spojka & prevodovka", "Poloosi & kĺby"]),
    (("sprzegl", "spojk", "docisk"), ["Náhradné diely", "Spojka & prevodovka", "Spojkové sady"]),
    (("katalizat",), ["Náhradné diely", "Výfuk & DPF diely", "Katalyzátory"]),
    (("dpf", "czastek stalych"), ["Náhradné diely", "Výfuk & DPF diely", "DPF / FAP filtre"]),
    (("lambda",), ["Náhradné diely", "Výfuk & DPF diely", "Lambda sondy"]),
    (("tlumik", "vyfuk"), ["Náhradné diely", "Výfuk & DPF diely", "Tlmiče výfuku"]),
    (("drzwi", "dvere", "maska", "kapota", "klapa", "dach", "strecha"), ["Náhradné diely", "Karoséria & svetlá"]),
]

_GENERIC_PL_CATS = {
    "czesci samochodowe",
    "do samochodow",
    "do samochodow osobowych i suv",
    "elementy mocujace",
    "czesci montazowe",
    "dolne",
    "gorne",
    "aluminiowe",
    "boczne (drzwi)",
}


def categorize_toyo_product(
    product: Dict[str, Any],
    sk_name: str,
    oem: str = "",
    brand: str = "",
) -> List[str]:
    """Zaradí produkt do platnej slovenskej kategórie SMARTgaráž (bot/taxonomy.py)."""
    raw_cats = [
        html.unescape(str(c.get("name") or "")).strip()
        for c in (product.get("categories") or [])
        if isinstance(c, dict) and str(c.get("name") or "").strip()
    ]

    best_cat_path: Optional[List[str]] = None
    for cname in raw_cats:
        folded = _fold(cname)
        if not folded or folded in _GENERIC_PL_CATS:
            continue
        mapped = _PL_CAT_FOLDED.get(folded)
        if not mapped:
            hits = [(k, v) for k, v in _PL_CAT_FOLDED.items() if len(k) >= 6 and (k in folded or folded in k)]
            if hits:
                hits.sort(key=lambda kv: (len(kv[1]), len(kv[0])), reverse=True)
                mapped = hits[0][1]
        if mapped:
            sanitized = taxonomy.sanitize_category_path(list(mapped))
            if sanitized and (best_cat_path is None or len(sanitized) > len(best_cat_path)):
                best_cat_path = sanitized

    if best_cat_path and len(best_cat_path) >= 3:
        return best_cat_path

    title_blob = _fold(f"{html.unescape(str(product.get('name') or ''))} {sk_name}")
    for keywords, path in _TITLE_KEYWORD_TO_SG:
        if any(kw in title_blob for kw in keywords):
            sanitized = taxonomy.sanitize_category_path(list(path))
            if sanitized:
                if best_cat_path is None or len(sanitized) >= len(best_cat_path):
                    return sanitized

    if best_cat_path:
        return best_cat_path

    tax_match = taxonomy.match_keyword_category(
        {
            "name": sk_name,
            "sku": oem,
            "brand": brand,
            "source": SUPPLIER_KEY,
        }
    )
    if tax_match:
        return tax_match

    return ["Náhradné diely"]


# ---------------------------------------------------------------------------
# Transformácia produktu toyo-parts.pl → WooCommerce payload
# ---------------------------------------------------------------------------
def build_product_descriptions(
    *,
    sk_name: str,
    condition_code: str,
    condition_label: str,
    oem_primary: str,
    oem_all: List[str],
    supplier_sku: str,
    manufacturer: str,
    facts: Dict[str, str],
    attrs: Dict[str, List[str]],
    stock_qty: int,
) -> Tuple[str, str]:
    """Vytvorí slovenský krátky a dlhý popis produktu.

    K POUŽITÝM dielom (condition_code == 'used') povinne vkladá presnú právnu formulku.
    K NOVÝM dielom túto formulku NIKDY nevkladá!
    """
    short_parts = [f"<strong>Stav:</strong> {html.escape(condition_label)}"]
    if oem_primary:
        short_parts.append(f"<strong>OEM číslo:</strong> {html.escape(oem_primary)}")
    if facts.get("vehicle"):
        short_parts.append(f"<strong>Vozidlo:</strong> {html.escape(facts['vehicle'])}")
    short_parts.append(f"<strong>Dodanie:</strong> {DELIVERY_TEXT_SK}")
    short_desc = "<p>" + " | ".join(short_parts) + "</p>"

    rows: List[Tuple[str, str]] = [
        ("Stav dielu", condition_label),
        ("Výrobca", manufacturer or "Toyota / Lexus OE"),
    ]
    if oem_primary:
        rows.append(("OEM číslo", ", ".join(oem_all)))
    if supplier_sku:
        rows.append(("Kód skladu", supplier_sku))
    if facts.get("vehicle"):
        rows.append(("Vhodné pre vozidlo", facts["vehicle"]))
    if facts.get("year"):
        rows.append(("Rok výroby vozidla", facts["year"]))
    if attrs.get("strona zabudowy"):
        side_sk = translate_pl_to_sk(", ".join(attrs["strona zabudowy"]))
        rows.append(("Strana montáže", side_sk))
    if attrs.get("wersja"):
        ver_sk = ", ".join(attrs["wersja"]).replace("Europejska", "Európska")
        rows.append(("Verzia", ver_sk))
    rows.append(("Dostupnosť", f"Sklad v EÚ ({stock_qty} ks)"))
    rows.append(("Dodacia lehota", DELIVERY_TEXT_SK))

    li_html = "".join(
        f"<li><strong>{html.escape(k)}:</strong> {html.escape(v)}</li>" for k, v in rows
    )

    if condition_code == "new":
        intro = (
            f"<p><strong>{html.escape(sk_name)}</strong> — nový náhradný diel"
            f"{' (' + html.escape(manufacturer) + ')' if manufacturer else ''}. "
            f"Dodanie zo skladu v EÚ v lehote <strong>{DELIVERY_TEXT_SK}</strong>.</p>"
        )
    elif condition_code == "refurbished":
        intro = (
            f"<p><strong>{html.escape(sk_name)}</strong> — repasovaný náhradný diel"
            f"{' (' + html.escape(manufacturer) + ')' if manufacturer else ''}. "
            f"Dodanie zo skladu v EÚ v lehote <strong>{DELIVERY_TEXT_SK}</strong>.</p>"
        )
    else:
        intro = (
            f"<p><strong>{html.escape(sk_name)}</strong> — originálny použitý autodiel z demontáže "
            f"({'1 ks skladom' if stock_qty == 1 else f'{stock_qty} ks skladom'}). "
            f"Dodanie zo skladu v EÚ v lehote <strong>{DELIVERY_TEXT_SK}</strong>.</p>"
        )

    blocks = [intro, f"<ul>{li_html}</ul>"]

    # Právna formulka VÝLUČNE pre použité diely (NIKDY pre nové diely!)
    if condition_code == "used":
        blocks.append(f"<p><em>{html.escape(USED_PART_LEGAL_NOTICE)}</em></p>")

    return short_desc, "\n".join(blocks)


def transform_product(
    product: Dict[str, Any],
    pln_eur_rate: float,
    *,
    status: str = "publish",
) -> Optional[Dict[str, Any]]:
    """Transformuje 1 produkt zo Store API toyo-parts.pl na pripravený WC záznam + audit súhrn."""
    toyo_id = product.get("id")
    if not toyo_id:
        return None
    pln_price = parse_store_price_pln(product)
    if pln_price is None or pln_price <= 0:
        return None

    in_stock = bool(product.get("is_in_stock")) and bool(product.get("is_purchasable", True))
    add_max = (product.get("add_to_cart") or {}).get("maximum")
    try:
        stock_qty = max(1, int(add_max)) if add_max and int(add_max) < 1000 else 1
    except (TypeError, ValueError):
        stock_qty = 1

    cond_code, cond_label, cond_src = detect_condition(product)
    eur_nc, price_res = compute_toyo_pricing(pln_price, pln_eur_rate, condition=cond_code)
    attrs = _attr_map(product)
    manufacturer = (attrs.get("producent czesci") or ["Toyota OE"])[0]
    supplier_sku = str(product.get("sku") or "").strip() or str(toyo_id)
    wc_sku = f"TOYO-{supplier_sku}"

    oem_primary, oem_all = extract_oem_numbers(product)
    facts = extract_description_facts(str(product.get("description") or ""))
    title_pl = html.unescape(str(product.get("name") or "")).strip()
    sk_base = translate_pl_to_sk(title_pl)
    if oem_primary and oem_primary.lower() not in sk_base.lower():
        sk_name = f"{sk_base} ({oem_primary})"
    else:
        sk_name = sk_base

    sg_cat_path = categorize_toyo_product(product, sk_name=sk_name, oem=oem_primary, brand=manufacturer)
    short_desc, long_desc = build_product_descriptions(
        sk_name=sk_name,
        condition_code=cond_code,
        condition_label=cond_label,
        oem_primary=oem_primary,
        oem_all=oem_all,
        supplier_sku=supplier_sku,
        manufacturer=manufacturer,
        facts=facts,
        attrs=attrs,
        stock_qty=stock_qty,
    )

    images = [
        {"src": img["src"], "alt": sk_name}
        for img in (product.get("images") or [])
        if isinstance(img, dict) and img.get("src")
    ][:8]

    now_str = time.strftime("%Y-%m-%d %H:%M")
    avail_code = "eu" if in_stock else "na"
    meta_data = [
        {"key": "_sg_supplier", "value": SUPPLIER_KEY},
        {"key": "_supplier_source", "value": SUPPLIER_KEY},
        {"key": "_sg_supplier_art_no", "value": supplier_sku},
        {"key": "_sg_toyo_id", "value": str(toyo_id)},
        {"key": "_supplier_sku", "value": supplier_sku},
        {"key": "_mpn", "value": oem_primary or supplier_sku},
        {"key": "_sg_oem", "value": oem_primary},
        {"key": "_sg_oe_numbers", "value": "|".join(oem_all)},
        {"key": "_cost_price", "value": f"{eur_nc:.2f}"},
        {"key": "_sg_cost_pln", "value": f"{pln_price:.2f}"},
        {"key": "_sg_pln_eur_rate", "value": f"{pln_eur_rate:.4f}"},
        {"key": "_delivery_days", "value": DELIVERY_DAYS_VAL},
        {"key": "_delivery_text", "value": DELIVERY_TEXT_SK},
        {"key": "_sg_avail", "value": avail_code},
        {"key": "_sg_avail_src", "value": f"toyo-parts.pl (PL): dodanie {DELIVERY_TEXT_SK}"},
        {"key": "_sg_avail_checked", "value": now_str},
        {"key": "_sg_avail_oos", "value": "" if in_stock else "1"},
        {"key": "_sg_condition", "value": cond_code},
        {"key": "_sg_condition_label", "value": cond_label},
        {"key": "_sg_condition_source", "value": cond_src},
        {"key": "_supplier_stock", "value": str(stock_qty if in_stock else 0)},
        {"key": "supplier_url", "value": str(product.get("permalink") or "")},
        {"key": "_ai_processed", "value": "toyo_parts_direct"},
    ]

    wc_payload: Dict[str, Any] = {
        "name": sk_name,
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
        "toyo_id": int(toyo_id),
        "sku": wc_sku,
        "supplier_sku": supplier_sku,
        "name_pl": title_pl,
        "name_sk": sk_name,
        "pln_price": pln_price,
        "pln_eur_rate": pln_eur_rate,
        "cost_eur": eur_nc,
        "retail_eur": price_res.retail_price,
        "profit_eur": price_res.profit_eur,
        "margin_percent": price_res.margin_percent,
        "condition": cond_code,
        "condition_label": cond_label,
        "condition_source": cond_src,
        "has_used_legal_notice": USED_PART_LEGAL_NOTICE in long_desc,
        "oem": oem_primary,
        "oem_all": oem_all,
        "delivery_text": DELIVERY_TEXT_SK,
        "in_stock": in_stock,
        "stock_qty": stock_qty,
        "category_pl": [c.get("name") for c in (product.get("categories") or []) if isinstance(c, dict)],
        "category_sk_path": sg_cat_path,
        "images_count": len(images),
        "permalink": str(product.get("permalink") or ""),
        "wc_payload": wc_payload,
    }


# ---------------------------------------------------------------------------
# Store API klient pre toyo-parts.pl
# ---------------------------------------------------------------------------
def fetch_toyo_page(
    session: requests.Session,
    page: int,
    per_page: int = 100,
    timeout: float = 30.0,
    retries: int = 5,
) -> Tuple[List[Dict[str, Any]], int, int]:
    """Stiahne jednu stránku produktov z toyo-parts.pl Store API."""
    params = {"per_page": per_page, "page": page}
    last_err: Optional[Exception] = None
    for attempt in range(retries):
        try:
            resp = session.get(
                TOYO_STORE_API,
                params=params,
                headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
                timeout=timeout,
            )
            if resp.status_code == 400 and "rest_post_invalid_page_number" in resp.text:
                return [], 0, page - 1
            if resp.status_code in (429, 500, 502, 503, 504):
                wait_s = min(30.0, 2.0 * (attempt + 1))
                LOG.warning("toyo-parts.pl HTTP %s na strane %d, čakám %.1fs", resp.status_code, page, wait_s)
                time.sleep(wait_s)
                continue
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, list):
                return [], 0, 0
            total = int(resp.headers.get("X-WP-Total") or len(data))
            total_pages = int(resp.headers.get("X-WP-TotalPages") or 1)
            return data, total, total_pages
        except Exception as exc:
            last_err = exc
            wait_s = min(60.0, 5.0 * (2 ** attempt))
            LOG.warning("toyo-parts.pl chyba na strane %d (pokus %d/%d): %s — čakám %.0fs", page, attempt + 1, retries, exc, wait_s)
            time.sleep(wait_s)
    raise RuntimeError(f"Nepodarilo sa stiahnuť stranu {page} z toyo-parts.pl: {last_err}")


# ---------------------------------------------------------------------------
# Atomický stavový súbor
# ---------------------------------------------------------------------------
def load_state(path: str) -> Dict[str, Any]:
    p = Path(path)
    if not p.exists():
        return {"imported_ids": {}, "last_page": 1, "last_run_at": "", "ecb_rate": None}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("state not dict")
        data.setdefault("imported_ids", {})
        data.setdefault("last_page", 1)
        return data
    except Exception as exc:
        LOG.warning("Stavový súbor %s je poškodený (%s) — štartujem s čistým stavom.", path, exc)
        return {"imported_ids": {}, "last_page": 1, "last_run_at": "", "ecb_rate": None}


def save_state_atomic(path: str, state: Dict[str, Any]) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    state["last_run_at"] = datetime.now(timezone.utc).isoformat()
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


# ---------------------------------------------------------------------------
# WooCommerce REST klient (len mimo --dry-run)
# ---------------------------------------------------------------------------

def oem_all_from_meta(meta_data: List[Dict[str, Any]]) -> str:
    """Vráti OE čísla z payloadu (prázdny reťazec, ak dodávateľ žiadne neuvádza)."""
    for m in meta_data or []:
        if m.get("key") == "_sg_oe_numbers":
            return str(m.get("value") or "").strip()
    return ""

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
        shop_guard.wait_if_slow()
        url = f"{self.base}/{endpoint.lstrip('/')}"
        for attempt in range(4):
            resp = self.session.request(method, url, auth=self.auth, timeout=self.timeout, **kwargs)
            if resp.status_code in (429, 500, 502, 503, 504, 508):
                wait_s = 60.0 if resp.status_code == 508 else min(30.0, 3.0 * (attempt + 1))
                LOG.warning("WC %s %s → HTTP %s, pauza %.0fs", method, endpoint, resp.status_code, wait_s)
                time.sleep(wait_s)
                continue
            resp.raise_for_status()
            return resp.json()
        raise RuntimeError(f"WC {method} {endpoint} zlyhalo po 4 pokusoch")

    def _norm_cat(self, name: str) -> str:
        return html.unescape(str(name or "")).strip().lower()

    def _load_categories(self) -> None:
        if self._cats_loaded:
            return
        page = 1
        while True:
            items = self._req("GET", "products/categories", params={"per_page": 100, "page": page})
            if not items:
                break
            for c in items:
                self._cat_cache[(self._norm_cat(c.get("name", "")), int(c.get("parent") or 0))] = int(c["id"])
            if len(items) < 100:
                break
            page += 1
        self._cats_loaded = True

    def ensure_category_path(self, path: Sequence[str]) -> Optional[int]:
        self._load_categories()
        parent_id = 0
        leaf_id: Optional[int] = None
        for seg in [s.strip() for s in path if s and s.strip()][:3]:
            key = (self._norm_cat(seg), parent_id)
            cid = self._cat_cache.get(key)
            if cid is None:
                try:
                    created = self._req("POST", "products/categories", json={"name": seg, "parent": parent_id})
                    cid = int(created["id"])
                except (requests.HTTPError, RuntimeError) as exc:
                    body = ""
                    resp_obj = getattr(exc, "response", None)
                    if resp_obj is not None:
                        body = getattr(resp_obj, "text", "") or ""
                    err_text = f"{exc} {body}"
                    m = re.search(r'"(?:resource_id|term_id)"\s*:\s*(\d+)', err_text)
                    if "term_exists" not in err_text or not m:
                        raise
                    cid = int(m.group(1))
                self._cat_cache[key] = cid
            parent_id = cid
            leaf_id = cid
        return leaf_id

    def find_by_sku(self, sku: str) -> Optional[Dict[str, Any]]:
        items = self._req("GET", "products", params={"sku": sku})
        return items[0] if isinstance(items, list) and items else None

    def upsert_product(self, item: Dict[str, Any]) -> int:
        payload = dict(item["wc_payload"])
        cat_id = self.ensure_category_path(item["category_sk_path"])
        if cat_id:
            payload["categories"] = [{"id": cat_id}]
        existing = self.find_by_sku(item["sku"])
        if existing and existing.get("id"):
            pid = int(existing["id"])
            update_body = {
                "regular_price": payload["regular_price"],
                "stock_status": payload["stock_status"],
                "manage_stock": False,
                "categories": payload.get("categories", []),
                "meta_data": payload["meta_data"],
            }
            if not oem_all_from_meta(payload["meta_data"]):
                # HK-104: dodávateľ OE neuvádza – neprepíš OE doplnené z iného zdroja (napr. zo štítku na fotke).
                update_body["meta_data"] = [
                    m for m in payload["meta_data"] if m.get("key") not in ("_sg_oe_numbers", "_sg_oem")
                ]
            res = self._req("PUT", f"products/{pid}", json=update_body)
            self._remember_indexnow(res)
            return pid
        created = self._req("POST", "products", json=payload)
        self._remember_indexnow(created)
        return int(created["id"])

    def _remember_indexnow(self, row: Any) -> None:
        try:
            u = indexnow_ping.url_from_wc_row(row)
            if u:
                if not hasattr(self, "indexnow_urls"):
                    self.indexnow_urls = []
                self.indexnow_urls.append(u)
        except Exception:  # noqa: BLE001
            pass

    def batch_update_products(self, updates: List[Dict[str, Any]]) -> None:
        if not updates:
            return
        for i in range(0, len(updates), 50):
            chunk = updates[i : i + 50]
            self._req("POST", "products/batch", json={"update": chunk})


def _make_wc_client() -> SmartGarazWC:
    url = os.getenv("WC_URL", "").strip()
    key = os.getenv("WC_CONSUMER_KEY", "").strip()
    secret = os.getenv("WC_CONSUMER_SECRET", "").strip()
    if not (url and key and secret):
        raise RuntimeError("Chýbajú WC_URL / WC_CONSUMER_KEY / WC_CONSUMER_SECRET v prostredí.")
    return SmartGarazWC(url, key, secret)


# ---------------------------------------------------------------------------
# Režimy: import & sync-stock
# ---------------------------------------------------------------------------
def run_import(args: argparse.Namespace) -> Dict[str, Any]:
    start_ts = time.monotonic()
    deadline = start_ts + max(1.0, float(args.max_minutes)) * 60.0
    sess = requests.Session()

    if args.pln_eur_rate:
        rate, rate_src = float(args.pln_eur_rate), "cli"
    else:
        rate, rate_src = fetch_ecb_pln_eur_rate(session=sess)
    LOG.info("Kurz PLN/EUR: %.4f (zdroj: %s)", rate, rate_src)

    state = load_state(args.state_file) if not args.dry_run else {"imported_ids": {}, "last_page": 1}
    state["ecb_rate"] = rate
    state["ecb_rate_source"] = rate_src

    wc: Optional[SmartGarazWC] = None if args.dry_run else _make_wc_client()
    page = max(1, int(args.start_page or state.get("last_page") or 1))
    per_page = min(100, max(1, int(args.per_page)))
    limit = int(args.limit or 0)
    batch_size = max(1, int(args.batch_size))

    processed: List[Dict[str, Any]] = []
    skipped_existing = 0
    skipped_oos = 0
    errors = 0
    total_remote = 0
    total_pages = 0

    while True:
        if time.monotonic() >= deadline:
            LOG.info("Dosiahnutý časový limit %.1f min na strane %d — ukladám stav a končím.", args.max_minutes, page)
            break

        items, total_remote, total_pages = fetch_toyo_page(sess, page=page, per_page=per_page)
        if not items:
            LOG.info("Strana %d je prázdna — koniec katalógu.", page)
            page = 1
            break

        LOG.info("Strana %d/%d: načítaných %d produktov (celkom v obchode: %d)", page, total_pages, len(items), total_remote)

        batch_done = 0
        for raw in items:
            if time.monotonic() >= deadline:
                break
            if limit > 0 and len(processed) >= limit:
                break

            tid = str(raw.get("id") or "")
            if not raw.get("is_in_stock"):
                skipped_oos += 1
                continue
            if not args.dry_run and not args.force_update and tid in state["imported_ids"]:
                skipped_existing += 1
                continue

            transformed = transform_product(raw, rate, status=args.status)
            if not transformed:
                continue

            if args.dry_run:
                processed.append(transformed)
            else:
                try:
                    assert wc is not None
                    wc_id = wc.upsert_product(transformed)
                    state["imported_ids"][tid] = {
                        "wc_id": wc_id,
                        "sku": transformed["sku"],
                        "stock_status": "instock",
                        "pln": transformed["pln_price"],
                        "eur": transformed["retail_eur"],
                    }
                    processed.append(transformed)
                    batch_done += 1
                    if batch_done >= batch_size:
                        state["last_page"] = page
                        save_state_atomic(args.state_file, state)
                        batch_done = 0
                    if args.sleep > 0:
                        time.sleep(args.sleep)
                except Exception as exc:
                    errors += 1
                    LOG.error("Chyba pri importe toyo_id=%s (%s): %s", tid, transformed["sku"], exc)

        if limit > 0 and len(processed) >= limit:
            break
        if page >= total_pages:
            page = 1
            break
        page += 1

    if not args.dry_run:
        state["last_page"] = page
        save_state_atomic(args.state_file, state)

    indexnow_sent = 0
    if not args.dry_run and wc is not None:
        indexnow_sent = indexnow_ping.submit(getattr(wc, "indexnow_urls", []))

    summary = {
        "mode": "import",
        "dry_run": bool(args.dry_run),
        "indexnow_sent": indexnow_sent,
        "pln_eur_rate": rate,
        "pln_eur_rate_source": rate_src,
        "total_remote_products": total_remote,
        "processed_count": len(processed),
        "skipped_existing": skipped_existing,
        "skipped_oos": skipped_oos,
        "errors": errors,
        "next_page": page,
        "elapsed_s": round(time.monotonic() - start_ts, 2),
        "samples": [
            {k: v for k, v in item.items() if k != "wc_payload"}
            for item in processed[: (limit if limit > 0 else 20)]
        ],
    }

    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        LOG.info("Uložený výstup do %s", out_path)

    return summary


def run_sync_stock(args: argparse.Namespace) -> Dict[str, Any]:
    """Rýchla synchronizácia skladu cez Store API.

    Stiahne zoznam všetkých skladových ID na toyo-parts.pl a pre produkty zo state,
    ktoré sa medzičasom predali, nastaví na SMARTgaráž.sk stock_status='outofstock'.
    """
    start_ts = time.monotonic()
    deadline = start_ts + max(1.0, float(args.max_minutes)) * 60.0
    sess = requests.Session()
    state = load_state(args.state_file)
    imported: Dict[str, Dict[str, Any]] = state.get("imported_ids") or {}

    if not imported:
        LOG.info("sync-stock: v stave %s zatiaľ nie sú žiadne importované produkty.", args.state_file)
        return {"mode": "sync-stock", "dry_run": bool(args.dry_run), "tracked": 0, "marked_oos": 0}

    live_instock_ids: set[str] = set()
    page = 1
    total_pages = 1
    completed_scan = False
    while True:
        if time.monotonic() >= deadline:
            LOG.warning("sync-stock: časový limit pred dokončením skenu (strana %d/%d) — nič nemeníme.", page, total_pages)
            break
        items, _total, total_pages = fetch_toyo_page(sess, page=page, per_page=100)
        if not items:
            completed_scan = True
            break
        for raw in items:
            if raw.get("is_in_stock") and raw.get("is_purchasable", True):
                live_instock_ids.add(str(raw.get("id")))
        if page >= total_pages:
            completed_scan = True
            break
        page += 1
        time.sleep(0.5)

    if not completed_scan or len(live_instock_ids) == 0:
        LOG.warning("sync-stock: neúplný sken (%d živých ID) — bezpečne preskakujem zmenu skladu.", len(live_instock_ids))
        return {
            "mode": "sync-stock",
            "dry_run": bool(args.dry_run),
            "completed_scan": completed_scan,
            "live_instock_count": len(live_instock_ids),
            "tracked": len(imported),
            "marked_oos": 0,
        }

    now_str = time.strftime("%Y-%m-%d %H:%M")
    to_oos: List[Dict[str, Any]] = []
    to_instock: List[Dict[str, Any]] = []

    for tid, rec in imported.items():
        wc_id = rec.get("wc_id")
        if not wc_id:
            continue
        currently_in = tid in live_instock_ids
        prev_status = rec.get("stock_status", "instock")
        if not currently_in and prev_status != "outofstock":
            to_oos.append(
                {
                    "id": int(wc_id),
                    "stock_status": "outofstock",
                    "manage_stock": False,
                    "meta_data": [
                        {"key": "_sg_avail", "value": "na"},
                        {"key": "_sg_avail_oos", "value": "1"},
                        {"key": "_sg_avail_checked", "value": now_str},
                        {"key": "_supplier_stock", "value": "0"},
                    ],
                }
            )
            rec["stock_status"] = "outofstock"
        elif currently_in and prev_status == "outofstock":
            to_instock.append(
                {
                    "id": int(wc_id),
                    "stock_status": "instock",
                    "manage_stock": False,
                    "meta_data": [
                        {"key": "_sg_avail", "value": "eu"},
                        {"key": "_sg_avail_oos", "value": ""},
                        {"key": "_sg_avail_checked", "value": now_str},
                        {"key": "_supplier_stock", "value": "1"},
                    ],
                }
            )
            rec["stock_status"] = "instock"

    if not args.dry_run and (to_oos or to_instock):
        wc = _make_wc_client()
        wc.batch_update_products(to_oos + to_instock)
        save_state_atomic(args.state_file, state)

    summary = {
        "mode": "sync-stock",
        "dry_run": bool(args.dry_run),
        "completed_scan": completed_scan,
        "live_instock_count": len(live_instock_ids),
        "tracked": len(imported),
        "marked_oos": len(to_oos),
        "restored_instock": len(to_instock),
        "elapsed_s": round(time.monotonic() - start_ts, 2),
    }
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Import a sync skladu z toyo-parts.pl na SMARTgaráž.sk")
    p.add_argument("--mode", choices=("import", "sync-stock"), default="import")
    p.add_argument("--dry-run", action="store_true", help="Bez zápisu do WooCommerce a bez zmeny stavu")
    p.add_argument("--limit", type=int, default=0, help="Max počet produktov na spracovanie (0 = bez limitu)")
    p.add_argument("--per-page", type=int, default=100, help="Počet produktov na stránku Store API (max 100)")
    p.add_argument("--start-page", type=int, default=0, help="Začiatočná stránka Store API (0 = pokračuj zo stavu)")
    p.add_argument("--batch-size", type=int, default=50, help="Po koľkých produktoch uložiť stavový súbor")
    p.add_argument("--max-minutes", type=float, default=65.0, help="Časový limit behu v minútach")
    p.add_argument("--sleep", type=float, default=0.2, help="Pauza medzi zápismi do WC (s)")
    p.add_argument("--status", choices=("publish", "draft"), default="publish", help="WC stav nových produktov")
    p.add_argument("--force-update", action="store_true", help="Aktualizuj aj už importované produkty")
    p.add_argument("--pln-eur-rate", type=float, default=0.0, help="Manuálny kurz PLN/EUR (0 = načítať z ECB)")
    p.add_argument("--state-file", default=DEFAULT_STATE_PATH, help="Cesta k atomickému stavovému JSON súboru")
    p.add_argument("--output", default="", help="Voliteľná cesta pre uloženie JSON reportu")
    p.add_argument("-v", "--verbose", action="store_true")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    if args.mode == "sync-stock":
        res = run_sync_stock(args)
    else:
        res = run_import(args)
    LOG.info(
        "Hotovo (%s, dry_run=%s): spracovaných=%s, čas=%.1fs",
        res.get("mode"),
        res.get("dry_run"),
        res.get("processed_count", res.get("marked_oos", 0)),
        res.get("elapsed_s", 0.0),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
