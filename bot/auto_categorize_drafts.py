#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Automatické zaraďovanie kategórií konceptov SMARTgaráž (0 € / bez AI).

Rieši OBA dôvody, na ktorých stoja koncepty v promote_drafts.py:
  1. no_category   (bez kategórie alebo len dump: Auto chémia / Nezaradené / Náhradné diely)
  2. wrong_category (kategória nesedí s taxonomy.match_keyword_category)

Bezpečnostné pravidlá:
  - Načíta reálny strom kategórií priamo z WooCommerce API (nikdy nevymýšľa ID).
  - Každé navrhnuté zaradenie overí rovnakou QA logikou ako promote_drafts.py.
  - Má sanity guardrail proti známym falošným zhodám taxonomy (napr. stierač s adaptérom ≠ Servisné adaptéry & Kity).
  - Pred/pri zápise ukladá JSON zálohu (before -> after) bez cien a dodávateľských URL.
  - Šetrný zápis po dávkach (default 20 ks / batch + 1.0 s pauza) s retry/backoff.
  - Nemení stav (ostáva draft), ceny ani fotky; vyčistí len kategóriový _sg_hold_reason.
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
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests
from requests.auth import HTTPBasicAuth

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from taxonomy import match_keyword_category, repair_false_tool_category  # noqa: E402
try:
    from supplier_category_map import resolve_lkq_needle  # noqa: E402
except Exception:
    resolve_lkq_needle = lambda _s: None  # type: ignore

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(message)s",
)
LOG = logging.getLogger("auto_categorize_drafts")

# Presne rovnaké konštanty ako v promote_drafts.py
GENERIC_CATS = {
    "auto chémia",
    "nezaradené",
    "uncategorized",
    "náhradné diely",
    "ostatné",
    "iné",
}
OIL_VISC = re.compile(r"^\d+W-\d+", re.I)

ND = "Náhradné diely"
B, F, M, CH, N, R, S, V, E, K = (
    "Brzdy",
    "Filtre",
    "Motor & sanie",
    "Chladenie & kúrenie",
    "Náprava & podvozok",
    "Riadenie",
    "Spojka & prevodovka",
    "Výfuk & DPF diely",
    "Elektro & senzory",
    "Karoséria & svetlá",
)
CHEM = "Autochémia & Aditíva"
KOZ = "Autokozmetika & Detail"
DIEL = "Dielenská chémia & Údržba"
STAV = "Stavebná chémia"
OLEJ = "Motorové oleje & Kvapaliny"
ELEKTRO_PRISL = "Autoelektronika & príslušenstvo"
NARADIE = "Náradie & Vybavenie"
ENGINE_INT = "Motor – piesty, ložiská a kľuka"

META_CAT_KEYS = (
    "qparts_category",
    "_sg_supplier_category",
    "_supplier_category",
    "supplier_category",
    "_sg_category_path",
    "sg_category_path",
    "_sg_part_type",
    "category_path",
)


def _fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s or "").lower())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", s).strip()


def _clean_cat_name(name: str) -> str:
    return html.unescape(str(name or "")).replace("&amp;", "&").strip()


def is_sane_assignment(name: str, target_path: List[str]) -> bool:
    """Guardrail proti známym falošným zhodám taxonomy.py (aby sme nevložili diel do nezmyselnej kategórie)."""
    n = _fold(name)
    leaf = target_path[-1].lower()
    # Stierač s textom 'včetně adaptéru' nesmie ísť do 'Servisné adaptéry & Kity'
    if "servisné adaptéry" in leaf and re.search(r"stierac|sterac|wiper|ramienk", n):
        return False
    # Kvapalina do ostrekovačov nesmie ísť do 'Stierače'
    if leaf == "stierače" and re.search(r"kvapalin|kapalin|nemrzn|zimn\w* zmes|letn\w* zmes", n):
        return False
    # Brúsny/lamelový/rezný kotúč nesmie ísť do 'Brzdové kotúče'
    if leaf == "brzdové kotúče" and re.search(r"brusn|lamelov|rezn|diamantov|lestic|filcov|unasa", n):
        return False
    # Spojka hadicová / výfuková nesmie ísť do 'Spojkové sady'
    if "spojkové sady" in leaf and re.search(r"vyfuk|hadic|rychlospojk|vzduch", n):
        return False
    # Výfuková vlna / pružina výfuku / tlmič výfuku nesmie ísť do podvozkových Tlmiče & pružiny
    if leaf == "tlmiče & pružiny" and re.search(r"vyfuk|tlumic.{0,12}vyfuk|vln[ay] do tlumic", n):
        return False
    # Svetlomet / LED lampa nesmie ísť do Chladiace kvapaliny
    if leaf == "chladiace kvapaliny" and re.search(r"svetlomet|lampa|reflektor|\bled\b", n):
        return False
    # Výplach / aditívum / čistič nesmie ísť do Motorové oleje
    if leaf == "motorové oleje" and re.search(r"preplach|vyplach|flush|aditiv|prisad|cistic", n):
        return False
    return True


# ---------------------------------------------------------------------------
# Deterministické pravidlá (SK / CZ / PL / DE / EN)
# Poradie = priorita (špecifické pred všeobecnými; None = vedome nezaradiť).
# ---------------------------------------------------------------------------
PART_RULES: List[Tuple[str, Optional[List[str]]]] = [
    # Vedome bez kategórie (generické OE názvy bez popisu typu dielu)
    (r"^originaln[yi] d[ie]l\b.{0,20}$", None),
    (r"^originaln[yi] d[ie]l \w+ nahradn[yi] d[ie]l", None),

    # --- Výfukové spony, objímky, držiaky, spojky (PRED všeobecnými sponami/skrutkami!) ---
    (r"vyfukov\w* (spon|objimk|drziak|drzak|zaves|tesnen|spojk|trubk|rurk|pruz)|"
     r"(spona|objimka|spojka|drziak|drzak|zaves|tesnenie)\w*.{0,20}vyfuk|"
     r"\b(fa1|bosal)\b.{0,25}(spona|spojka|objimka|drziak|zaves|tesnen|pruz|kruh)", [ND, V, "Výfukové tesnenia & pružiny"]),

    # --- Náradie & Dielenské vybavenie (PRED autodielmi ako 'kotúč' / 'spojka' / 'kľúč'!) ---
    (r"momentov\w* (kluc|klic)|dynamometr", [NARADIE, "Momentové náradie"]),
    (r"lamelov\w* kotuc|brusn\w* kotuc|rezn\w* kotuc|diamantov\w* kotuc|kotuc\w* (brusn|rezn|lamelov|diamant|na kov|na drevo|na beton)|"
     r"brusn\w* papier|brusn\w* platn|brusn\w* pas|brusn\w* hubk|brusn\w* mriezk|smirg", [NARADIE, "Dielenské vybavenie"]),
    (r"pracovn\w* rukavic|nitrilov\w* rukavic|montazn\w* rukavic|ochrann\w* rukavic|\brukavice\b|"
     r"ochrann\w* okuliar|respirator|pracovn\w* (odev|nohavic|bund|obuv|topank|vest|trik|ciapk)|"
     r"ochran\w* sluch|sluchadl\w* ochrann|chranic\w* kolien", [NARADIE, "Dielenské vybavenie"]),
    (r"tip-?topol|vulkaniz|zaplat\w* (na )?pneu|ventil\w* (na )?pneu|ventil\w* bezdus|zavazi\w* (na )?kol|vyvazov\w* zavaz|"
     r"montpak|hustilk\w* pneu|manometer.{0,15}pneu|krieda na pneu|montazn\w* pasta na pneu|oprav\w* sad\w* pneu|"
     r"knota na pneu|szydlo|zavazie naklep|zavazie lepiac", [NARADIE, "Pneumatiky & disky – náradie"]),
    (r"stlacac piest|stahovak (pruzin|lozisk|capov|ramien|naboj)|vytahovak|odvzdusnovac brzd", [NARADIE, "Brzdy & podvozok – náradie"]),
    (r"kluc na olejov\w* filt|odsavack\w* olej|aretac\w* rozvod|pripravok na rozvod|vana na (vypust|olej)|zberna nadoba na olej", [NARADIE, "Motor & olej – náradie"]),
    (r"pacidl\w* na calun|stahovak list|prisavk\w* na sklo|karosarsk\w* (kladiv|lyzic|babk)|lestic\w* (kotuc|hubk|pad)|unasa\w* (kotuc|na suchy)|spachtl|tmelov\w* stierk", [NARADIE, "Karoséria & čalúnenie – náradie"]),
    (r"multimeter|skusack\w* napat|hrubkomer|endoskop|posuvn\w* meradl|mikrometer|kompresiometer|refraktometer|hustomer|"
     r"tester (bateri|brzdov|chlad|tlak)|diagnostik\w* (obd|auto|skener)", [NARADIE, "Diagnostika & meranie"]),
    (r"\bracna\b|\bracne\b|\bracnov\w*|gola sada|nastrcn\w* (kluc|klic|hlavic)|ockoploch\w* kluc|vidlicov\w* kluc|"
     r"imbusov\w* kluc|torxov\w* kluc|sada klucov|sada klicu|kluc (ockov|vidlic|trubkov|imbus|torx|nastavitel|francuz|hasak|kr[ií]zov|na koles)|"
     r"hlavica (nastrcn|uderov|torx|imbus|1/2|1/4|3/8)|predlzenie (1/2|1/4|3/8)|kardan (1/2|1/4|3/8)", [NARADIE, "Kľúče & račne"]),
    (r"hadicov\w* spon|pruzinov\w* spon|stahovaci\w* pask|viazaci\w* pask|eskapask|"
     r"skrutkovac(?!i)|sroubovak(?!i)|sada bitov|bit\w* (torx|ph|pz|imbus)|vrtak\w*|zavitnik|zavitov\w* ock|"
     r"kliest[ei]|stipack|kombina[cč]k|sikovk|nitovac|kladiv[oa]|pila\b|pilov\w* list|rezac\w* noz|olamovac\w* noz|"
     r"zvinovac\w* meter|vodovah|uholnik|ceruzk\w* tesar|popisovac|fixk\w* priemys|"
     r"zdvihak(?!.*(?:peugeot|citroen|renault|okn|oken|pouzit|originaln))|podper\w* pod auto|najazd\w* ramp|lezadl\w* pod auto|dielensk\w* vozik|kufor na narad|taska na narad|organizer|"
     r"lievik|kanister|olejnicka|maznic|pistol (ofukov|striekac|teplovzd|lepiac|nitovac|na tmel|na silikon|na pur)|"
     r"hadic\w* vzduch|rychlospojk\w* vzduch|pneumatick\w* (utahov|racn|brusk|vrtack|kladiv)|"
     r"aku (vrtack|skrutkovac|brusk|utahov|pila)|uhlov\w* brusk|priam\w* brusk|spajkovack|pajkovack|zvarack|"
     r"svietidl\w* dielensk|celovk|pracovn\w* lamp|predlzovac\w* kabel|bubon predlz|"
     r"\b(neo tools|yato|topex|graphite|rooks|vorel|sata|hogert|beta tools|ks tools|knipex|wera|wiha|bahco|stanley|gedore)\b", [NARADIE, "Dielenské vybavenie"]),

    # --- ROMIX a karosárske príchytky / klipy ---
    (r"\bromix\b|prichytk\w* (calun|tapac|dver|narazn|blatn|podbeh|list|interier|kryt|izolac|koberc|tesnen)|"
     r"klip\w*.{0,25}(interier|podlah|oplast|obloz|calun|vypln|tapac|dver|blatn|podbeh|narazn)", [ND, K, "Interiér & obloženie"]),

    # --- Autoelektronika & príslušenstvo (AMIO, KEETEC, doplnky) ---
    (r"parkovac\w* senzor|parkovac\w* snimac|snimac,? parkovac|\bpdc\b|czujnik parkow|parksensor", [ELEKTRO_PRISL, "Parkovacie senzory"]),
    (r"cuvaci\w* kamer|parkovaci\w* kamer", [ELEKTRO_PRISL, "Parkovacie kamery"]),
    (r"autokamer|dashcam|palubn\w* kamer", [ELEKTRO_PRISL, "Autokamery"]),
    (r"nabijack\w* (autobater|bater|do auta|usb)|startovaci\w* (kabel|kabl|zdroj|powerbank|booster)|"
     r"menic napat|invertor|autozasuvk|rozdvojk\w* do auta|usb (adapter|nabijack|zasuvk)", [ELEKTRO_PRISL, "Nabíjanie & napájanie"]),
    (r"vystrazn\w* (majak|svetl|trojuholnik)|led (rampa|pracovn\w* svetl|pasik|modul)|denne svietenie led", [ELEKTRO_PRISL, "Osvetlenie & výstražné svetlá"]),
    (r"zmrstovaci\w* buzir|izolacn\w* pask|konektor\w* (faston|vidlick|ockov|spojovac)|kabelov\w* ok[oa]|poistkov\w* puzdr", [ELEKTRO_PRISL, "Inštalačný materiál"]),
    (r"drziak (mobil|telefon)|autokoberc|gumov\w* rohoz|vanick\w* do kufr|potah\w* (sedad|volant)|"
     r"slnecn\w* clon|osviezovac|vona do auta|skrabk\w* na lad|metlick\w* na sneh|snehov\w* retaz|"
     r"lekarnick\w* do auta|reflexn\w* vest|tazn\w* lano(?!.*brzd)|upinaci\w* popruh|gurtna|pavuk na batoz|"
     r"klakson|hukack|antena do auta|podlozk\w* pod spz|ramik (spz|ecv)|krytk\w* (ventil|skrutiek kolies)|puklic", [ELEKTRO_PRISL, "Komfort & doplnky"]),

    # --- Čistý spojovací materiál bez kontextu dielu -> vedome bez kategórie ---
    (r"\b(skrutka|sroub|matica|matice|podlozka|nit|sruba|nakretka|podkladka)\b(?!.*(brzd|kol|vypust|odvzdus|ventil|hlav|olej|koles|vyfuk))", None),

    # --- Svetlá (pred zrkadlami kvôli smerovkám v zrkadle) ---
    (r"blikac|smerov[ey] svet|smerovk|odrazk|denne svetlo|denni svic|svetlomet|hlavn\w* svetl|zadn\w* svetl|"
     r"koncov\w* svetl|hmlov|mlhov|\bsvetlo\b|\bsvetla\b|osvetleni|osvetlenie|\blampa\b|"
     r"reflektor|kierunkowskaz|swiatl[oa]|scheinwerfer|ruckleucht|headlight|taillight|fog light", [ND, K, "Svetlomety & svetlá"]),
    (r"zrkadl|zrcatk|zpetn\w* zrc|lusterk|spiegel|mirror|sklo zrkadl|kryt zrkadl", [ND, K, "Spätné zrkadlá"]),
    (r"stierac|sterac|stieraci|wiper|aerotwin|\btwin \d+|wycieraczk|wischblatt|scheibenwisch|ramienk\w* stierac|ostrekovac\w* (skl|svetl|trysk|cerpadl)", [ND, K, "Stierače"]),
    (r"\b\d{2,3} ?ah\b|akumulator|autobateri|startovaci bateri|\bbateria\b|\bbaterie\b|autobatterie|car battery", [ND, E, "Autobatérie"]),

    # --- Brzdy ---
    (r"(prislusenstv|sada prislus|montaz\w* dil|pruzin).{0,40}(celist|celust)", [ND, B, "Bubnové brzdy & čeluste"]),
    (r"(prislusenstv|sada prislus).{0,40}(desti|dosti|klock)", [ND, B, "Brzdové doštičky"]),
    (r"cidlo opotreb|snimac opotreb|indikator\\w* opotreb|varovny kontakt|vystrazny kontakt|kontakt opotreb|czujnik zuzycia|warnkontakt|wear sensor", [ND, B, "ABS senzory & čidlá"]),
    (r"brzdov\w* (desti|dosti)|\bdesticky\b|\bdosticky\b|sada brzdovych (desti|dosti)|klock\w* hamulc|bremsbelag|brake pad", [ND, B, "Brzdové doštičky"]),
    (r"brzdov\w* kotou|brzdov\w* kotuc|\bkotouc\w* brzd|tarcz\w* hamulc|bremsscheib|brake disc|brake rotor", [ND, B, "Brzdové kotúče"]),
    (r"(prachov\w*|kryc\w*|ochrann\w*) (stit|plech).{0,20}brzd|stit,? brzd|oslona tarcz|ankerblech", [ND, B, "Brzdové kotúče"]),
    (r"strmen|trmen|zacisk hamulc|bremssattel|brake caliper|odvzdusn\w* (sroub|ventil|skrutk)|odvetr\w* (sroub|ventil)|ventilacn\w* skrutk|(pist|piest)\w*.{0,25}brzd|brzd\w*.{0,25}(pist|piest)", [ND, B, "Brzdové strmene"]),
    (r"brzdov\w* (hadic|rurk|trubk|potrub)|hadick\w* brzd|hlavn\w* brzdov\w* val|kolov\w* brzdov\w* val|"
     r"brzdov\w* valec|brzdov\w* valc|valec kolov\w* brzd|brzd\.? hadic|(nadob|nadrz|nadrzk)\w*.{0,20}brzd|"
     r"regulator brzd\w* (sily|tlaku)|posilnovac brzd|posilovac brzd|przewod hamulc|cylinderek hamulc|pompa hamulc|bremsschlauch|radbremszyl|brake hose", [ND, B, "Brzdové hadice & valčeky"]),
    (r"celist|celust|brzdov\w* bub|\bbuben\b|bubnov|szczek\w* hamulc|beben hamulc|bremstrommel|bremsback|brake shoe|brake drum", [ND, B, "Bubnové brzdy & čeluste"]),
    (r"lank\w*.{0,20}brzd|lano.{0,25}brzd|brzdov\w* (lank|lano|kabel)|parkovac\w* brzd|"
     r"rucn\w* brzd|park\.? ?brzd|park s taznym|linka hamulc|handbremsseil|handbrake cable", [ND, B, "Ručná brzda & laná"]),
    (r"\babs\b|snimac otac|snimac pocet otac|otackov\w* (snimac|senzor|cidl)|snimac,? pocet|czujnik abs|raddrehzahl|wheel speed sensor", [ND, E, "ABS / otáčkové senzory"]),

    # --- Filtre ---
    (r"olejov\w* filt|filtr\w* olej|filter olej|oil filter|olfilter", [ND, F, "Olejové filtre"]),
    (r"kabinov\w* filt|filt\w* kabin|vnutorn\w* (vzduch|priestor)|vnitrni prostor|pylov|pelov|filtr,? vzduch vnitr|filter,? vnutorny|filtr kabin|innenraumfilter|cabin filter|pollen filter", [ND, F, "Kabínové filtre"]),
    (r"vzduchov\w* filt|vzduchoveho filtr|filt\w* vzduch|vlozka vzduch|filtr powietrza|luftfilter|air filter", [ND, F, "Vzduchové filtre"]),
    (r"palivov\w* filt|naftov\w* filt|filt\w* (paliv|naft)|filtr paliwa|kraftstofffilter|fuel filter", [ND, F, "Palivové filtre"]),
    (r"vysousec|vysusovac|susic|susicka klim|osuszacz klim|trockner klim", [ND, F, "Filter sušiča klimatizácie"]),
    (r"hydraul\w* filt|filtr\w*.{0,20}automat|prevodov\w* filt|filtr prevodov|filtr skrzyn", [ND, F, "Hydraulické / prevodové filtre"]),

    # --- Výfuk (pred tlmičmi podvozku) ---
    (r"katalyz|katalis|catalytic", [ND, V, "Katalyzátory"]),
    (r"filtr pevnych|filter pevnych|\bdpf\b|\bfap\b|filtr sazi|filter sadzi|filter castic|filtr czastek", [ND, V, "DPF / FAP filtre"]),
    (r"lambda|sonda lambda|oxygen sensor|lambdasonde", [ND, V, "Lambda sondy"]),
    (r"\bnox\b", [ND, E, "Lambda & NOx senzory"]),
    (r"(koncov|stredn|predn|zadn)\w* tlumic(?! perov)|tlumic vyfuk|tlmic vyfuk|vyfukov\w* tl[u]?mic|tlumik (koncow|srodkow|wydech)|endschalldampf|auspufftopf|muffler", [ND, V, "Tlmiče výfuku"]),
    (r"vyfuk|wydech|auspuff|exhaust|pletenec|vlnovec", [ND, V, "Výfukové tesnenia & pružiny"]),

    # --- Podvozok & náprava ---
    (r"lozisk\w* kol|lozisko kola|sada lozisk\w* kol|naboj kol|nabe kol|lozisk\w* naboj|lozysk\w* kol|piasta kol|radlager|wheel bearing|wheel hub|skrutk\w* koles|matic\w* koles|stifty koles", [ND, N, "Ložiská kolies"]),
    (r"(spojovac\w* tyc|tyc\w*|tyck\w*|spojk\w*|drzak|ulozen\w*|pouzdr\w*|silentblok\w*|guma|lacznik).{0,25}stabiliz|koppelstange|sway bar link", [ND, N, "Spojové tyče"]),
    (r"stabiliz|stabi\b", [ND, N, "Stabilizátory"]),
    (r"lozisk\w*,? pruzn\w* vzper|horn\w* uloz\w*.{0,15}(tlmic|tlumic|vzper)|uloz\w* (tlmic|tlumic|pruzn\w* vzper)|domek (tlmic|tlumic)|pruzinov\w* (misa|tanier)|miska pruzin|tanier pruzin", [ND, N, "Tlmiče & pružiny"]),
    (r"tlumic perov|tlmic perov|tlmic|tlumic|pruzin\w* (podvoz|napr)|vinut\w* pruz|pneumatick\w* pero|"
     r"vzduchov\w* pruz|ulozen\w* tlumic|doraz|prachovk\w* tlumic|horne ulozenie|lozisko ulozeni tlum|\bpruzina\b|"
     r"amortyzator|sprezyna zawiesz|stossdampfer|fahrwerksfeder|shock absorber|coil spring", [ND, N, "Tlmiče & pružiny"]),
    (r"(nosny|kloubov|gulov|zaves\w*) (klb|kloub|cep|cap)|kulov\w* cep|sworzen wahacz|traggelenk|ball joint", [ND, N, "Guľové čapy & spoje"]),
    (r"silentblok|ulozeni ramen|ulozenie ramen|pouzdro ramen|ulozeni,? ridic|ulozenie,? riad|tuleja wahacz|querlenkerlager", [ND, N, "Silentbloky"]),
    (r"rameno|ramena|ridic\w* pak|riadiac\w* rameno|vzpera napr|priecne rameno|pricne rameno|nahon\w* rameno|wahacz|querlenker|control arm|napravnic|tehlice|tehlica", [ND, N, "Ramena & čapy"]),

    # --- Riadenie ---
    (r"axialn\w* (kloub|klb|cep)|hlav\w* (pricne|priecne|spojovac)|spojovac\w* tyc|tyc riad|koncovk\w* (spojov|tyce)|"
     r"riadiac\w* tyc|koncowka drazka|drazek kierown|spurstangenkopf|spurstange|tie rod", [ND, R, "Riadiace tyče & čapy"]),
    (r"(manzet|mech|prachovk|oslona)\w*.{0,20}(riad|rizen|przekladni|lenk)", [ND, R, "Manžety riadenia"]),
    (r"hreben|prevodk\w* rizen|riadiac\w* (mechan|prevod)|rizeni$|przekladnia kierown|lenkgetriebe|steering rack", [ND, R, "Hrebene riadenia"]),
    (r"cerpadl\w* posil|servocerpad|hydraul\w* cerpadl\w*.{0,15}(riz|riad)|pompa wspomag|servopumpe|power steering pump", [ND, R, "Čerpadlá posilňovača"]),

    # --- Spojka & prevodovka ---
    (r"(manzet|mech|prachovk|oslona)\w*.{0,30}(hridel|poloos|klb|kloub|przegub|antriebswelle)", [ND, S, "Manžety poloosí"]),
    (r"hnac\w* hridel|kloubov\w* hridel|kardan|poloos|homokinet|kloub hnac|klb hnac|sada kl[ou]?bu|przegub|polos naped|antriebswelle|cv joint|drive shaft", [ND, S, "Poloosi & kĺby"]),
    (r"setrvacnik|zotrvacnik|kolo zamachow|schwungrad|flywheel", [ND, S, "Zotrvačníky"]),
    (r"(hlavn\w*|pomocn\w*|vysuvac\w*|vypinac\w*) valec,? spojk|valec,? spojk|spojkov\w* valec|"
     r"vypinac\w* lozisk|vysuvac\w* lozisk|vysouvac\w* lozisk|centraln\w* vypinac|pracovn\w* valec\w* spojk|"
     r"vypinaci valec|wysprzeglik|lozysko oporowe|ausrucklager|release bearing", [ND, S, "Vysúvacie ložiská"]),
    (r"spojk\w* sad|sada spojk|spojka komplet|zestaw sprzegl|kupplungssatz|clutch kit", [ND, S, "Spojkové sady"]),
    (r"pritlacn|lamela spojk|spojkov\w* (kotou|lamel)|kotouc spojk|tarcza sprzegl|docisk sprzegl|kupplungsscheibe", [ND, S, "Prítlačné taniere & kotúče"]),

    # --- Motor & sanie ---
    (r"(agr|egr)[ -]?ventil|ventil,? (agr|egr)|potrubi,? (agr|egr)|chladic (agr|egr)|\begr\b|skrtic|skrtiac|recirkulac|przepustnic|drosselklappe|throttle body", [ND, M, "EGR / škrtiaca klapka"]),
    (r"klinov\w* reme|drazkov\w* reme|ozuben\w* klinov|poly-?v|\b\d pk\b|\d+pk\d+|remenic|napinac\w* (reme|klin)|napinak|vratn\w* kladk|vodic\w* kladk|vodiac\w* kladk|pasek wielorowk|keilrippenriemen", [ND, M, "Klinové remene"]),
    (r"rozvod|ozuben\w* reme|napinac\w* (rem|klad|jednot)|vratn\w* klad|vodic\w* klad|retaz rozvod|rozvodov|"
     r"zdvihatk|vahadl|vackov\w* hridel|vackovy hridel|vedeni ventil|sacich ventil|vyfukov\w* ventil|sac\w* ventil|"
     r"predstihov|nastavovac vack|vodic\w* list\w*|list\w*,? vodic|vodiaca lista|list\w* (retez|retaz)|"
     r"pasek rozrzad|lancuch rozrzad|zestaw rozrzad|zahnriemen|steuerkette|timing belt|timing chain", [ND, M, "Rozvody & remene"]),
    (r"vodn\w* (cerpadl|pump)|pompa wody|wasserpumpe|water pump", [ND, M, "Vodné pumpy"]),
    (r"olejov\w* van|vana olej|vypust\w* (sroub|skrutk|zatk)|olejov\w* vypust|olejov\w* (cerpadl|pump)|"
     r"(uzaver|vicko|veko|zatka),? (plnic|olej)|plnic\w* hrdl\w* olej|olejov\w* merk|merk\w* (hladin\w* )?olej|"
     r"odmerk\w* (hladin\w* )?olej|trychtyr\w* olej|miska olejow|pompa olej|korek spust|olwanne|olpumpe", [ND, M, "Oleové pumpy & vypúšťacie skrutky"]),
    (r"(ulozen|zaves|drzak|silentblok|uchyc)\w* (motor|prevodov)|poduszka (silnik|skrzyn)|motorlager|engine mount", [ND, M, "Uloženie motora"]),
    (r"zapalovac\w* civk|zapalovac\w* ciev|zapalovac\w* modul|cewka zaplon|zundspule|ignition coil", [ND, E, "Zapaľovacie cievky"]),
    (r"svick|svieck|zhavic|swieca (zaplon|zarow)|zundkerze|gluhkerze|spark plug|glow plug", [ND, M, "Sviečky & zapaľovanie"]),
    (r"sac\w* potrub|sacie potrub|plnic\w* vzduch|turbodmychadl|turboduchadl|\bturba\b|\bturbo\b|intercooler|nasavan\w* vzduch|dmychadl|trubkov\w* modul|sac\w* (trubk|modul)|turbosprezark|turbolader", [ND, M, "Turbá & sanie"]),
    (r"vstrik|vstrek|trysk|palivov\w* (cerpadl|pump|nadrz|hadic|potrub)|dopravni cerpadl|vysokotlak|pompa paliw|wtryskiwacz|kraftstoffpumpe|einspritzdus|fuel pump|injector", [ND, M, "Palivové čerpadlá & vstreky"]),
    (r"kryt hlavy valc|veko hlavy valc|tesn\w* (veka|krytu) hlavy|odvetran\w* klikov|odvetr\w* kluk|odlucovac\w* olej|"
     r"ventil,? odvetr|hadic\w*,? (od)?vetrani klikov|(sroub|skrutk)\w*.{0,15}hlav\w* valc|protimrazov\w* zatk|mrazov\w* zatk|"
     r"tesnen|tesnic|gufer|hridelov\w* kruh|semerink|o-krouzek|krouzek tesn|uszczelk|simmering|dichtung|gasket", [ND, M, "Tesnenia motora & sania"]),
    (r"\bpist(?!ol)\w*|\bpiest(?!ol)\w*|ojnic|klikov\w* hridel|kluk\w* hriadel|hlavn\w* lozisk|lozisk\w*,? (klikov|kluk)|vlozk\w* valc|pistn\w* (krouzk|kruzk)|tlok silnika|korbowod|wal korbow|kolben|pleuel", [ND, M, ENGINE_INT]),

    # --- Chladenie & kúrenie ---
    (r"chladic oleje|olejov\w* chladic|chladic,? motorov\w* olej|chlodnica olej|olkuhler|oil cooler", [ND, CH, "Chladiče motora"]),
    (r"chladic,? chlazen|chladic motor|chladic chlad|radiator|chladic, chlad|(drzak|drziak|ulozen|ulozenie),? chladic|chlodnica wody|wasserkuhler", [ND, CH, "Chladiče motora"]),
    (r"termostat|thermostat", [ND, CH, "Termostaty"]),
    (r"elektromotor\w*.{0,30}(ventilator|chladic)|ventilator chladic|ventilator|vetrak|visko|spojka ventil|wentylator chlodn|lufter", [ND, CH, "Ventilátory & spojky"]),
    (r"(priruba|trubka|potrubi|vedeni|hadic\w*|spojk\w*) chladiv|(vedeni|hadic|potrubi|trubk|priruba|spojk)\w*.{0,25}chlad\w* (kapalin|kvapalin)|hadic\w* chlad|chladic\w* hadic|priruba chlad|waz chlodn|kuhlerschlauch", [ND, CH, "Hadice chladenia"]),
    (r"(nadrz|nadob)\w*.{0,25}chlad\w* (kapalin|kvapalin)|vyrovnav\w* nadr|expanzn\w* nadob|vyrovnavaci|(uzavirac\w* )?vicko,? (chladic(?!\w* olej)|nadrz\w* chladic|vyrovnavac)|uzaver,? (chladic|nadrz\w* chladic)|zbiorniczek wyrown|ausgleichsbehalter", [ND, CH, "Expanzné nádoby"]),
    (r"kompresor,? klim|kondenzator|klimatiz|expanzn\w* ventil|sprezarka klim|skraplacz klim|klimakompressor", [ND, CH, "Diely klimatizácie"]),
    (r"odpor,? (vnitr|ventil)|predradn\w* odpor|vymenik tepla|vymennik tepla|vyparnik|topen|kurenia|ohrivac|ventilator vnitr|nagrzewnic|warmetauscher|heater core", [ND, CH, "Kúrenie & výparníky"]),

    # --- Elektro & senzory ---
    (r"snimac otac|snimac polohy (vack|klik)|impulsn\w* snimac|senzor polohy (vack|klik)|generator impuls|czujnik polozenia wal|kurbelwellensensor|nockenwellensensor", [ND, E, "ABS / otáčkové senzory"]),
    (r"starter|spoustec|alternator|generator|regulator generat|volnobezn\w* (spojk|klad)\w* generat|rozrusznik|anlasser|lichtmaschine", [ND, E, "Štartéry & alternátory"]),
    (r"\brele\b|pojistk|poistk|przekaznik|bezpiecznik|relais|fuse", [ND, E, "Relé & poistky"]),
    (r"(snimac|cidlo|senzor|teplot)\w*.{0,25}chlad\w* (kapalin|kvapalin)|snimac teplot|cidlo teplot|cidlo,? teplot|tlakov\w* (cidl|spinac|snimac)|snimac tlak|snimac plnic|cidlo tlak|snimac,? tlak|snimac,? teplot|czujnik temperatur|czujnik cisnien|temperatursensor|drucksensor|vaha vzduchu|prietokomer|przeplywomierz|luftmassenmesser|maf sensor|spinac (brzd|spiatock|svetiel|olej)", [ND, E, "Teplotné & tlakové čidlá"]),
    (r"ridic\w* jednotk|riadiac\w* jednotk|sterownik|steuergerat", [ND, E, "Riadiace jednotky"]),
    (r"kabel|konektor|svazek|zvazok|kabelaz|kabelov|wiazka|stecker", [ND, E, "Káble & konektory"]),

    # --- Karoséria & svetlá ---
    (r"elektromotor\w*.{0,30}(okn|zvedac)|zvedac\w* okn|zdvihac\w* okn|spinac\w* (stahovan|zvedac)\w* okn|stahovan\w* okien|stahovani oken|zvedac\w* (zariz\w* )?oken|zvedaci zarizeni|okenn\w* (spinac|zvedac)|stahovac\w* (mechanizm|okn)|mechanizm\w* okn|podnosnik szyb|fensterheber|window regulator", [ND, K, "Sťahovače okien"]),
    (r"elektromotor\w*.{0,30}(sterac|stierac)|motor (sterac|stierac)", [ND, K, "Stierače"]),
    (r"plynov\w* (vzper|pruz|pist)|elektrick\w* vzper|vzpera (dveri|kufr|kapot|batozin)|vzpera,? (kufr|zavazad)|teleskopick\w* vzp|silownik klap|gasfeder|gas strut", [ND, K, "Plynové vzpery"]),
    (r"naraznik|narazn\w* (drziak|vyztuz|mriezk|spoiler|krytk)|vyztuha naraz|spoiler|difuzor|zderzak|stossstange|bumper|tazn\w* (oko|hak|zariaden)", [ND, K, "Nárazníky & držiaky"]),
    (r"mrizk|mriezk|blatnik|podbeh|lem blatn|kapot|predn\w* celo|stena chladic|prah\b|prahy\b|kryt pod motor|kryt motor|van\w* pod motor|(mask|mriez)\w*.{0,20}list|list\w*.{0,20}(mask|mriez)|blotnik|nadkole|atrapa chlodn|kotflugel|fender", [ND, K, "Blatníky & mriežky"]),
    (r"celn\w* sklo|autosklo|zadn\w* sklo|bocn\w* sklo|szyba (czolow|przedn|tyln)|windschutzscheibe", [ND, K, "Autosklá"]),
    (r"\bzamek\b|\bzamok\b|zamk|vlozka zamku|klika dveri|klucka dveri|ovladac zamku|uchyceni dver|zaves\w* dver|rukovat\w* dver|madlo dver|centraln\w* zamyk|klic|kluc|klamka|zamek drzwi|turschloss|dvere\b|obmedzovac dver", [ND, K, "Zámky & kľúče"]),
    (r"izolac\w* motorov\w* prostor|odhlucn|tlumic\w* hluku motor|izolac\w* hlukov|hlukov\w* izolac", [ND, K, "Odhlučnenie"]),
    (r"ozdobn\w*.{0,15}list|ochrann\w* list|list\w*,? (dver|blatnik|naraznik|prah|bocn|strech|okn)|bocn\w* list|klip,? (ozdob|ochran)|lisovan\w* list", [ND, K, "Nárazníky & držiaky"]),

    # --- Kvapaliny & oleje ---
    (r"kvapalin\w* do ostrekovac|kapalin\w* do ostrekovac|zmes do ostrekovac|ostrekovac\w* zmes", [KOZ, "Exteriér & umývanie"]),
    (r"nemrzn\w* kapalin|nemrzn\w* kvapalin|antifreeze|chladiac\w* kvapalin|chladici kapalin\w*(?!.{0,10}(nadrz|hadic|vedeni|priruba|trubk))|plyn chlodn|kuhlerfrostschutz", [OLEJ, "Chladiace kvapaliny"]),
    (r"brzdov\w* kapalin|brzdov\w* kvapalin|brake fluid|\bdot ?[345]\b|plyn hamulc|bremsflussigkeit", [OLEJ, "Brzdové kvapaliny"]),
    (r"prevodov\w* olej|olej.{0,15}prevodov|\batf\b|\bdsg\b|olej przekladni|getriebeol|gear oil|75w-?\d+|80w-?\d+|85w-?\d+", [OLEJ, "Prevodové oleje"]),
    (r"olej.{0,15}(posilnovac|servoriad|servo|hydraul)|\bchf\b|\bpsf\b|servool|power steering fluid", [OLEJ, "Posilňovač riadenia"]),

    # --- Autochémia, dielenská chémia, autokozmetika ---
    (r"adblue|ad blue|ad-blue|mocovin|\bscr\b|noxy", [CHEM, "AdBlue & SCR"]),
    (r"preplach|vyplach|engine flush|motor flush|engine clean|engine shampoo|cistenie motora", [CHEM, "Výplachy motora"]),
    (r"stop (strat|unik|olejov)|proti uniku|unik\w* oleja|stop leak|tesniac\w* hmot|tesnenie unik", [CHEM, "Tesnenie únikov"]),
    (r"cistic\w* (na )?retaz|retaz\w* cistic|odmastov|cistic\w* brzd|zmywacz hamulc|bremsenreiniger|brake cleaner", [DIEL, "Čističe bŕzd & Odmasťovače"]),
    (r"odhrdzov|uvolnov|wd-?40|rostloser", [DIEL, "Odhrdzovače & Uvoľňovače"]),
    (r"mazac\w* sprej|vazelin|mazivo|\bpasta\b mazac|smar\b|schmierfett|grease|medena pasta|keramicka pasta", [DIEL, "Mazivá & Pasty"]),
    (r"tmel|lepidl|silikon|silicone|kleber|adhesive|sekundov\w* lepid|epoxid|tesniac\w* tmel", [DIEL, "Tesnenia & Lepidlá"]),
    (r"sprej|aerosol|zinkov\w* sprej|farba v spreji|lak v spreji|zakladn\w* farba", [DIEL, "Aerosóly & Spreje"]),
    (r"priso?d|prisad|aditiv|additive|oktan|cetan|ceraprotect|diesel system|petrol system|common rail|cistic\w* (benzin|nafto|diesel)|system cleaner", [CHEM, "Aditíva do nafty & benzínu"]),
    (r"mikrovlakn|utierk\w* (z )?mikro|handri|uterak\w* na susen", [KOZ, "Mikrovlákno & utierky"]),
    (r"kartac|aplikator|houba|hubk\w* na umyv|stetec", [KOZ, "Detailingové náradie"]),
    (r"deironiz|cistic disk|cistic kolies|dressing.{0,15}pneu|lesk na pneu", [KOZ, "Disky & pneumatiky"]),
    (r"kokpit|cockpit|cistic koze|cistic calun", [KOZ, "Interiér"]),
    (r"vosk|lestenie|lestic|\bwax\b|polish|brusna pasta|keramick\w* (ochran|povlak)", [KOZ, "Leštenie & vosky"]),
    (r"autosampon|sampon na auto|aktivna pena|odstranovac hmyz|cistic skiel|tekute stierac|proti zahmliev|rozmrazovac", [KOZ, "Exteriér & umývanie"]),
]
_PART_RX = [(re.compile(rx), path) for rx, path in PART_RULES]


# ---------------------------------------------------------------------------
# WooCommerce helpers
# ---------------------------------------------------------------------------
def wc_creds() -> Tuple[str, HTTPBasicAuth]:
    url = (os.environ.get("WC_URL") or "").rstrip("/")
    ck = os.environ.get("WC_CONSUMER_KEY") or os.environ.get("WC_KEY")
    cs = os.environ.get("WC_CONSUMER_SECRET") or os.environ.get("WC_SECRET")
    if not all([url, ck, cs]):
        raise SystemExit("Chýba WC_URL / WC_CONSUMER_KEY / WC_CONSUMER_SECRET")
    return url, HTTPBasicAuth(ck, cs)


def req_retry(
    session: requests.Session,
    method: str,
    url: str,
    auth: HTTPBasicAuth,
    retries: int = 4,
    timeout: int = 45,
    **kwargs: Any,
) -> requests.Response:
    last_exc: Optional[Exception] = None
    for attempt in range(retries):
        try:
            r = session.request(method, url, auth=auth, timeout=timeout, **kwargs)
            if r.status_code in (429, 500, 502, 503, 504):
                wait = min(30.0, 2.0 * (2 ** attempt))
                LOG.warning("HTTP %s na %s (pokus %d/%d), čakám %.1fs", r.status_code, method, attempt + 1, retries, wait)
                time.sleep(wait)
                continue
            return r
        except requests.RequestException as exc:
            last_exc = exc
            wait = min(30.0, 2.0 * (2 ** attempt))
            LOG.warning("Sieťová chyba %s (pokus %d/%d), čakám %.1fs", type(exc).__name__, attempt + 1, retries, wait)
            time.sleep(wait)
    if last_exc:
        raise last_exc
    raise RuntimeError(f"Opakované zlyhanie HTTP na {method} {url}")


class LiveCategoryTree:
    """Živý strom kategórií načítaný priamo z WooCommerce."""

    def __init__(self, raw_cats: List[Dict[str, Any]]):
        self.by_id: Dict[int, Dict[str, Any]] = {}
        for c in raw_cats:
            cid = int(c["id"])
            self.by_id[cid] = {
                "id": cid,
                "name": _clean_cat_name(c.get("name") or ""),
                "parent": int(c.get("parent") or 0),
                "slug": str(c.get("slug") or ""),
            }
        self.path_by_id: Dict[int, List[str]] = {}
        self.id_by_path_lower: Dict[Tuple[str, ...], int] = {}
        self.ids_by_name_lower: Dict[str, List[int]] = defaultdict(list)

        for cid in self.by_id:
            path = self._build_path(cid)
            self.path_by_id[cid] = path
            key = tuple(p.lower() for p in path)
            self.id_by_path_lower[key] = cid
            self.ids_by_name_lower[path[-1].lower()].append(cid)

    def _build_path(self, cid: int) -> List[str]:
        parts: List[str] = []
        seen = set()
        cur = cid
        while cur and cur in self.by_id and cur not in seen:
            seen.add(cur)
            node = self.by_id[cur]
            parts.append(node["name"])
            cur = node["parent"]
        parts.reverse()
        return parts

    def is_valid_specific_id(self, cid: int) -> bool:
        node = self.by_id.get(cid)
        if not node:
            return False
        nm = node["name"].lower()
        return nm not in GENERIC_CATS and not nm.startswith("[orphan]")

    def resolve(self, path: Optional[List[str]]) -> Optional[Tuple[int, List[str]]]:
        """Nájde existujúce WC category ID pre cestu (nikdy nevytvára neexistujúce ID)."""
        if not path:
            return None
        clean = [_clean_cat_name(p) for p in path if _clean_cat_name(p)]
        if not clean:
            return None

        for length in range(len(clean), 0, -1):
            sub = tuple(p.lower() for p in clean[:length])
            cid = self.id_by_path_lower.get(sub)
            if cid and self.is_valid_specific_id(cid):
                return cid, self.path_by_id[cid]

        leaf = clean[-1].lower()
        cands = [cid for cid in self.ids_by_name_lower.get(leaf, []) if self.is_valid_specific_id(cid)]
        if len(cands) == 1:
            cid = cands[0]
            return cid, self.path_by_id[cid]
        if len(cands) > 1 and len(clean) >= 2:
            parent_want = clean[-2].lower()
            for cid in cands:
                full_lower = [x.lower() for x in self.path_by_id[cid]]
                if parent_want in full_lower:
                    return cid, self.path_by_id[cid]
            if clean[0].lower() == ND.lower():
                for cid in cands:
                    if self.path_by_id[cid][0].lower() == ND.lower():
                        return cid, self.path_by_id[cid]

        if len(clean) >= 2:
            mid = clean[-2].lower()
            cands2 = [cid for cid in self.ids_by_name_lower.get(mid, []) if self.is_valid_specific_id(cid)]
            if len(cands2) == 1:
                cid = cands2[0]
                return cid, self.path_by_id[cid]
        return None


def load_wc_categories(session: requests.Session, url: str, auth: HTTPBasicAuth) -> LiveCategoryTree:
    all_cats: List[Dict[str, Any]] = []
    page = 1
    while True:
        r = req_retry(
            session,
            "GET",
            f"{url}/wp-json/wc/v3/products/categories",
            auth,
            params={"per_page": 100, "page": page, "hide_empty": False},
        )
        r.raise_for_status()
        batch = r.json()
        if not batch:
            break
        all_cats.extend(batch)
        if len(batch) < 100:
            break
        page += 1
        time.sleep(0.15)
    tree = LiveCategoryTree(all_cats)
    LOG.info("Načítaných %d živých WC kategórií", len(tree.by_id))
    return tree


# ---------------------------------------------------------------------------
# QA logika identická s promote_drafts.py
# ---------------------------------------------------------------------------
def get_meta_dict(p: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for m in p.get("meta_data") or []:
        k = m.get("key")
        if k:
            out[str(k)] = m.get("value")
    return out


def get_supplier(meta: Dict[str, Any]) -> str:
    return str(meta.get("_supplier_source") or meta.get("_sg_supplier") or "unknown").strip().lower()


def get_cat_names(p: Dict[str, Any]) -> List[str]:
    return [_clean_cat_name(c.get("name") or "") for c in (p.get("categories") or []) if c.get("name")]


def expected_by_promote(name: str, sku: str, src: str) -> Optional[List[str]]:
    if src in ("ideo", "tss"):
        return None
    raw = {"name": name, "sku": sku, "brand": "", "description": ""}
    return match_keyword_category(raw)


def check_category_qa(name: str, sku: str, src: str, cats: List[str]) -> Optional[str]:
    specific = [c for c in cats if c.lower() not in GENERIC_CATS and not c.lower().startswith("[orphan]")]
    if not specific:
        return "no_category"
    expected = expected_by_promote(name, sku, src)
    if not expected:
        return None
    ok = any((node in cats) or any(node in c or c in node for c in cats) for node in expected)
    if not ok and expected[0].startswith("Motorové oleje") and any(OIL_VISC.match(c) for c in cats):
        ok = True
    if not ok and "Autobatérie" in cats and re.search(r"batéri|akumul", name, re.I):
        ok = True
    return None if ok else "wrong_category"


def match_regex_rules(text: str) -> Optional[List[str]]:
    n = _fold(text)
    if not n:
        return None
    for rx, path in _PART_RX:
        if rx.search(n):
            return list(path) if path else None
    return None


def classify_product(
    p: Dict[str, Any],
    meta: Dict[str, Any],
    src: str,
    reason: str,
    tree: LiveCategoryTree,
) -> Tuple[Optional[Tuple[int, List[str]]], str]:
    name = str(p.get("name") or "").strip()
    sku = str(p.get("sku") or "").strip()
    brand = str(meta.get("_sg_brand") or meta.get("brand") or "").strip()

    def _accept(candidate_path: Optional[List[str]], layer: str) -> Optional[Tuple[Tuple[int, List[str]], str]]:
        resolved = tree.resolve(candidate_path)
        if not resolved:
            return None
        cid, full_path = resolved
        if not is_sane_assignment(name, full_path):
            return None
        if check_category_qa(name, sku, src, [full_path[-1]]) is not None:
            return None
        return (cid, full_path), layer

    # 1. Pre wrong_category: presne čo očakáva promote_drafts, ale cez sanity guardrail
    exp = expected_by_promote(name, sku, src)
    if exp:
        hit = _accept(exp, "taxonomy_expected")
        if hit:
            return hit

    if reason == "wrong_category":
        rpath = match_regex_rules(name)
        hit = _accept(rpath, "regex_for_wrong")
        if hit:
            return hit
        return None, "wrong_guarded_or_unresolvable"

    # 2. Pre no_category:
    # Layer 1: Rozšírené deterministické regex pravidlá na názov (presnejšie pre náradie/výfuky/diely)
    rpath = match_regex_rules(name)
    if rpath:
        hit = _accept(rpath, "regex_name")
        if hit:
            return hit

    # Layer 2: taxonomy.match_keyword_category (s brand)
    if brand:
        tpath = match_keyword_category({"name": name, "sku": sku, "brand": brand, "description": ""})
        hit = _accept(tpath, "taxonomy_brand")
        if hit:
            return hit

    # Layer 3: Supplier category meta polia
    for mk in META_CAT_KEYS:
        val = meta.get(mk)
        if not val:
            continue
        if isinstance(val, list):
            hit = _accept([str(x) for x in val], f"meta_path:{mk}")
            if hit:
                return hit
            val_str = " ".join(str(x) for x in val)
        else:
            val_str = str(val).strip()
        if not val_str:
            continue
        lkq_p = resolve_lkq_needle(val_str)
        if lkq_p:
            hit = _accept(lkq_p, f"meta_lkq:{mk}")
            if hit:
                return hit
        tp = match_keyword_category({"name": val_str, "sku": "", "brand": "", "description": ""})
        if tp:
            hit = _accept(tp, f"meta_tax:{mk}")
            if hit:
                return hit
        rp = match_regex_rules(val_str)
        if rp:
            hit = _accept(rp, f"meta_rx:{mk}")
            if hit:
                return hit

    # Layer 4: Bezpečný fallback na short_description
    short_desc = str(p.get("short_description") or "").strip()
    if short_desc and len(short_desc) < 800:
        clean_sd = re.sub(r"<[^>]+>", " ", short_desc)
        tp_sd = match_keyword_category({"name": name, "sku": sku, "brand": "", "short_description": clean_sd, "description": ""})
        if tp_sd:
            hit = _accept(tp_sd, "taxonomy_short_desc")
            if hit:
                return hit

    return None, "unmatched"


def clean_hold_reason(old_reason: str) -> str:
    if not old_reason:
        return ""
    tokens = [t.strip() for t in str(old_reason).split(",") if t.strip()]
    drop = {"no_category", "wrong_category", "nejasná kategória", "nejasna kategoria"}
    kept = [t for t in tokens if t.lower() not in drop]
    return ",".join(kept)


def iter_drafts(
    session: requests.Session,
    url: str,
    auth: HTTPBasicAuth,
    page_sleep: float,
    scan_limit: int,
):
    page = 1
    seen = 0
    fields = "id,name,sku,status,categories,short_description,meta_data"
    while True:
        r = req_retry(
            session,
            "GET",
            f"{url}/wp-json/wc/v3/products",
            auth,
            params={
                "status": "draft",
                "per_page": 100,
                "page": page,
                "orderby": "id",
                "order": "desc",
                "_fields": fields,
            },
        )
        r.raise_for_status()
        items = r.json()
        if not items:
            break
        for it in items:
            yield it
            seen += 1
            if scan_limit and seen >= scan_limit:
                return
        if len(items) < 100:
            break
        page += 1
        if page % 25 == 0:
            LOG.info("Načítaných %d konceptov (strana %d)...", seen, page)
        if page_sleep > 0:
            time.sleep(page_sleep)



def tools_category_ids(tree: LiveCategoryTree) -> set:
    ids = set()
    for cid, path in tree.path_by_id.items():
        if path and path[0].lower() == NARADIE.lower():
            ids.add(cid)
    return ids


def product_in_tools(p: Dict[str, Any], tool_ids: set) -> bool:
    for c in p.get("categories") or []:
        try:
            if int(c.get("id")) in tool_ids:
                return True
        except Exception:
            pass
    names = [x.lower() for x in get_cat_names(p)]
    tool_names = {
        "náradie & vybavenie", "diagnostika & meranie", "kľúče & račne", "momentové náradie",
        "brzdy & podvozok – náradie", "motor & olej – náradie",
        "karoséria & čalúnenie – náradie", "pneumatiky & disky – náradie",
        "dielenské vybavenie", "etikety & označenie", "servisné adaptéry & kity",
    }
    return any(n in tool_names for n in names)


def iter_status_products(session, url, auth, status: str, page_sleep: float, category_id=None):
    page = 1
    fields = "id,name,sku,status,categories,short_description,meta_data"
    while True:
        params = {
            "status": status,
            "per_page": 100,
            "page": page,
            "orderby": "id",
            "order": "desc",
            "_fields": fields,
        }
        if category_id:
            # WooCommerce filter: len produkty v danej kategórii (vrátane podkategórií)
            params["category"] = str(int(category_id))
        r = req_retry(
            session, "GET", f"{url}/wp-json/wc/v3/products", auth,
            params=params,
        )
        r.raise_for_status()
        items = r.json()
        if not items:
            break
        for it in items:
            yield it
        if len(items) < 100:
            break
        page += 1
        if page_sleep > 0:
            time.sleep(page_sleep)


VERIFY_NEEDLES = [
    "kluc p 308 508",
    "98004801zd",
    "kluc peugeot 2008",
    "skrutkovaci kryt",
    "sencom",
    "1607115280",
    "zdvihak peugeot",
]


def audit_tools(args) -> int:
    """Vyčistí falošné diely z Náradie & Vybavenie (publish + draft)."""
    apply = bool(args.apply and not args.dry_run)
    url, auth = wc_creds()
    session = requests.Session()
    tree = load_wc_categories(session, url, auth)
    tool_ids = tools_category_ids(tree)
    LOG.info("Kategórie vetvy Náradie & Vybavenie: %d", len(tool_ids))

    checked = Counter()
    moved = Counter()
    unresolved = []
    samples = []
    backup_records = []
    pending_updates = []
    pending_backups = []
    verify_hits = []
    write_errors = 0
    written = 0

    def flush():
        nonlocal write_errors, written
        if not pending_updates:
            return
        if apply:
            r = req_retry(
                session, "POST", f"{url}/wp-json/wc/v3/products/batch", auth,
                json={"update": pending_updates}, timeout=60,
            )
            if r.status_code >= 400:
                LOG.error("Batch zápis zlyhal HTTP %s: %s", r.status_code, (r.text or "")[:300])
                write_errors += len(pending_updates)
            else:
                written += len(pending_updates)
                backup_records.extend(pending_backups)
            time.sleep(args.sleep)
        else:
            backup_records.extend(pending_backups)
        pending_updates.clear()
        pending_backups.clear()

    # Načítaj LEN produkty z vetvy Náradie & Vybavenie (WC parameter category=<id>),
    # nie všetkých 60 000+ produktov. Prejdi všetky ID vetvy a deduplikuj podľa product id.
    scan_cat_ids = sorted(int(c) for c in tool_ids)
    if not scan_cat_ids:
        LOG.error("Nenašli sa ID kategórií vetvy Náradie & Vybavenie – audit zastavený.")
        return 1
    LOG.info("Filter category= pre ID: %s", scan_cat_ids)
    fetched = Counter()
    kept_in_tools = {"publish": [], "draft": []}

    def iter_tools_products(status):
        seen_ids = set()
        for cat_id in scan_cat_ids:
            for it in iter_status_products(session, url, auth, status, args.page_sleep, category_id=cat_id):
                pid = it.get("id")
                if pid in seen_ids:
                    continue
                seen_ids.add(pid)
                yield it

    for status in ("publish", "draft"):
        for p in iter_tools_products(status):
            fetched[status] += 1
            name = str(p.get("name") or "").strip()
            folded = _fold(name)
            in_tools = product_in_tools(p, tool_ids)
            if any(nd in folded for nd in VERIFY_NEEDLES):
                verify_hits.append({
                    "id": p.get("id"),
                    "status": p.get("status") or status,
                    "name": name[:140],
                    "in_tools": in_tools,
                    "categories": get_cat_names(p),
                })
            if not in_tools:
                continue
            checked[status] += 1
            target = repair_false_tool_category(name)
            if not target:
                kept_in_tools[status].append(f"[{status}] {p.get('id')} | {name[:120]} | {get_cat_names(p)}")
                suspicious = re.search(
                    r"originaln|pouzit|\bkluc\b|\bklic\b|kompresor|adapt|zdvihak|skrutkovac|sencom|\boe\b",
                    folded,
                )
                if suspicious and len(unresolved) < 120:
                    unresolved.append(f"[{status}] {name[:120]} | {get_cat_names(p)}")
                continue
            resolved = tree.resolve(target)
            if not resolved:
                unresolved.append(f"[{status}|missing-target] {name[:100]} -> {target}")
                continue
            cid, full_path = resolved
            if full_path and full_path[0].lower() == NARADIE.lower():
                continue
            meta = get_meta_dict(p)
            src = get_supplier(meta)
            sku = str(p.get("sku") or "")
            qa = check_category_qa(name, sku, src, [full_path[-1]])
            if qa is not None:
                unresolved.append(f"[{status}|qa-{qa}] {name[:90]} -> {' > '.join(full_path)}")
                continue
            path_str = " > ".join(full_path)
            moved[status] += 1
            moved[path_str] += 1
            if len(samples) < 80:
                samples.append(f"[{status}|{src}] {name[:90]} | {get_cat_names(p)} -> {path_str}")
            old_hold = str(meta.get("_sg_hold_reason") or "")
            new_hold = clean_hold_reason(old_hold)
            upd = {"id": p["id"], "categories": [{"id": cid}]}
            if status == "draft" and new_hold != old_hold:
                upd["meta_data"] = [{"key": "_sg_hold_reason", "value": new_hold}]
            pending_updates.append(upd)
            pending_backups.append({
                "id": p["id"],
                "sku": sku,
                "status": status,
                "supplier": src,
                "name": name[:160],
                "before_categories": [
                    {"id": c.get("id"), "name": _clean_cat_name(c.get("name") or "")}
                    for c in (p.get("categories") or [])
                ],
                "after_categories": [{"id": cid, "name": full_path[-1], "path": path_str}],
                "before_hold_reason": old_hold,
                "after_hold_reason": new_hold if status == "draft" else old_hold,
            })
            if len(pending_updates) >= args.batch_size:
                flush()
    flush()

    verify_after = []
    if apply:
        for hit in verify_hits:
            r = req_retry(
                session, "GET", f"{url}/wp-json/wc/v3/products/{hit['id']}", auth,
                params={"_fields": "id,name,status,categories"},
            )
            if r.status_code >= 400:
                verify_after.append({"id": hit["id"], "error": r.status_code})
                continue
            q = r.json()
            verify_after.append({
                "id": q.get("id"),
                "status": q.get("status"),
                "name": str(q.get("name") or "")[:140],
                "in_tools": product_in_tools(q, tool_ids),
                "categories": get_cat_names(q),
            })
            time.sleep(0.2)

    summary = {
        "applied": apply,
        "fetched_publish_by_category_filter": fetched["publish"],
        "fetched_draft_by_category_filter": fetched["draft"],
        "checked_publish_in_tools": checked["publish"],
        "checked_draft_in_tools": checked["draft"],
        "moved_publish": moved["publish"],
        "moved_draft": moved["draft"],
        "written": written,
        "errors": write_errors,
        "targets": {k: v for k, v in moved.items() if k not in ("publish", "draft")},
        "verify_before": verify_hits,
        "verify_after": verify_after,
        "unresolved_suspicious": unresolved,
        "kept_in_tools": kept_in_tools,
        "samples": samples,
    }
    Path(args.backup).write_text(
        json.dumps({"applied": apply, "count": len(backup_records), "records": backup_records}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    Path(args.report).write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    LOG.info("=== AUDIT NÁRADIE (%s) ===", "APPLY" if apply else "DRY-RUN")
    LOG.info("publish_in_tools=%d draft_in_tools=%d moved_publish=%d moved_draft=%d written=%d errors=%d",
             checked["publish"], checked["draft"], moved["publish"], moved["draft"], written, write_errors)
    LOG.info("targets: %s", json.dumps(summary["targets"], ensure_ascii=False))
    LOG.info("--- presuny ---")
    for line in samples:
        LOG.info("  %s", line)
    LOG.info("Načítané cez category filter: publish=%d draft=%d", fetched["publish"], fetched["draft"])
    for st in ("publish", "draft"):
        LOG.info("--- ostávajú v Náradie & Vybavenie (%s): %d ---", st, len(kept_in_tools[st]))
        for line in kept_in_tools[st]:
            LOG.info("  %s", line)
    LOG.info("--- podozrivé bez istého cieľa ---")
    for line in unresolved:
        LOG.info("  %s", line)
    LOG.info("--- overenie screenshotov PRED ---")
    for hit in verify_hits:
        LOG.info("  %s", json.dumps(hit, ensure_ascii=False))
    if verify_after:
        LOG.info("--- overenie screenshotov PO ---")
        for hit in verify_after:
            LOG.info("  %s", json.dumps(hit, ensure_ascii=False))
    print("SG_TOOLS_AUDIT " + json.dumps({k: summary[k] for k in summary if k not in ("samples", "unresolved_suspicious")}, ensure_ascii=False), flush=True)
    return 1 if write_errors else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Automatické zaraďovanie kategórií konceptov (0 € / bez AI).")
    ap.add_argument("--apply", action="store_true", help="Skutočne zapíš zmeny do WooCommerce (inak dry-run)")
    ap.add_argument("--dry-run", action="store_true", help="Len simulácia bez zápisu")
    ap.add_argument("--limit", type=int, default=0, help="Max počet upravených konceptov (0 = bez limitu)")
    ap.add_argument("--scan-limit", type=int, default=0, help="Max počet preskenovaných konceptov (0 = všetky)")
    ap.add_argument("--supplier", type=str, default="all", help="Filter dodávateľa (napr. qparts, szekop, lkq, all)")
    ap.add_argument("--mode", choices=["both", "no_category", "wrong_category"], default="both")
    ap.add_argument("--batch-size", type=int, default=20, help="Veľkosť WC batch zápisu (odporúčané 20-25)")
    ap.add_argument("--sleep", type=float, default=1.0, help="Pauza medzi batch zápismi v sekundách")
    ap.add_argument("--page-sleep", type=float, default=0.25, help="Pauza medzi GET stranami v sekundách")
    ap.add_argument("--max-minutes", type=float, default=50.0, help="Bezpečný časový limit behu v minútach")
    ap.add_argument("--backup", type=str, default="auto_cat_backup.json", help="Výstupný súbor zálohy before->after")
    ap.add_argument("--report", type=str, default="auto_cat_report.json", help="Výstupný JSON report")
    ap.add_argument("--audit-tools", action="store_true", help="Audit a čistenie falošných dielov v Náradie & Vybavenie (publish + draft)")
    args = ap.parse_args()
    if args.audit_tools:
        return audit_tools(args)

    apply = bool(args.apply and not args.dry_run)
    sup_filter = args.supplier.strip().lower()
    t0 = time.monotonic()
    deadline = t0 + args.max_minutes * 60.0

    url, auth = wc_creds()
    session = requests.Session()
    tree = load_wc_categories(session, url, auth)

    stats = Counter()
    by_supplier_reason = Counter()
    by_supplier_fixed = Counter()
    by_layer = Counter()
    by_target_path = Counter()
    unmatched_by_sup_samples: Dict[str, List[str]] = defaultdict(list)
    unmatched_seen_prefix: Dict[str, set] = defaultdict(set)
    unmatched_tokens = Counter()
    assigned_samples: List[str] = []
    assigned_seen_prefix = set()
    wrong_samples: List[str] = []
    wrong_seen_prefix = set()
    backup_records: List[Dict[str, Any]] = []

    pending_updates: List[Dict[str, Any]] = []
    pending_backups: List[Dict[str, Any]] = []

    def flush_batch() -> None:
        if not pending_updates:
            return
        if apply:
            r = req_retry(
                session,
                "POST",
                f"{url}/wp-json/wc/v3/products/batch",
                auth,
                json={"update": pending_updates},
                timeout=60,
            )
            if r.status_code >= 400:
                LOG.error("Batch zápis zlyhal HTTP %s: %s", r.status_code, (r.text or "")[:300])
                stats["write_errors"] += len(pending_updates)
            else:
                stats["written"] += len(pending_updates)
                backup_records.extend(pending_backups)
            time.sleep(args.sleep)
        else:
            backup_records.extend(pending_backups)
        pending_updates.clear()
        pending_backups.clear()

    for p in iter_drafts(session, url, auth, args.page_sleep, args.scan_limit):
        if time.monotonic() >= deadline:
            LOG.info("Dosiahnutý časový limit %.1f min — korektne končím.", args.max_minutes)
            stats["stopped_by_time_limit"] = 1
            break

        stats["scanned"] += 1
        meta = get_meta_dict(p)
        src = get_supplier(meta)
        if sup_filter and sup_filter != "all" and src != sup_filter:
            continue

        name = str(p.get("name") or "").strip()
        sku = str(p.get("sku") or "").strip()
        cats = get_cat_names(p)
        reason = check_category_qa(name, sku, src, cats)
        if not reason:
            stats["already_ok"] += 1
            continue

        stats[f"found_{reason}"] += 1
        by_supplier_reason[f"{src}:{reason}"] += 1

        if args.mode != "both" and reason != args.mode:
            continue

        resolved, layer = classify_product(p, meta, src, reason, tree)
        if not resolved:
            stats[f"unmatched_{reason}"] += 1
            pfx = " ".join(_fold(name).split()[:2])
            if len(unmatched_by_sup_samples[src]) < 12 and pfx not in unmatched_seen_prefix[src]:
                unmatched_seen_prefix[src].add(pfx)
                unmatched_by_sup_samples[src].append(f"[{src}|{reason}] {name[:90]}")
            for tok in _fold(name).split()[:4]:
                if len(tok) >= 3 and not tok.isdigit():
                    unmatched_tokens[tok] += 1
            continue

        cid, full_path = resolved
        path_str = " > ".join(full_path)
        stats["matched"] += 1
        stats[f"matched_{reason}"] += 1
        by_supplier_fixed[f"{src}:{reason}"] += 1
        by_layer[layer] += 1
        by_target_path[path_str] += 1

        pfx = " ".join(_fold(name).split()[:2])
        if reason == "no_category" and len(assigned_samples) < 25 and pfx not in assigned_seen_prefix:
            assigned_seen_prefix.add(pfx)
            assigned_samples.append(f"[{src}|{layer}] {name[:75]} -> {path_str}")
        elif reason == "wrong_category" and len(wrong_samples) < 20 and pfx not in wrong_seen_prefix:
            wrong_seen_prefix.add(pfx)
            wrong_samples.append(f"[{src}|{layer}] {name[:65]}: {cats} -> {path_str}")

        old_hold = str(meta.get("_sg_hold_reason") or "")
        new_hold = clean_hold_reason(old_hold)
        upd: Dict[str, Any] = {
            "id": p["id"],
            "categories": [{"id": cid}],
        }
        if new_hold != old_hold:
            upd["meta_data"] = [{"key": "_sg_hold_reason", "value": new_hold}]

        rec = {
            "id": p["id"],
            "sku": sku,
            "supplier": src,
            "reason_before": reason,
            "layer": layer,
            "before_categories": [{"id": c.get("id"), "name": _clean_cat_name(c.get("name") or "")} for c in (p.get("categories") or [])],
            "after_categories": [{"id": cid, "name": full_path[-1], "path": path_str}],
            "before_hold_reason": old_hold,
            "after_hold_reason": new_hold,
        }
        pending_updates.append(upd)
        pending_backups.append(rec)

        if len(pending_updates) >= args.batch_size:
            flush_batch()
            if stats["matched"] % 500 == 0:
                LOG.info("Priebežne: scanned=%d matched=%d written=%d errors=%d",
                         stats["scanned"], stats["matched"], stats["written"], stats["write_errors"])

        if args.limit and stats["matched"] >= args.limit:
            LOG.info("Dosiahnutý limit %d zaradených konceptov.", args.limit)
            break

    flush_batch()

    elapsed_s = round(time.monotonic() - t0, 1)
    total_issues = stats["found_no_category"] + stats["found_wrong_category"]
    match_pct = round(100.0 * stats["matched"] / total_issues, 1) if total_issues else 0.0

    summary = {
        "applied": apply,
        "elapsed_s": elapsed_s,
        "match_pct": match_pct,
        "stats": dict(stats),
        "by_supplier_reason": dict(by_supplier_reason.most_common(30)),
        "by_supplier_fixed": dict(by_supplier_fixed.most_common(30)),
        "by_layer": dict(by_layer.most_common(20)),
        "top_target_paths": dict(by_target_path.most_common(25)),
        "top_unmatched_tokens": dict(unmatched_tokens.most_common(30)),
    }

    if args.backup:
        Path(args.backup).write_text(
            json.dumps({"applied": apply, "count": len(backup_records), "records": backup_records}, ensure_ascii=False, indent=1),
            encoding="utf-8",
        )
    if args.report:
        Path(args.report).write_text(
            json.dumps({**summary, "assigned_samples": assigned_samples, "wrong_samples": wrong_samples, "unmatched_by_supplier": dict(unmatched_by_sup_samples)}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    LOG.info("=== SÚHRN AUTO-CATEGORIZE (%s, %.1fs) ===", "APPLY" if apply else "DRY-RUN", elapsed_s)
    LOG.info("Scanned=%d | already_ok=%d | no_category=%d | wrong_category=%d | matched=%d (%.1f%%) | written=%d | errors=%d",
             stats["scanned"], stats["already_ok"], stats["found_no_category"], stats["found_wrong_category"],
             stats["matched"], match_pct, stats["written"], stats["write_errors"])
    LOG.info("By supplier reason: %s", json.dumps(summary["by_supplier_reason"], ensure_ascii=False))
    LOG.info("By supplier fixed:  %s", json.dumps(summary["by_supplier_fixed"], ensure_ascii=False))
    LOG.info("By layer:           %s", json.dumps(summary["by_layer"], ensure_ascii=False))
    LOG.info("Top unmatched tokens: %s", json.dumps(summary["top_unmatched_tokens"], ensure_ascii=False))

    if assigned_samples:
        LOG.info("--- Ukážka zaradení (no_category) ---")
        for line in assigned_samples[:25]:
            LOG.info("  %s", line)
    if wrong_samples:
        LOG.info("--- Ukážka opráv (wrong_category) ---")
        for line in wrong_samples[:20]:
            LOG.info("  %s", line)
    if unmatched_by_sup_samples:
        LOG.info("--- Ukážka nezaradených podľa dodávateľa ---")
        for sup, items in sorted(unmatched_by_sup_samples.items()):
            for line in items[:8]:
                LOG.info("  %s", line)

    print("SG_AUTOCAT_RESULT " + json.dumps(summary, ensure_ascii=False), flush=True)
    return 1 if stats["write_errors"] > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
