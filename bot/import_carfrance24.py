#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
===============================================================================
IMPORTÉR CARFRANCE24.PL (Shoper webapi) → SMARTgaráž.sk (WooCommerce)
===============================================================================

- Zdroj: https://www.carfrance24.pl/webapi/front/pl_PL/products/PLN/list
  (verejné Shoper webapi, 20 produktov/strana, bez TecDocu).
- Importujú sa LEN produkty skladom (vynechá sa „Brak towaru“ / can_buy=False).
- Cenotvorba:
    PLN s DPH → ECB kurz (eurofxref-daily.xml, fallback 4.25) → EUR NC
    predajná = (eur_nc + 0,60 €) × 2,00 (100 % marža), zaokrúhlené nahor na ,90.
    Lavro s.r.o. nie je platca DPH → žiadne ďalšie DPH.
- Dodanie: 7–14 dní (_delivery_text, _sg_delivery_text, _delivery_days=14).
- Stav produktu (detekcia podľa názvu a popisu):
    * Nový diel (napr. „Oryginał Nowy“, „Nowy“, „Fabrycznie nowy“) →
      _sg_condition="new", BEZ právnej formulky pre použité diely.
    * Použitý diel (explicitne „Używany“ / „z demontażu“ alebo bez uvedenia) →
      _sg_condition="used", S presnou právnou formulkou v popise.
- Kategorizácia: mapovanie primárne podľa kľúčových slov v názve dielu
  (opravuje pomiešané kategórie carfrance24.pl) do slovenskej taxonómie
  SMARTgaráž (bot/taxonomy.py).
- Dva režimy:
    * --mode import     (dávkový import skladových produktov s atomickým stavom)
    * --mode sync-stock (synchronizácia skladu a cien na SMARTgaráž.sk)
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
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import requests

BOT_DIR = Path(__file__).resolve().parent
if str(BOT_DIR) not in sys.path:
    sys.path.insert(0, str(BOT_DIR))

from pricing import calculate_retail  # noqa: E402
import shop_guard  # noqa: E402
import indexnow_ping  # noqa: E402
import pl_sk_translate  # noqa: E402
from sk_part_names import normalize_part_name  # noqa: E402
from taxonomy import match_keyword_category, sanitize_category_path  # noqa: E402

LOG = logging.getLogger("import_carfrance24")

CARFRANCE24_API_BASE = "https://www.carfrance24.pl/webapi/front/pl_PL/products/PLN/list"
CARFRANCE24_IMAGE_BASE = "https://www.carfrance24.pl/userdata/public/gfx"
ECB_DAILY_XML_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
DEFAULT_PLN_EUR_FALLBACK = 4.25
DEFAULT_PAGE_LIMIT = 20

SUPPLIER_SLUG = "carfrance24"
SKU_PREFIX = "CF24-"
DELIVERY_TEXT = "7–14 dní"
DELIVERY_DAYS = 14

STATE_PATH = BOT_DIR / "data" / "carfrance24_state.json"

USED_LEGAL_DISCLAIMER = (
    "Upozornenie — použitý diel: Ide o originálny použitý autodiel z demontáže vozidla. "
    "Stav a prípadné známky používania zodpovedajú fotografiám a popisu pri produkte. "
    "Predávajúci neposkytuje zmluvnú záruku a nezodpovedá za bežné opotrebenie ani za vady, "
    "ktoré mal diel v čase predaja a na ktoré bol kupujúci upozornený. "
    "Pri nákupe na firmu (IČO) sa diel predáva bez záruky (v stave „ako stojí a leží“). "
    "Pri nákupe spotrebiteľom je zákonná doba zodpovednosti za vady použitých vecí v súlade "
    "s § 619 Občianskeho zákonníka skrátená na 12 mesiacov; montáž odporúčame vykonať v odbornom servise."
)

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


# ---------------------------------------------------------------------------
# ECB PLN/EUR exchange rate
# ---------------------------------------------------------------------------
def parse_ecb_pln_rate(xml_text: str) -> Tuple[Optional[float], str]:
    """Vytiahne kurz PLN/EUR a dátum z ECB eurofxref-daily.xml."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return None, ""
    rate: Optional[float] = None
    ecb_date = ""
    for el in root.iter():
        if not ecb_date and el.attrib.get("time"):
            ecb_date = str(el.attrib["time"]).strip()
        if str(el.attrib.get("currency") or "").upper() == "PLN":
            try:
                val = float(el.attrib["rate"])
                if 2.0 < val < 10.0:
                    rate = val
            except (KeyError, ValueError, TypeError):
                pass
    return rate, ecb_date


def fetch_ecb_pln_eur_rate(
    session: Optional[requests.Session] = None,
    fallback: Optional[float] = None,
) -> Tuple[float, str, str]:
    """Vráti (kurz_pln_eur, zdroj, ecb_dátum).

    Poradie: env CARFRANCE24_PLN_EUR_RATE → ECB eurofxref-daily.xml → fallback (4.25).
    """
    env_rate = os.getenv("CARFRANCE24_PLN_EUR_RATE", "").strip()
    if env_rate:
        try:
            v = float(env_rate.replace(",", "."))
            if 2.0 < v < 10.0:
                return v, "env", ""
        except ValueError:
            pass

    fb = fallback
    if fb is None:
        try:
            fb = float(os.getenv("CARFRANCE24_PLN_EUR_FALLBACK", str(DEFAULT_PLN_EUR_FALLBACK)))
        except ValueError:
            fb = DEFAULT_PLN_EUR_FALLBACK

    sess = session or requests.Session()
    for attempt in range(3):
        try:
            resp = sess.get(
                ECB_DAILY_XML_URL,
                headers={"User-Agent": USER_AGENT, "Accept": "application/xml,text/xml,*/*"},
                timeout=15,
            )
            if resp.status_code == 200 and resp.text:
                rate, ecb_date = parse_ecb_pln_rate(resp.text)
                if rate is not None:
                    return rate, "ecb_xml", ecb_date
        except requests.RequestException as exc:
            LOG.warning("ECB kurz pokus %d zlyhal: %s", attempt + 1, exc)
        time.sleep(1.0 * (attempt + 1))

    LOG.warning("ECB kurz nedostupný — používam fallback %.4f PLN/EUR", fb)
    return fb, "fallback", ""


# ---------------------------------------------------------------------------
# Price, stock, condition, OEM extraction
# ---------------------------------------------------------------------------
def strip_html(text: str) -> str:
    if not text:
        return ""
    cleaned = re.sub(r"<[^>]+>", " ", str(text))
    cleaned = html.unescape(cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def extract_pln_gross(item: Dict[str, Any]) -> float:
    """Cena v PLN s DPH (gross final_float → base_float)."""
    price = item.get("price") or {}
    gross = price.get("gross") if isinstance(price, dict) else {}
    if isinstance(gross, dict):
        for key in ("final_float", "base_float"):
            val = gross.get(key)
            if val is not None:
                try:
                    f = float(val)
                    if f > 0:
                        return f
                except (TypeError, ValueError):
                    pass
        for key in ("final", "base"):
            raw = str(gross.get(key) or "")
            m = re.search(r"(\d[\d\s]*[.,]\d{2}|\d+)", raw)
            if m:
                try:
                    f = float(m.group(1).replace(" ", "").replace("\xa0", "").replace(",", "."))
                    if f > 0:
                        return f
                except ValueError:
                    pass
    return 0.0


def is_in_stock(item: Dict[str, Any]) -> bool:
    """True iba ak je produkt reálne skladom a objednateľný (nie „Brak towaru“)."""
    if not bool(item.get("can_buy")):
        return False
    avail = item.get("availability") or {}
    avail_name = str(avail.get("name") if isinstance(avail, dict) else avail or "").strip().lower()
    if "brak towaru" in avail_name or "niedostęp" in avail_name or "wyprzedan" in avail_name:
        return False
    if extract_pln_gross(item) <= 0:
        return False
    return True


_EXPLICIT_USED_RE = re.compile(
    r"\b("
    r"używan[yae]|uzywan[yae]|"
    r"z\s+demontażu|z\s+demontazu|po\s+demontażu|po\s+demontazu|"
    r"część\s+używana|czesc\s+uzywana|"
    r"regenerowan[yae]|"
    r"stan\s*:\s*używan\w*|stan\s*:\s*uzywan\w*"
    r")\b",
    re.IGNORECASE,
)

_EXPLICIT_NEW_RE = re.compile(
    r"\b("
    r"fabrycznie\s+now[yae]|"
    r"oryginał\s+now[yae]|oryginal\s+now[yae]|"
    r"now[yae]\s+oryginał|now[yae]\s+oryginal|"
    r"nieużywan[yae]|nieuzywan[yae]|"
    r"stan\s*:\s*now[yae]|"
    r"nowy|nowa|nowe|"
    r"brand\s+new"
    r")\b",
    re.IGNORECASE,
)


def detect_condition(name: str, short_description: str = "", extra_text: str = "") -> str:
    """Deteguje stav dielu: 'new' alebo 'used'.

    Pravidlo:
      - Explicitný signál použitého dielu (używany / z demontażu / regenerowany) → 'used'.
      - Explicitný signál nového dielu (Oryginał Nowy / Fabrycznie nowy / Nowy / Nieużywany) → 'new'.
      - Bez uvedenia stavu → 'used' (Carfrance24 je primárne vrakovisko/demontáž).
    """
    blob = " ".join(part for part in (name, strip_html(short_description), strip_html(extra_text)) if part)
    if _EXPLICIT_USED_RE.search(blob):
        return "used"
    if _EXPLICIT_NEW_RE.search(blob):
        return "new"
    return "used"


_NON_OEM_TOKENS = re.compile(
    r"^("
    r"(?:19|20)\d{2}|"                      # roky 1900-2099
    r"\d{1,2}[.,]\d(?:[A-Z]{0,4})?|"        # objemy motorov 1.2, 1.5, 1.9JTD, 2.0HDI
    r"\d{1,2}V|\d{2,3}KM|\d{2,3}KW|"        # 16V, 12V, 110KM, 81KW
    r"\d{2,4}X?|"                           # krátke modely áut 207, 308, 500X, 3008, 5008
    r"EURO\d|"
    r"T\d|HDI|TDI|JTD|TSI|TFSI|DCI|CDTI|CRDI|MPI|GDI|VTI|THP|ECOBOOST"
    r")$",
    re.IGNORECASE,
)

# PSA bodkované OEM kódy napr. 8244.64, 9680.24
_PSA_DOT_OEM_RE = re.compile(r"(?<![A-Za-z0-9])(\d{4}\.\d{2})(?![A-Za-z0-9])")
# Štandardné alfanumerické alebo čisto číselné OEM kódy (5–22 znakov)
_OEM_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z0-9][A-Z0-9\-]{4,21})(?![A-Za-z0-9])")


def extract_oem_numbers(name: str, short_description: str = "") -> List[str]:
    """Vytiahne OEM / referenčné čísla z názvu a krátkeho popisu."""
    text = f"{name or ''} {strip_html(short_description)}"
    found: List[str] = []
    seen: set = set()

    def _add(tok: str) -> None:
        clean = tok.strip("-./ ")
        if not clean:
            return
        key = clean.upper()
        if key in seen:
            return
        seen.add(key)
        found.append(clean)

    # 1. PSA bodkované kódy (napr. 8244.64)
    for m in _PSA_DOT_OEM_RE.finditer(text):
        _add(m.group(1))

    # 2. Alfanumerické / číselné OEM kódy
    for m in _OEM_TOKEN_RE.finditer(text.upper()):
        tok = m.group(1).strip("-")
        if len(tok) < 5 or _NON_OEM_TOKENS.match(tok):
            continue
        digits = sum(ch.isdigit() for ch in tok)
        letters = sum(ch.isalpha() for ch in tok)
        # Čisto číselný kód musí mať aspoň 6 číslic (vylúči modely 3008, roky, atď.)
        if letters == 0:
            if digits >= 6:
                _add(tok)
            continue
        # Alfanumerický kód musí mať aspoň 3 číslice (napr. 1K0906627A, 5WK4763, 767480689R, 96802455VV)
        if digits >= 3:
            if re.fullmatch(r"\d{1,3}(MM|CM|KG|ML|KM|KW|HP|V|W|A|OHM|BAR|PSI)", tok):
                continue
            if re.fullmatch(r"\d{4}R", tok):  # rok "2015R"
                continue
            _add(tok)

    return found


# ---------------------------------------------------------------------------
# PL → SK translation & title normalization
# ---------------------------------------------------------------------------
_PL_TO_SK_PHRASES: List[Tuple[str, str]] = [
    # Stavové frázy odstránime z názvu (stav pridávame čisto po slovensky v názve/popise)
    (r"\bfabrycznie\s+now[yae]\b", ""),
    (r"\boryginał\s+now[yae]\b", ""),
    (r"\boryginal\s+now[yae]\b", ""),
    (r"\bnow[yae]\s+oryginał\b", ""),
    (r"\bużywan[yae]\s+oryginał\b", ""),
    (r"\boryginał\s+używan[yae]\b", ""),
    (r"\boryginał\b", ""),
    (r"\boryginal\b", ""),
    (r"\bużywan[yae]\b", ""),
    (r"\buzywan[yae]\b", ""),
    (r"\bnowy\b", ""),
    (r"\bnowa\b", ""),
    (r"\bnowe\b", ""),
    # Poloha / strany
    (r"\bprawy\s+przód\b", "pravý predný"),
    (r"\bprawa\s+przód\b", "pravá predná"),
    (r"\bprawe\s+przód\b", "pravé predné"),
    (r"\blewy\s+przód\b", "ľavý predný"),
    (r"\blewa\s+przód\b", "ľavá predná"),
    (r"\blewe\s+przód\b", "ľavé predné"),
    (r"\bprawy\s+tył\b", "pravý zadný"),
    (r"\bprawa\s+tył\b", "pravá zadná"),
    (r"\bprawe\s+tył\b", "pravé zadné"),
    (r"\blewy\s+tył\b", "ľavý zadný"),
    (r"\blewa\s+tył\b", "ľavá zadná"),
    (r"\blewe\s+tył\b", "ľavé zadné"),
    (r"\bprzód\s+prawy\b", "predný pravý"),
    (r"\bprzód\s+lewy\b", "predný ľavý"),
    (r"\btył\s+prawy\b", "zadný pravý"),
    (r"\btył\s+lewy\b", "zadný ľavý"),
    (r"\bprzedni[ae]?\b", "predný"),
    (r"\btyln[yaie]+\b", "zadný"),
    (r"\bśrodkow[yae]\b", "stredový"),
    (r"\bsrodkow[yae]\b", "stredový"),
    (r"\bwewnętrzn[yae]\b", "vnútorný"),
    (r"\bzewnętrzn[yae]\b", "vonkajší"),
    (r"\bdrzwi\s+bocznych\b", "bočných dverí"),
    (r"\bdrzwi\s+prawych\b", "pravých dverí"),
    (r"\bdrzwi\s+lewych\b", "ľavých dverí"),
    (r"\bdrzwi\s+przednich\b", "predných dverí"),
    (r"\bdrzwi\s+tylnych\b", "zadných dverí"),
    # Viacslovné názvy dielov
    (r"\bprzełącznik\s+manetka\s+kierunkowskaz(?:u|ów)\b", "Prepínač / páčka smeroviek"),
    (r"\bprzełącznik\s+manetka\s+wycieraczk(?:i|ek)\b", "Prepínač / páčka stieračov"),
    (r"\bprzełącznik\s+zespolony\b", "Združený prepínač pod volant"),
    (r"\bmanetka\s+kierunkowskaz(?:u|ów)\b", "Páčka smeroviek"),
    (r"\bmanetka\s+wycieraczk(?:i|ek)\b", "Páčka stieračov"),
    (r"\bprzepustnica\s+powietrza\b", "Škrtiaca klapka vzduchu"),
    (r"\blistwa\s+wtryskowa\b", "Vstrekovacia lišta"),
    (r"\bwtrysk\s+paliwa\b", "Vstrekovač paliva"),
    (r"\bzestaw\s+startowy\b", "Štartovacia sada"),
    (r"\błańcuch\s+rozrządu\b", "Rozvodová reťaz"),
    (r"\bpasek\s+rozrządu\b", "Rozvodový remeň"),
    (r"\bzestaw\s+rozrządu\b", "Rozvodová sada"),
    (r"\blistwa\s+błotnika\b", "Lišta blatníka"),
    (r"\blistwa\s+drzwi\b", "Lišta dverí"),
    (r"\blistwa\s+zderzaka\b", "Lišta nárazníka"),
    (r"\bklocki\s+hamulcowe\b", "Brzdové doštičky"),
    (r"\btarcze\s+hamulcowe\b", "Brzdové kotúče"),
    (r"\btarcza\s+hamulcowa\b", "Brzdový kotúč"),
    (r"\bzacisk\s+hamulcowy\b", "Brzdový strmeň"),
    (r"\bprzewód\s+hamulcowy\b", "Brzdová hadica"),
    (r"\bpompa\s+hamulcowa\b", "Hlavný brzdový valec"),
    (r"\bsilnik\s+klapki\s+klimatyzacji\b", "Motorček klapky klimatizácie"),
    (r"\bramka\s+ozdoba\s+nawiewu\b", "Rámik výduchu kúrenia"),
    (r"\bwózek\s+środkowy\s+drzwi\b", "Stredový pojazdný vozík dverí"),
    (r"\bklamka\s+wewnętrzna\b", "Vnútorná kľučka"),
    (r"\bklamka\s+zewnętrzna\b", "Vonkajšia kľučka"),
    (r"\bzamek\s+drzwi\b", "Zámok dverí"),
    (r"\bzamek\s+klapy\b", "Zámok kufra"),
    (r"\bklapa\s+bagażnika\b", "Veko batožinového priestoru"),
    (r"\bpodnośnik\s+szyby\b", "Sťahovačka okna"),
    (r"\bzawór\s+podciśnienia\b", "Podtlakový ventil"),
    (r"\bczujnik\s+ciśnienia\b", "Snímač tlaku"),
    (r"\bczujnik\s+temperatury\b", "Snímač teploty"),
    (r"\bczujnik\s+położenia\s+wału\b", "Snímač polohy kľukového hriadeľa"),
    (r"\bczujnik\s+abs\b", "ABS senzor"),
    (r"\bczujnik\s+parkowania\b", "Parkovací senzor"),
    (r"\bsonda\s+lambda\b", "Lambda sonda"),
    (r"\bmoduł\s+wspomagania\b", "Modul posilňovača riadenia"),
    (r"\bpompa\s+wspomagania\b", "Čerpadlo posilňovača riadenia"),
    (r"\bkolumna\s+kierownicza\b", "Stĺpik riadenia"),
    (r"\bprzekładnia\s+kierownicza\b", "Hrebeň riadenia"),
    (r"\bdrążek\s+kierowniczy\b", "Riadiaca tyč"),
    (r"\bkońcówka\s+drążka\b", "Guľový čap riadenia"),
    (r"\bzbiornik\s+wyrównawczy\b", "Expanzná nádoba"),
    (r"\bchłodnica\s+wody\b", "Chladič motora"),
    (r"\bchłodnica\s+klimatyzacji\b", "Kondenzátor klimatizácie"),
    (r"\bchłodnica\s+oleju\b", "Chladič oleja"),
    (r"\bsprężarka\s+klimatyzacji\b", "Kompresor klimatizácie"),
    (r"\bpompa\s+paliwa\b", "Palivové čerpadlo"),
    (r"\bpompa\s+wody\b", "Vodná pumpa"),
    (r"\bpompa\s+oleju\b", "Olejové čerpadlo"),
    (r"\bpompa\s+abs\b", "ABS jednotka / čerpadlo"),
    (r"\bcewka\s+zapłonowa\b", "Zapaľovacia cievka"),
    (r"\bświeca\s+zapłonowa\b", "Zapaľovacia sviečka"),
    (r"\bświeca\s+żarowa\b", "Žhaviaca sviečka"),
    (r"\bpoduszka\s+silnika\b", "Uloženie motora"),
    (r"\bpoduszka\s+powietrzna\b", "Airbag"),
    (r"\btaśma\s+airbag\b", "Krúžok airbagu pod volant"),
    (r"\bkoło\s+zamachowe\b", "Zotrvačník"),
    (r"\bkoło\s+dwumasowe\b", "Dvojhmotný zotrvačník"),
    (r"\błożysko\s+koła\b", "Ložisko kolesa"),
    (r"\bpiasta\s+koła\b", "Náboj kolesa"),
    (r"\bfiltr\s+cząstek\s+stałych\b", "Filter pevných častíc DPF"),
    (r"\bfiltr\s+oleju\b", "Olejový filter"),
    (r"\bfiltr\s+powietrza\b", "Vzduchový filter"),
    (r"\bfiltr\s+paliwa\b", "Palivový filter"),
    (r"\bfiltr\s+kabinowy\b", "Kabínový filter"),
    (r"\bczujnik\s+wałka\b", "Snímač vačkového hriadeľa"),
    (r"\bprzepływomierz\s+powietrza\b", "Váha vzduchu"),
    (r"\bczujnik\s+deszczu\b", "Dažďový senzor"),
    (r"\bczujnik\s+zmierzchu\b", "Svetelný senzor"),
    (r"\blicznik\s+obrotomierz\b", "Prístrojový panel / tachometer"),
    (r"\bczytnik\s+kart\b", "Čítačka kariet"),
    (r"\blusterko\s+zewnętrzne\b", "Vonkajšie spätné zrkadlo"),
    (r"\blusterko\s+wewnętrzne\b", "Vnútorné spätné zrkadlo"),
    (r"\breflektor\s+przedni\b", "Predný svetlomet"),
    (r"\blampa\s+tylna\b", "Zadné svetlo"),
    (r"\blampa\s+przednia\b", "Predný svetlomet"),
    (r"\bhalogeny?\b", "Hmlové svetlo"),
    (r"\bskrzynia\s+biegów\b", "Prevodovka"),
    (r"\bgłowica\s+cylindrów\b", "Hlava valcov"),
    (r"\bpokrywa\s+zaworów\b", "Veko ventilov"),
    (r"\bmiska\s+olejowa\b", "Olejová vaňa"),
    (r"\bkolektor\s+ssący\b", "Sacie potrubie"),
    (r"\bkolektor\s+wydechowy\b", "Výfukové potrubie"),
    # Jednoslovné termíny
    (r"\bsterownik\b", "Riadiaca jednotka"),
    (r"\bmoduł\b", "Modul"),
    (r"\bprzełącznik\b", "Prepínač"),
    (r"\bmanetka\b", "Páčka"),
    (r"\bprzycisk\b", "Tlačidlo"),
    (r"\bprzepustnica\b", "Škrtiaca klapka"),
    (r"\bwtryskiwacz\b", "Vstrekovač"),
    (r"\bwtrysk\b", "Vstrekovač"),
    (r"\bczujnik\b", "Snímač"),
    (r"\bzawór\b", "Ventil"),
    (r"\balternator\b", "Alternátor"),
    (r"\brozrusznik\b", "Štartér"),
    (r"\bturbosprężarka\b", "Turbodúchadlo"),
    (r"\bchłodnica\b", "Chladič"),
    (r"\bwentylator\b", "Ventilátor"),
    (r"\bnagrzewnica\b", "Radiátor kúrenia"),
    (r"\bdmuchawa\b", "Ventilátor kúrenia"),
    (r"\bnadkole\b", "Podblatník"),
    (r"\bbłotnik\b", "Blatník"),
    (r"\bzderzak\b", "Nárazník"),
    (r"\batrapa\b", "Mriežka chladiča"),
    (r"\bkratka\b", "Mriežka"),
    (r"\blusterko\b", "Spätné zrkadlo"),
    (r"\breflektor\b", "Svetlomet"),
    (r"\bwycieraczka\b", "Stierač"),
    (r"\bwycieraczki\b", "Stierače"),
    (r"\bklamka\b", "Kľučka"),
    (r"\bzamek\b", "Zámok"),
    (r"\bstacyjka\b", "Spínacia skrinka"),
    (r"\blicznik\b", "Prístrojový panel"),
    (r"\bwahacz\b", "Rameno nápravy"),
    (r"\bamortyzator\b", "Tlmič"),
    (r"\bsprężyna\b", "Pružina"),
    (r"\bpółoś\b", "Poloos"),
    (r"\bprzegub\b", "Kĺb poloosi"),
    (r"\bsprzęgło\b", "Spojka"),
    (r"\bmaglownica\b", "Hrebeň riadenia"),
    (r"\bkatalizator\b", "Katalyzátor"),
    (r"\btłumik\b", "Tlmič výfuku"),
    (r"\buszczelka\b", "Tesnenie"),
    (r"\blistwa\b", "Lišta"),
    (r"\bwspornik\b", "Držiak"),
    (r"\bmocowanie\b", "Uchytenie"),
    (r"\bdywaniki\b", "Autokoberce"),
    (r"\bdywanik\b", "Autokoberec"),
    (r"\bprawy\b", "pravý"),
    (r"\bprawa\b", "pravá"),
    (r"\bprawe\b", "pravé"),
    (r"\blewy\b", "ľavý"),
    (r"\blewa\b", "ľavá"),
    (r"\blewe\b", "ľavé"),
    (r"\bprzód\b", "predný"),
    (r"\btył\b", "zadný"),
]

_PL_TO_SK_COMPILED = [(re.compile(pat, re.IGNORECASE), rep) for pat, rep in _PL_TO_SK_PHRASES]


def translate_pl_to_sk(name: str, condition: Optional[str] = None) -> str:
    """Preloží poľský názov dielu z Carfrance24 do čistej slovenčiny."""
    if not name:
        return ""
    translated = pl_sk_translate.translate_pl_to_sk(
        name,
        condition=None,
        strip_condition_tokens=True,
    )
    out = normalize_part_name(translated)
    out = re.sub(r"\s*[,;|/]+\s*$", "", out)
    out = re.sub(r"\s{2,}", " ", out).strip()
    if out and out[0].islower():
        out = out[0].upper() + out[1:]

    if condition == "new" and "nový" not in out.lower():
        out = f"{out} (Nový originálny diel)"
    elif condition == "used" and "použitý" not in out.lower():
        out = f"{out} (Použitý diel)"
    return out

# ---------------------------------------------------------------------------
# Category normalization → SMARTgaráž Slovak taxonomy (bot/taxonomy.py)
# ---------------------------------------------------------------------------
_NAME_CATEGORY_RULES: List[Tuple[re.Pattern, List[str]]] = [
    # Páčky, prepínače, tlačidlá (často chybne v „Filtry cząstek stałych FAP“)
    (re.compile(r"\b(manetk|przełącznik|przelacznik|páčka|packa|prepínač|prepinac|przycisk|tlačidlo|zespolony)", re.I),
     ["Náhradné diely", "Elektro & senzory", "Relé & poistky"]),
    # Spínacie skrinky, čítačky kariet, imobilizéry
    (re.compile(r"\b(stacyjk|czytnik\s+kart|čítačka\s+kariet|spínacia\s+skrinka|immobilizer|imobiliz)", re.I),
     ["Náhradné diely", "Elektro & senzory", "Štartovanie bez kľúča & spínacie skrinky"]),
    # Riadiace jednotky, moduly, štartovacie sady
    (re.compile(r"\b(sterownik|zestaw\s+startowy|štartovacia\s+sada|riadiaca\s+jednotka|komputer|moduł|modul|\bbsi\b|\bbsm\b|\becu\b)", re.I),
     ["Náhradné diely", "Elektro & senzory", "Riadiace jednotky"]),
    # Alternátory & štartéry
    (re.compile(r"\b(alternator|alternátor|rozrusznik|štartér|starter)", re.I),
     ["Náhradné diely", "Elektro & senzory", "Štartéry & alternátory"]),
    # Zapaľovacie cievky
    (re.compile(r"\b(cewk[ai]\s+zapłon|zapaľovaci\w+\s+cievk)", re.I),
     ["Náhradné diely", "Elektro & senzory", "Zapaľovacie cievky"]),
    # Lambda / NOx senzory
    (re.compile(r"\b(sonda\s+lambda|lambda|czujnik\s+nox|nox\s+senzor)", re.I),
     ["Náhradné diely", "Elektro & senzory", "Lambda & NOx senzory"]),
    # ABS / otáčkové senzory
    (re.compile(r"\b(czujnik\s+abs|abs\s+senzor|czujnik\s+położenia\s+wału|snímač\s+polohy\s+kľuk|czujnik\s+wałka)", re.I),
     ["Náhradné diely", "Elektro & senzory", "ABS / otáčkové senzory"]),
    # Ostatné senzory, snímače tlaku/teploty, prístrojové panely
    (re.compile(r"\b(czujnik|snímač|senzor|čidlo|licznik|obrotomierz|prístrojový\s+panel|tachometer|przepływomierz|váha\s+vzduchu)", re.I),
     ["Náhradné diely", "Elektro & senzory", "Teplotné & tlakové čidlá"]),
    # Brzdy
    (re.compile(r"\b(klocki\s+hamulcow|brzdové\s+doštičky)", re.I),
     ["Náhradné diely", "Brzdy", "Brzdové doštičky"]),
    (re.compile(r"\b(tarcz[ae]\s+hamulcow|brzdov[ýé]\s+kotúč)", re.I),
     ["Náhradné diely", "Brzdy", "Brzdové kotúče"]),
    (re.compile(r"\b(zacisk\s+hamulcow|brzdový\s+strmeň)", re.I),
     ["Náhradné diely", "Brzdy", "Brzdové strmene"]),
    (re.compile(r"\b(hamulec\s+ręczny|linka\s+hamulc|ručná\s+brzda)", re.I),
     ["Náhradné diely", "Brzdy", "Ručná brzda & laná"]),
    (re.compile(r"\b(pompa\s+hamulcow|przewód\s+hamulcow|brzdov[áý]\s+(hadic|valec)|serwo\s+hamulc|pompa\s+abs)", re.I),
     ["Náhradné diely", "Brzdy", "Brzdové hadice & valčeky"]),
    # Motor & sanie
    (re.compile(r"\b(przepustnic|škrtiaca\s+klapka|\begr\b|zawór\s+egr)", re.I),
     ["Náhradné diely", "Motor & sanie", "EGR / škrtiaca klapka"]),
    (re.compile(r"\b(listwa\s+wtryskow|vstrekovacia\s+lišta|wtrysk|wtryskiwacz|vstrekovač|pompa\s+paliw|palivové\s+čerpadlo)", re.I),
     ["Náhradné diely", "Motor & sanie", "Palivové čerpadlá & vstreky"]),
    (re.compile(r"\b(łańcuch\s+rozrząd|rozvodov[áý]\s+(reťaz|remeň|sada)|pasek\s+rozrząd|rozrząd)", re.I),
     ["Náhradné diely", "Motor & sanie", "Rozvody & remene"]),
    (re.compile(r"\b(turbo|turbosprężark|turbodúchadlo|intercooler|kolektor\s+ssący|sacie\s+potrubie|zawór\s+podciśnienia|podtlakový\s+ventil)", re.I),
     ["Náhradné diely", "Motor & sanie", "Turbá & sanie"]),
    (re.compile(r"\b(pompa\s+wody|vodná\s+pumpa)", re.I),
     ["Náhradné diely", "Motor & sanie", "Vodné pumpy"]),
    (re.compile(r"\b(pompa\s+oleju|olejové\s+čerpadlo|miska\s+olejowa|olejová\s+vaňa)", re.I),
     ["Náhradné diely", "Motor & sanie", "Oleové pumpy & vypúšťacie skrutky"]),
    (re.compile(r"\b(poduszka\s+silnika|łapa\s+silnika|uloženie\s+motora)", re.I),
     ["Náhradné diely", "Motor & sanie", "Uloženie motora"]),
    (re.compile(r"\b(uszczelk|tesnenie|głowic[ae]|hlava\s+valcov|pokrywa\s+zawor|veko\s+ventilov)", re.I),
     ["Náhradné diely", "Motor & sanie", "Tesnenia motora & sania"]),
    # Chladenie & kúrenie
    (re.compile(r"\b(klimatyzacj|klimatizác|sprężarka\s+klimat|kompresor\s+klimat|kondenzátor)", re.I),
     ["Náhradné diely", "Chladenie & kúrenie", "Diely klimatizácie"]),
    (re.compile(r"\b(nagrzewnic|radiátor\s+kúrenia|dmuchaw|ventilátor\s+kúrenia|nawiew|výduch\s+kúrenia|parownik)", re.I),
     ["Náhradné diely", "Chladenie & kúrenie", "Kúrenie & výparníky"]),
    (re.compile(r"\b(chłodnic|chladič)", re.I),
     ["Náhradné diely", "Chladenie & kúrenie", "Chladiče motora"]),
    (re.compile(r"\b(termostat)", re.I),
     ["Náhradné diely", "Chladenie & kúrenie", "Termostaty"]),
    (re.compile(r"\b(wentylator|ventilátor)", re.I),
     ["Náhradné diely", "Chladenie & kúrenie", "Ventilátory & spojky"]),
    (re.compile(r"\b(zbiornik\s+wyrównawczy|expanzná\s+nádoba)", re.I),
     ["Náhradné diely", "Chladenie & kúrenie", "Expanzné nádoby"]),
    # Riadenie
    (re.compile(r"\b(maglownic|przekładnia\s+kierownicza|hrebeň\s+riadenia)", re.I),
     ["Náhradné diely", "Riadenie", "Hrebene riadenia"]),
    (re.compile(r"\b(pompa\s+wspomagania|čerpadlo\s+posilňovača)", re.I),
     ["Náhradné diely", "Riadenie", "Čerpadlá posilňovača"]),
    (re.compile(r"\b(kolumna\s+kierownicza|stĺpik\s+riadenia|drążek\s+kierowniczy|riadiaca\s+tyč|końcówka\s+drążka)", re.I),
     ["Náhradné diely", "Riadenie", "Riadiace tyče & čapy"]),
    # Spojka & prevodovka
    (re.compile(r"\b(koło\s+(?:dwumasowe|zamachowe)|zotrvačník)", re.I),
     ["Náhradné diely", "Spojka & prevodovka", "Zotrvačníky"]),
    (re.compile(r"\b(półoś|poloos|przegub|kĺb\s+poloosi)", re.I),
     ["Náhradné diely", "Spojka & prevodovka", "Poloosi & kĺby"]),
    (re.compile(r"\b(sprzęgł|spojk|skrzynia\s+biegów|prevodovka)", re.I),
     ["Náhradné diely", "Spojka & prevodovka", "Spojkové sady"]),
    # Náprava & podvozok
    (re.compile(r"\b(wahacz|rameno\s+nápravy|sworzeń)", re.I),
     ["Náhradné diely", "Náprava & podvozok", "Ramena & čapy"]),
    (re.compile(r"\b(amortyzator|tlmič(?!\s+výfuku)|sprężyn|pružina)", re.I),
     ["Náhradné diely", "Náprava & podvozok", "Tlmiče & pružiny"]),
    (re.compile(r"\b(łożysko\s+koła|ložisko\s+kolesa|piasta\s+koła|náboj\s+kolesa)", re.I),
     ["Náhradné diely", "Náprava & podvozok", "Ložiská kolies"]),
    (re.compile(r"\b(stabilizator|stabilizátor)", re.I),
     ["Náhradné diely", "Náprava & podvozok", "Stabilizátory"]),
    # Výfuk & DPF
    (re.compile(r"\b(katalizator|katalyzátor)", re.I),
     ["Náhradné diely", "Výfuk & DPF diely", "Katalyzátory"]),
    (re.compile(r"\b(filtr\s+cząstek|filtr\s+dpf|filtr\s+fap|filter\s+pevných\s+častíc)", re.I),
     ["Náhradné diely", "Výfuk & DPF diely", "DPF / FAP filtre"]),
    (re.compile(r"\b(tłumik|tlmič\s+výfuku|kolektor\s+wydechowy|výfukové\s+potrubie)", re.I),
     ["Náhradné diely", "Výfuk & DPF diely", "Tlmiče výfuku"]),
    # Filtre
    (re.compile(r"\b(filtr\s+oleju|olejový\s+filter)", re.I),
     ["Náhradné diely", "Filtre", "Olejové filtre"]),
    (re.compile(r"\b(filtr\s+powietrza|vzduchový\s+filter)", re.I),
     ["Náhradné diely", "Filtre", "Vzduchové filtre"]),
    (re.compile(r"\b(filtr\s+paliwa|palivový\s+filter)", re.I),
     ["Náhradné diely", "Filtre", "Palivové filtre"]),
    (re.compile(r"\b(filtr\s+kabinowy|kabínový\s+filter)", re.I),
     ["Náhradné diely", "Filtre", "Kabínové filtre"]),
    # Karoséria & svetlá
    (re.compile(r"\b(lusterk|spätné\s+zrkadlo|zrkadlo)", re.I),
     ["Náhradné diely", "Karoséria & svetlá", "Spätné zrkadlá"]),
    (re.compile(r"\b(wycieraczk|stierač)", re.I),
     ["Náhradné diely", "Karoséria & svetlá", "Stierače"]),
    (re.compile(r"\b(zderzak|nárazník|wspornik|držiak\s+nárazníka)", re.I),
     ["Náhradné diely", "Karoséria & svetlá", "Nárazníky & držiaky"]),
    (re.compile(r"\b(błotnik|blatník|nadkol|podblatník|atrapa|kratka|mriežka|listwa\s+błotnika|lišta\s+blatníka)", re.I),
     ["Náhradné diely", "Karoséria & svetlá", "Blatníky & mriežky"]),
    (re.compile(r"\b(reflektor|svetlomet|lampa\s+(?:przednia|tylna)|zadné\s+svetlo|halogen|hmlové\s+svetlo)", re.I),
     ["Náhradné diely", "Karoséria & svetlá", "Svetlomety & svetlá"]),
    (re.compile(r"\b(klamk|kľučk|zamek|zámok|drzwi|dverí|klapa|bagażnik|podnośnik\s+szyby|sťahovačka|listwa|lišta|dywanik|autokoberec|maska|wózek)", re.I),
     ["Náhradné diely", "Karoséria & svetlá"]),
]

_PL_CAT_FALLBACK: List[Tuple[str, List[str]]] = [
    ("chłodzenie", ["Náhradné diely", "Chladenie & kúrenie"]),
    ("ogrzewanie", ["Náhradné diely", "Chladenie & kúrenie"]),
    ("klimatyzac", ["Náhradné diely", "Chladenie & kúrenie", "Diely klimatizácie"]),
    ("rozrząd", ["Náhradné diely", "Motor & sanie", "Rozvody & remene"]),
    ("głowic", ["Náhradné diely", "Motor & sanie", "Tesnenia motora & sania"]),
    ("mieszanki paliwa", ["Náhradné diely", "Motor & sanie", "Palivové čerpadlá & vstreky"]),
    ("dolotu", ["Náhradné diely", "Motor & sanie", "Turbá & sanie"]),
    ("sterowniki", ["Náhradné diely", "Elektro & senzory", "Riadiace jednotky"]),
    ("przełączniki", ["Náhradné diely", "Elektro & senzory", "Relé & poistky"]),
    ("stacyjki", ["Náhradné diely", "Elektro & senzory", "Štartovanie bez kľúča & spínacie skrinky"]),
    ("alternatory", ["Náhradné diely", "Elektro & senzory", "Štartéry & alternátory"]),
    ("zapłonowy", ["Náhradné diely", "Elektro & senzory", "Zapaľovacie cievky"]),
    ("czujniki", ["Náhradné diely", "Elektro & senzory", "Teplotné & tlakové čidlá"]),
    ("licznik", ["Náhradné diely", "Elektro & senzory"]),
    ("kolumny kierownicze", ["Náhradné diely", "Riadenie"]),
    ("hamulc", ["Náhradné diely", "Brzdy"]),
    ("zderzaki", ["Náhradné diely", "Karoséria & svetlá", "Nárazníky & držiaky"]),
    ("nadkola", ["Náhradné diely", "Karoséria & svetlá", "Blatníky & mriežky"]),
    ("listwy", ["Náhradné diely", "Karoséria & svetlá"]),
    ("lusterka", ["Náhradné diely", "Karoséria & svetlá", "Spätné zrkadlá"]),
    ("drzwi", ["Náhradné diely", "Karoséria & svetlá"]),
    ("klapy", ["Náhradné diely", "Karoséria & svetlá"]),
]


def classify_category_path(
    pl_name: str,
    sk_name: str,
    pl_category: str = "",
    producer: str = "",
) -> List[str]:
    """Určí presnú slovenskú kategóriu v strome SMARTgaráž (bot/taxonomy.py).

    Primárne sa riadi názvom dielu (PL + SK), aby opravil pomiešané kategórie
    z carfrance24.pl (napr. páčka smeroviek zaradená pod DPF/FAP).
    """
    blob = f"{pl_name or ''} {sk_name or ''}"
    for rx, path in _NAME_CATEGORY_RULES:
        if rx.search(blob):
            return sanitize_category_path(list(path))

    tax_match = match_keyword_category({"name": sk_name or pl_name, "brand": producer})
    if tax_match:
        return sanitize_category_path(tax_match)

    pl_cat_l = (pl_category or "").lower()
    for needle, path in _PL_CAT_FALLBACK:
        if needle in pl_cat_l:
            return sanitize_category_path(list(path))

    return ["Náhradné diely"]


# ---------------------------------------------------------------------------
# Product record & WooCommerce payload builder
# ---------------------------------------------------------------------------
def build_image_url(item: Dict[str, Any]) -> str:
    fname = str(item.get("main_image_filename") or "").strip()
    if fname:
        return f"{CARFRANCE24_IMAGE_BASE}/{fname.lstrip('/')}"
    img_id = str(item.get("main_image") or "").strip()
    if img_id:
        return f"{CARFRANCE24_IMAGE_BASE}/{img_id}.jpg"
    return ""


def build_product_record(
    item: Dict[str, Any],
    pln_eur_rate: float,
    status: str = "draft",
) -> Dict[str, Any]:
    """Prevedie raw produkt zo Shoper webapi na štruktúrovaný záznam + WC payload."""
    pid = str(item.get("id") or "").strip()
    if not pid:
        raise ValueError("Produkt nemá ID")

    pl_name = str(item.get("name") or "").strip()
    short_desc_raw = str(item.get("shortDescription") or "").strip()
    pl_cat = str((item.get("category") or {}).get("name") or "").strip()
    producer = str((item.get("producer") or {}).get("name") or "").strip()
    code = str(item.get("code") or "").strip()
    ean = str(item.get("ean") or "").strip()
    supplier_url = str(item.get("url") or "").strip()
    avail_name = str((item.get("availability") or {}).get("name") or "").strip()

    condition = detect_condition(pl_name, short_desc_raw)
    condition_label = "Nový originálny diel" if condition == "new" else "Použitý diel"
    sk_name = translate_pl_to_sk(pl_name, condition=condition)
    oems = extract_oem_numbers(pl_name, short_desc_raw)
    primary_oem = oems[0] if oems else ""
    category_path = classify_category_path(pl_name, sk_name, pl_category=pl_cat, producer=producer)

    pln_gross = extract_pln_gross(item)
    eur_nc = round(pln_gross / pln_eur_rate, 2) if pln_gross > 0 and pln_eur_rate > 0 else 0.0
    priced = calculate_retail(
        eur_nc,
        supplier=SUPPLIER_SLUG,
        name=sk_name,
        brand=producer,
        sku=f"{SKU_PREFIX}{pid}",
        condition=condition,
    )

    sku = f"{SKU_PREFIX}{pid}"
    image_url = build_image_url(item)
    in_stock = is_in_stock(item)

    short_parts = [f"<strong>Stav:</strong> {condition_label}"]
    if primary_oem:
        short_parts.append(f"<strong>OEM / referenčné číslo:</strong> {html.escape(', '.join(oems))}")
    if producer:
        short_parts.append(f"<strong>Výrobca / značka:</strong> {html.escape(producer)}")
    short_parts.append(f"<strong>Dodanie:</strong> {DELIVERY_TEXT}")
    short_description_html = "<p>" + "<br>".join(short_parts) + "</p>"

    desc_lines = [
        f"<p><strong>{html.escape(sk_name)}</strong></p>",
        "<ul>",
        f"<li><strong>Stav dielu:</strong> {condition_label}</li>",
        f"<li><strong>Dodanie:</strong> {DELIVERY_TEXT} (sklad EÚ)</li>",
    ]
    if producer:
        desc_lines.append(f"<li><strong>Výrobca / pôvod:</strong> {html.escape(producer)}</li>")
    if oems:
        desc_lines.append(f"<li><strong>OEM / referenčné čísla:</strong> {html.escape(', '.join(oems))}</li>")
    if ean:
        desc_lines.append(f"<li><strong>EAN:</strong> {html.escape(ean)}</li>")
    desc_lines.append("</ul>")

    if condition == "used":
        desc_lines.append(f"<p><em>{html.escape(USED_LEGAL_DISCLAIMER)}</em></p>")
    else:
        desc_lines.append(
            "<p>Originálny nový nepoužitý diel. Pred objednaním odporúčame overiť zhodu podľa OEM čísla dielu.</p>"
        )

    description_html = "\n".join(desc_lines)

    meta_data: List[Dict[str, str]] = [
        {"key": "_sg_supplier", "value": SUPPLIER_SLUG},
        {"key": "_supplier_source", "value": SUPPLIER_SLUG},
        {"key": "_sg_supplier_art_no", "value": pid},
        {"key": "_sg_carfrance_id", "value": pid},
        {"key": "_sg_carfrance_code", "value": code},
        {"key": "_sg_condition", "value": condition},
        {"key": "_sg_condition_label", "value": condition_label},
        {"key": "_cost_price", "value": f"{eur_nc:.2f}"},
        {"key": "_cost_price_pln", "value": f"{pln_gross:.2f}"},
        {"key": "_pln_eur_rate", "value": f"{pln_eur_rate:.4f}"},
        {"key": "_delivery_days", "value": str(DELIVERY_DAYS)},
        {"key": "_delivery_text", "value": DELIVERY_TEXT},
        {"key": "_sg_delivery_text", "value": DELIVERY_TEXT},
        {"key": "_sg_avail", "value": "eu" if in_stock else "na"},
        {
            "key": "_sg_avail_src",
            "value": f"Carfrance24 PL: {avail_name or 'skladom'} (dodanie {DELIVERY_TEXT})"
            if in_stock
            else "Carfrance24 PL: Brak towaru",
        },
        {"key": "_sg_avail_oos", "value": "0" if in_stock else "1"},
        {"key": "_sg_category_path", "value": " > ".join(category_path)},
        {"key": "supplier_url", "value": supplier_url},
    ]
    if primary_oem:
        meta_data.append({"key": "_oem_number", "value": primary_oem})
        meta_data.append({"key": "_oem_numbers", "value": ", ".join(oems)})
        # HK-104: jednotné OE pole, ktoré zobrazuje stránka produktu a podľa ktorého sa vyhľadáva.
        meta_data.append({"key": "_sg_oe_numbers", "value": "|".join(oems)})
        meta_data.append({"key": "_sg_oem", "value": primary_oem})
    if ean:
        meta_data.append({"key": "_ean", "value": ean})
    if producer:
        meta_data.append({"key": "_sg_brand", "value": producer})

    wc_payload: Dict[str, Any] = {
        "sku": sku,
        "name": sk_name,
        "type": "simple",
        "status": status,
        "regular_price": f"{priced.retail_price:.2f}",
        "sale_price": "",
        "manage_stock": False,
        "stock_status": "instock" if in_stock else "outofstock",
        "short_description": short_description_html,
        "description": description_html,
        "meta_data": meta_data,
    }
    if image_url:
        wc_payload["images"] = [{"src": image_url}]

    return {
        "carfrance_id": pid,
        "sku": sku,
        "pl_name": pl_name,
        "sk_name": sk_name,
        "condition": condition,
        "condition_label": condition_label,
        "pl_category": pl_cat,
        "sk_category_path": category_path,
        "producer": producer,
        "oem_numbers": oems,
        "primary_oem": primary_oem,
        "pln_gross": round(pln_gross, 2),
        "pln_eur_rate": round(pln_eur_rate, 4),
        "eur_cost": eur_nc,
        "eur_retail": priced.retail_price,
        "margin_percent": priced.margin_percent,
        "delivery_text": DELIVERY_TEXT,
        "in_stock": in_stock,
        "availability_pl": avail_name,
        "image_url": image_url,
        "supplier_url": supplier_url,
        "has_used_legal_disclaimer": USED_LEGAL_DISCLAIMER in description_html,
        "wc_payload": wc_payload,
    }


# ---------------------------------------------------------------------------
# Shoper WebAPI Client (rate-limited + retry/backoff)
# ---------------------------------------------------------------------------
class ShoperClient:
    def __init__(
        self,
        base_url: str = CARFRANCE24_API_BASE,
        delay_s: float = 1.0,
        max_retries: int = 5,
        timeout_s: float = 25.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.delay_s = max(0.0, float(delay_s))
        self.max_retries = max(1, int(max_retries))
        self.timeout_s = float(timeout_s)
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": USER_AGENT,
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "pl-PL,pl;q=0.9,sk;q=0.8,en;q=0.7",
                "Referer": "https://www.carfrance24.pl/",
            }
        )
        self._last_req_ts = 0.0
        self._use_primp = False
        self._primp_client: Any = None

    def _get_primp_client(self) -> Any:
        if self._primp_client is not None:
            return self._primp_client
        try:
            import primp  # type: ignore
        except ImportError:
            return None
        for profile in ("chrome_145", "chrome_144", "chrome_143", "chrome_136", "random"):
            try:
                client = primp.Client(impersonate=profile, cookie_store=True, timeout=self.timeout_s)
                # Warmup cookies na domovskej stránke (Cloudflare / Shoper session)
                try:
                    client.get("https://www.carfrance24.pl/")
                except Exception:
                    pass
                self._primp_client = client
                LOG.info("ShoperClient: aktivovaný TLS fallback cez primp (%s)", profile)
                return client
            except Exception:
                continue
        return None

    def _fetch_via_primp(self, page: int, limit: int) -> Tuple[int, Any, Dict[str, str], str]:
        client = self._get_primp_client()
        if client is None:
            return 0, None, {}, "primp_unavailable"
        url = f"{self.base_url}?page={int(page)}&limit={int(limit)}"
        resp = client.get(
            url,
            headers={
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "pl-PL,pl;q=0.9,sk;q=0.8,en;q=0.7",
                "Referer": "https://www.carfrance24.pl/",
            },
        )
        headers = {str(k).lower(): str(v) for k, v in dict(getattr(resp, "headers", {}) or {}).items()}
        text = str(getattr(resp, "text", "") or "")
        data = None
        if resp.status_code == 200:
            data = json.loads(text)
        return int(resp.status_code), data, headers, text[:240]

    def _polite_sleep(self) -> None:
        if self.delay_s <= 0:
            return
        elapsed = time.monotonic() - self._last_req_ts
        if elapsed < self.delay_s:
            time.sleep(self.delay_s - elapsed)

    def fetch_page(self, page: int, limit: int = DEFAULT_PAGE_LIMIT) -> Dict[str, Any]:
        params = {"page": int(page), "limit": int(limit)}
        last_err: Optional[Exception] = None
        for attempt in range(self.max_retries):
            self._polite_sleep()
            self._last_req_ts = time.monotonic()
            try:
                if self._use_primp:
                    status, data, hdrs, snippet = self._fetch_via_primp(page, limit)
                    if status == 200 and isinstance(data, dict):
                        return data
                    last_err = RuntimeError(
                        f"primp HTTP {status} (server={hdrs.get('server')}, cf-mitigated={hdrs.get('cf-mitigated')}, cf-ray={hdrs.get('cf-ray')})"
                    )
                    wait = min(60.0, (2 ** attempt) * 2.0)
                    LOG.warning(
                        "Shoper(primp) page=%d HTTP %d (cf-mitigated=%s, server=%s) — pokus %d/%d, čakám %.1fs | body=%r",
                        page, status, hdrs.get("cf-mitigated"), hdrs.get("server"),
                        attempt + 1, self.max_retries, wait, snippet[:140],
                    )
                    time.sleep(wait)
                    continue

                resp = self.session.get(self.base_url, params=params, timeout=self.timeout_s)
                if resp.status_code == 200:
                    return resp.json()
                if resp.status_code == 403:
                    cf_mit = resp.headers.get("cf-mitigated")
                    srv = resp.headers.get("server")
                    cf_ray = resp.headers.get("cf-ray")
                    LOG.warning(
                        "Shoper page=%d HTTP 403 (server=%s, cf-mitigated=%s, cf-ray=%s) — skúšam primp TLS fallback | body=%r",
                        page, srv, cf_mit, cf_ray, (resp.text or "")[:140],
                    )
                    status, data, hdrs, snippet = self._fetch_via_primp(page, limit)
                    if status == 200 and isinstance(data, dict):
                        self._use_primp = True
                        return data
                    last_err = RuntimeError(
                        f"HTTP 403 (requests: cf-mitigated={cf_mit}; primp: status={status}, cf-mitigated={hdrs.get('cf-mitigated')}, cf-ray={hdrs.get('cf-ray')})"
                    )
                    wait = min(60.0, (2 ** attempt) * 2.0)
                    LOG.warning(
                        "Shoper(primp) page=%d po 403 vrátil HTTP %d (cf-mitigated=%s) — pokus %d/%d, čakám %.1fs | body=%r",
                        page, status, hdrs.get("cf-mitigated"), attempt + 1, self.max_retries, wait, snippet[:140],
                    )
                    time.sleep(wait)
                    continue
                if resp.status_code in (429, 500, 502, 503, 504):
                    last_err = RuntimeError(f"HTTP {resp.status_code}")
                    wait = min(60.0, (2 ** attempt) * 2.0)
                    LOG.warning(
                        "Shoper page=%d HTTP %d — pokus %d/%d, čakám %.1fs",
                        page, resp.status_code, attempt + 1, self.max_retries, wait,
                    )
                    time.sleep(wait)
                    continue
                resp.raise_for_status()
            except (requests.RequestException, ValueError, Exception) as exc:
                last_err = exc
                wait = min(60.0, (2 ** attempt) * 2.0)
                LOG.warning(
                    "Shoper page=%d chyba (%s) — pokus %d/%d, čakám %.1fs",
                    page, exc, attempt + 1, self.max_retries, wait,
                )
                time.sleep(wait)
        raise RuntimeError(f"Nepodarilo sa stiahnuť Shoper stranu {page}: {last_err}")


# ---------------------------------------------------------------------------
# WooCommerce Client (with shop_guard & category resolution)
# ---------------------------------------------------------------------------
class WooClient:
    def __init__(self, url: str, key: str, secret: str) -> None:
        self.base_url = url.rstrip("/")
        self.auth = (key, secret)
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "smartgaraz-carfrance24-bot/1.0"})
        self._cat_cache: Dict[Tuple[str, int], int] = {}

    @classmethod
    def from_env(cls) -> "WooClient":
        url = os.environ.get("WC_URL", "").strip()
        key = os.environ.get("WC_CONSUMER_KEY", "").strip()
        secret = os.environ.get("WC_CONSUMER_SECRET", "").strip()
        if not (url and key and secret):
            raise RuntimeError("Chýbajú WC_URL / WC_CONSUMER_KEY / WC_CONSUMER_SECRET")
        return cls(url, key, secret)

    def _req(self, method: str, endpoint: str, **kwargs: Any) -> Any:
        shop_guard.wait_if_slow()
        url = f"{self.base_url}/wp-json/wc/v3/{endpoint.lstrip('/')}"
        for attempt in range(4):
            try:
                resp = self.session.request(method, url, auth=self.auth, timeout=90, **kwargs)
                if resp.status_code in (200, 201):
                    return resp.json()
                if resp.status_code in (429, 500, 502, 503, 504, 508):
                    wait = min(120.0, (2 ** attempt) * 5.0)
                    LOG.warning("WC %s %s HTTP %d — čakám %.0fs", method, endpoint, resp.status_code, wait)
                    time.sleep(wait)
                    continue
                raise RuntimeError(f"WC {method} {endpoint} HTTP {resp.status_code}: {resp.text[:300]}")
            except requests.RequestException as exc:
                if attempt == 3:
                    raise
                time.sleep((2 ** attempt) * 3.0)
                LOG.warning("WC %s %s sieťová chyba: %s", method, endpoint, exc)
        raise RuntimeError(f"WC {method} {endpoint} zlyhalo po opakovaniach")

    def ensure_category_path(self, path: Sequence[str]) -> List[Dict[str, int]]:
        parent_id = 0
        ids: List[Dict[str, int]] = []
        for name in path:
            key = (name.strip().lower(), parent_id)
            if key in self._cat_cache:
                cat_id = self._cat_cache[key]
            else:
                found = self._req(
                    "GET",
                    "products/categories",
                    params={"search": name, "parent": parent_id, "per_page": 50},
                )
                cat_id = 0
                for row in found or []:
                    if str(row.get("name") or "").strip().lower() == name.strip().lower() and int(row.get("parent") or 0) == parent_id:
                        cat_id = int(row["id"])
                        break
                if not cat_id:
                    try:
                        created = self._req("POST", "products/categories", json={"name": name, "parent": parent_id})
                        cat_id = int(created["id"])
                    except (RuntimeError, requests.HTTPError) as exc:
                        body = ""
                        resp_obj = getattr(exc, "response", None)
                        if resp_obj is not None:
                            body = getattr(resp_obj, "text", "") or ""
                        err_text = f"{exc} {body}"
                        m = re.search(r'"(?:resource_id|term_id)"\s*:\s*(\d+)', err_text)
                        if "term_exists" not in err_text or not m:
                            raise
                        cat_id = int(m.group(1))
                self._cat_cache[key] = cat_id
            ids.append({"id": cat_id})
            parent_id = cat_id
        return ids

    def find_products_by_skus(self, skus: Sequence[str]) -> Dict[str, int]:
        if not skus:
            return {}
        out: Dict[str, int] = {}
        for i in range(0, len(skus), 50):
            chunk = skus[i : i + 50]
            rows = self._req("GET", "products", params={"sku": ",".join(chunk), "per_page": 100})
            for row in rows or []:
                s = str(row.get("sku") or "").strip()
                if s and row.get("id"):
                    out[s] = int(row["id"])
        return out

    def batch_upsert(self, create: List[Dict[str, Any]], update: List[Dict[str, Any]]) -> Dict[str, Any]:
        body: Dict[str, Any] = {}
        if create:
            body["create"] = create
        if update:
            body["update"] = update
        if not body:
            return {"create": [], "update": []}
        return self._req("POST", "products/batch", json=body)


# ---------------------------------------------------------------------------
# Atomic state persistence
# ---------------------------------------------------------------------------
def default_state() -> Dict[str, Any]:
    return {
        "next_page": 1,
        "total_pages": 0,
        "sync_next_page": 1,
        "sku_to_wc_id": {},
        "last_run_at": "",
        "stats": {
            "imported": 0,
            "updated": 0,
            "skipped_oos": 0,
            "set_oos": 0,
        },
    }


def load_state(path: Path = STATE_PATH) -> Dict[str, Any]:
    if not path.exists():
        return default_state()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        st = default_state()
        st.update(data if isinstance(data, dict) else {})
        if not isinstance(st.get("sku_to_wc_id"), dict):
            st["sku_to_wc_id"] = {}
        return st
    except (OSError, ValueError) as exc:
        LOG.warning("Poškodený stavový súbor %s (%s) — začínam čistý stav", path, exc)
        return default_state()


def save_state_atomic(state: Dict[str, Any], path: Path = STATE_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    state["last_run_at"] = datetime.now(timezone.utc).isoformat()
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# Import & Stock Sync runners
# ---------------------------------------------------------------------------
def run_import(
    client: ShoperClient,
    wc: Optional[WooClient],
    state: Dict[str, Any],
    *,
    pln_eur_rate: float,
    limit: int = 0,
    batch_size: int = 20,
    max_minutes: float = 65.0,
    start_page: int = 0,
    dry_run: bool = False,
    status: str = "draft",
    state_path: Path = STATE_PATH,
) -> Dict[str, Any]:
    deadline = time.monotonic() + max(1.0, float(max_minutes)) * 60.0
    page = start_page if start_page > 0 else max(1, int(state.get("next_page") or 1))
    collected: List[Dict[str, Any]] = []
    skipped_oos = 0
    created_count = 0
    updated_count = 0
    pages_processed = 0

    pending_records: List[Dict[str, Any]] = []
    indexnow_urls: List[str] = []

    def _flush_batch() -> None:
        nonlocal created_count, updated_count, pending_records
        if not pending_records or dry_run or wc is None:
            pending_records = []
            return
        skus = [r["sku"] for r in pending_records]
        known_map = dict(state.get("sku_to_wc_id") or {})
        missing_skus = [s for s in skus if s not in known_map]
        if missing_skus:
            known_map.update(wc.find_products_by_skus(missing_skus))

        to_create: List[Dict[str, Any]] = []
        to_update: List[Dict[str, Any]] = []
        for rec in pending_records:
            payload = dict(rec["wc_payload"])
            payload["categories"] = wc.ensure_category_path(rec["sk_category_path"])
            wc_id = known_map.get(rec["sku"])
            if wc_id:
                payload["id"] = int(wc_id)
                payload.pop("status", None)
                to_update.append(payload)
            else:
                to_create.append(payload)

        res = wc.batch_upsert(to_create, to_update)
        for row in list(res.get("create") or []) + list(res.get("update") or []):
            u = indexnow_ping.url_from_wc_row(row)
            if u:
                indexnow_urls.append(u)
        for row in res.get("create") or []:
            if row.get("sku") and row.get("id"):
                state["sku_to_wc_id"][str(row["sku"])] = int(row["id"])
                created_count += 1
        for row in res.get("update") or []:
            if row.get("sku") and row.get("id"):
                state["sku_to_wc_id"][str(row["sku"])] = int(row["id"])
                updated_count += 1
        pending_records = []

    while True:
        if time.monotonic() >= deadline:
            LOG.info("Časový limit %.1f min dosiahnutý na strane %d", max_minutes, page)
            break
        if not dry_run and shop_guard.maintenance_on():
            LOG.warning("Maintenance mód na shope — zastavujem import na strane %d", page)
            break

        data = client.fetch_page(page, limit=DEFAULT_PAGE_LIMIT)
        total_pages = int(data.get("pages") or 0)
        items = data.get("list") or []
        state["total_pages"] = total_pages
        pages_processed += 1

        if not items:
            state["next_page"] = 1
            break

        for item in items:
            if not is_in_stock(item):
                skipped_oos += 1
                continue
            rec = build_product_record(item, pln_eur_rate=pln_eur_rate, status=status)
            collected.append(rec)
            pending_records.append(rec)
            if len(pending_records) >= batch_size:
                _flush_batch()
            if limit > 0 and len(collected) >= limit:
                break

        _flush_batch()

        if limit > 0 and len(collected) >= limit:
            state["next_page"] = page + 1 if (total_pages == 0 or page < total_pages) else 1
            break

        if total_pages > 0 and page >= total_pages:
            state["next_page"] = 1
            break

        page += 1
        state["next_page"] = page
        if not dry_run:
            state["stats"]["imported"] = int(state["stats"].get("imported", 0)) + created_count
            state["stats"]["updated"] = int(state["stats"].get("updated", 0)) + updated_count
            state["stats"]["skipped_oos"] = int(state["stats"].get("skipped_oos", 0)) + skipped_oos
            save_state_atomic(state, state_path)

    if not dry_run:
        save_state_atomic(state, state_path)

    indexnow_sent = 0
    if not dry_run and indexnow_urls:
        indexnow_sent = indexnow_ping.submit(indexnow_urls)

    return {
        "mode": "import",
        "dry_run": dry_run,
        "indexnow_sent": indexnow_sent,
        "pages_processed": pages_processed,
        "next_page": state["next_page"],
        "total_pages": state["total_pages"],
        "processed_in_stock": len(collected),
        "skipped_oos": skipped_oos,
        "created": created_count,
        "updated": updated_count,
        "records": collected,
    }


def run_sync_stock(
    client: ShoperClient,
    wc: Optional[WooClient],
    state: Dict[str, Any],
    *,
    pln_eur_rate: float,
    limit: int = 0,
    batch_size: int = 20,
    max_minutes: float = 65.0,
    start_page: int = 0,
    dry_run: bool = False,
    state_path: Path = STATE_PATH,
) -> Dict[str, Any]:
    """Synchronizuje stav skladu (Brak towaru → outofstock) a ceny importovaných produktov."""
    deadline = time.monotonic() + max(1.0, float(max_minutes)) * 60.0
    page = start_page if start_page > 0 else max(1, int(state.get("sync_next_page") or 1))
    sku_to_wc_id: Dict[str, int] = dict(state.get("sku_to_wc_id") or {})

    updates_buffer: List[Dict[str, Any]] = []
    set_oos = 0
    set_instock = 0
    checked = 0
    pages_processed = 0
    sample_changes: List[Dict[str, Any]] = []

    def _flush() -> None:
        nonlocal updates_buffer
        if not updates_buffer or dry_run or wc is None:
            updates_buffer = []
            return
        wc.batch_upsert([], updates_buffer)
        updates_buffer = []

    while True:
        if time.monotonic() >= deadline:
            break
        if not dry_run and shop_guard.maintenance_on():
            break

        data = client.fetch_page(page, limit=DEFAULT_PAGE_LIMIT)
        total_pages = int(data.get("pages") or 0)
        items = data.get("list") or []
        pages_processed += 1
        if not items:
            state["sync_next_page"] = 1
            break

        page_skus = [f"{SKU_PREFIX}{it.get('id')}" for it in items if it.get("id")]
        unknown_skus = [s for s in page_skus if s not in sku_to_wc_id]
        if unknown_skus and not dry_run and wc is not None:
            found = wc.find_products_by_skus(unknown_skus)
            sku_to_wc_id.update(found)
            state["sku_to_wc_id"].update(found)

        for item in items:
            pid = str(item.get("id") or "").strip()
            if not pid:
                continue
            sku = f"{SKU_PREFIX}{pid}"
            in_stock = is_in_stock(item)
            checked += 1

            wc_id = sku_to_wc_id.get(sku)
            if not wc_id and not dry_run:
                continue

            if not in_stock:
                set_oos += 1
                upd: Dict[str, Any] = {
                    "id": wc_id or 0,
                    "stock_status": "outofstock",
                    "meta_data": [
                        {"key": "_sg_avail", "value": "na"},
                        {"key": "_sg_avail_src", "value": "Carfrance24 PL: Brak towaru"},
                        {"key": "_sg_avail_oos", "value": "1"},
                    ],
                }
                updates_buffer.append(upd)
                if len(sample_changes) < 20:
                    sample_changes.append({"sku": sku, "stock_status": "outofstock"})
            else:
                set_instock += 1
                pln_gross = extract_pln_gross(item)
                eur_nc = round(pln_gross / pln_eur_rate, 2) if pln_gross > 0 else 0.0
                cond = detect_condition(
                    str(item.get("name") or "").strip(),
                    str(item.get("shortDescription") or "").strip(),
                )
                priced = calculate_retail(eur_nc, supplier=SUPPLIER_SLUG, sku=sku, condition=cond)
                upd = {
                    "id": wc_id or 0,
                    "stock_status": "instock",
                    "regular_price": f"{priced.retail_price:.2f}",
                    "meta_data": [
                        {"key": "_cost_price", "value": f"{eur_nc:.2f}"},
                        {"key": "_cost_price_pln", "value": f"{pln_gross:.2f}"},
                        {"key": "_pln_eur_rate", "value": f"{pln_eur_rate:.4f}"},
                        {"key": "_sg_avail", "value": "eu"},
                        {"key": "_sg_avail_oos", "value": "0"},
                    ],
                }
                updates_buffer.append(upd)
                if len(sample_changes) < 20:
                    sample_changes.append({"sku": sku, "stock_status": "instock", "eur_retail": priced.retail_price})

            if len(updates_buffer) >= batch_size:
                _flush()
            if limit > 0 and checked >= limit:
                break

        _flush()
        if limit > 0 and checked >= limit:
            state["sync_next_page"] = page + 1 if (total_pages == 0 or page < total_pages) else 1
            break
        if total_pages > 0 and page >= total_pages:
            state["sync_next_page"] = 1
            break
        page += 1
        state["sync_next_page"] = page
        if not dry_run:
            state["stats"]["set_oos"] = int(state["stats"].get("set_oos", 0)) + set_oos
            save_state_atomic(state, state_path)

    if not dry_run:
        save_state_atomic(state, state_path)

    return {
        "mode": "sync-stock",
        "dry_run": dry_run,
        "pages_processed": pages_processed,
        "sync_next_page": state["sync_next_page"],
        "checked": checked,
        "set_oos": set_oos,
        "set_instock": set_instock,
        "sample_changes": sample_changes,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Carfrance24.pl (Shoper) → SMARTgaráž.sk importér a sync skladu")
    ap.add_argument("--mode", choices=("import", "sync-stock"), default="import")
    ap.add_argument("--dry-run", action="store_true", help="Bez zápisu do WooCommerce a bez prepisu stavového súboru")
    ap.add_argument("--dry-run-out", default="", help="Cesta k JSON súboru pre uloženie výstupu z --dry-run")
    ap.add_argument("--limit", type=int, default=0, help="Max počet produktov (0 = bez limitu v rámci --max-minutes)")
    ap.add_argument("--batch-size", type=int, default=20, help="Veľkosť WC batch dávky")
    ap.add_argument("--max-minutes", type=float, default=65.0, help="Časový rozpočet behu v minútach")
    ap.add_argument("--start-page", type=int, default=0, help="Začať od konkrétnej strany (0 = pokračovať zo stavu)")
    ap.add_argument("--delay", type=float, default=1.0, help="Pauza medzi požiadavkami na Shoper webapi (s)")
    ap.add_argument("--status", choices=("draft", "publish"), default="draft", help="Stav novovytvorených WC produktov")
    ap.add_argument("--state-file", default=str(STATE_PATH), help="Cesta k stavovému JSON súboru")
    return ap


def main(argv: Optional[Sequence[str]] = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    args = build_arg_parser().parse_args(argv)
    state_path = Path(args.state_file)
    state = load_state(state_path)
    client = ShoperClient(delay_s=args.delay)

    rate, rate_source, ecb_date = fetch_ecb_pln_eur_rate(session=client.session)
    LOG.info("Kurz PLN/EUR = %.4f (zdroj=%s, dátum=%s)", rate, rate_source, ecb_date or "n/a")

    wc: Optional[WooClient] = None
    if not args.dry_run:
        wc = WooClient.from_env()

    if args.mode == "import":
        summary = run_import(
            client,
            wc,
            state,
            pln_eur_rate=rate,
            limit=args.limit,
            batch_size=args.batch_size,
            max_minutes=args.max_minutes,
            start_page=args.start_page,
            dry_run=args.dry_run,
            status=args.status,
            state_path=state_path,
        )
    else:
        summary = run_sync_stock(
            client,
            wc,
            state,
            pln_eur_rate=rate,
            limit=args.limit,
            batch_size=args.batch_size,
            max_minutes=args.max_minutes,
            start_page=args.start_page,
            dry_run=args.dry_run,
            state_path=state_path,
        )

    summary["pln_eur_rate"] = round(rate, 4)
    summary["pln_eur_rate_source"] = rate_source
    summary["pln_eur_rate_date"] = ecb_date

    if args.dry_run_out:
        out_path = Path(args.dry_run_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        LOG.info("Dry-run výstup uložený do %s", out_path)

    printable = {k: v for k, v in summary.items() if k != "records"}
    if "records" in summary:
        printable["records_count"] = len(summary["records"])
    print(json.dumps(printable, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
