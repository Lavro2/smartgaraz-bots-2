#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ideo s.r.o. (ideo.sk, Bratislava) — náradie a chémia pre detailerov / wrap / PPF.

Dealer login (IDEO_USER / IDEO_PASSWORD, Nette form). Produkt = rodina s variantmi
(tabuľka `table-variant`) → každý variant = samostatný SmartGaráž koncept (SKU ART…).
Cena: „Cena za ks bez DPH“ + tooltip s DPH → náklad = cena s DPH (nie sme platcovia),
predaj = náklad × 1,30, nahor na ,90 (pricing.calculate_retail_ideo).
Sklad: „Skladom“ → SR (2–3 prac. dni), „Na objednávku“ → onbackorder (cheap import
ho preskočí). Kategórie: len explicitná mapa nižšie, inak bez kategórie (koncept).
Tempo: ≥1,5 s medzi požiadavkami, žiadne obchádzanie ochrán.
"""
from __future__ import annotations

import html as _html
import json
import os
import re
import time
import zlib
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from .base import BaseSupplier, ProductRaw

BASE = "https://ideo.sk"
# Seed kategórie relevantné pre detailing (nie fólie na metre, nie reklama/tlač).
SEEDS = (
    "/carwrap-a-tuning/autokozmetika/",
    "/prislusenstvo/chemia-a-cistenie/",
    "/prislusenstvo/aplikacne-nastroje/",
    "/yellotools/",
    "/prislusenstvo/rezanie/",
    "/prislusenstvo/pomocky-rozne/",
)
L1 = "Autokozmetika & Detail"

# ---------------------------------------------------------------------------
# Celý sortiment ideo.sk (Samuel 12.12.2026: "natiahnuť celé ideo, všetky kategórie").
# Strom kategórií sa zostaví crawlom listingov (build_tree, so stránkovaním) a uloží do JSON
# (resumable). Rodina → najkonkrétnejší listing (najmenší) → WC cesta cez LIST_RULES.
# Legacy seed kategórie (detailing/chémia/náradie) ostávajú na pôvodných pravidlách RULES.
# ---------------------------------------------------------------------------
PARENT = "Fólie, pásky a reklama"
AF = "Autofólie & PPF"
G_TOOLS = "Príslušenstvo a pomôcky"
TREE_SEED = Path(__file__).resolve().parent.parent / "data" / "ideo_tree_seed.json"
LEGACY_LISTS = (
    "/carwrap-a-tuning/autokozmetika/", "/prislusenstvo/chemia-a-cistenie/",
    "/prislusenstvo/aplikacne-nastroje/", "/yellotools/", "/prislusenstvo/rezanie/",
    "/prislusenstvo/pomocky-rozne/",
)
# (prefix listingu, [L1, L2]) — prvé zhodné vyhráva; L3 = názov listingu (ak je hlbší než L2).
LIST_RULES: Tuple[Tuple[str, List[str]], ...] = (
    ("/carwrap-a-tuning/folie-pre-celoolepy/", [AF, "Wrap fólie"]),
    ("/carwrap-a-tuning/folie-pre-ochranu-laku/", [AF, "PPF fólie"]),
    ("/cys-tpu/", [AF, "PPF fólie"]),
    ("/carwrap-a-tuning/folie-solarne-pre-auto/", [AF, "Autofólie na okná"]),
    ("/ochranne-pre-auta/", [AF, "Autofólie na okná"]),
    ("/carwrap-a-tuning/speciality/", [AF, "Špeciality pre autofólie"]),
    ("/carwrap-a-tuning/", [AF, "Špeciality pre autofólie"]),
    ("/prislusenstvo/nazehlovanie/", [PARENT, "Nažehlovanie"]),
    ("/prislusenstvo/vzorkovniky/", [PARENT, "Vzorkovníky"]),
    ("/prislusenstvo/solarky/", [PARENT, G_TOOLS]),
    ("/prislusenstvo/", [PARENT, G_TOOLS]),
    ("/folie-pre-tlac/", [PARENT, "Fólie pre tlač"]), ("/tlacove-folie/", [PARENT, "Fólie pre tlač"]),
    ("/kratkodobe-kanalikove/", [PARENT, "Fólie pre tlač"]), ("/strednodobe-kanalikove/", [PARENT, "Fólie pre tlač"]),
    ("/promo-kity/", [PARENT, "Fólie pre tlač"]), ("/metalicke-", [PARENT, "Fólie pre tlač"]),
    ("/folie-neonove-", [PARENT, "Fólie pre tlač"]), ("/folie-do-mrazov/", [PARENT, "Fólie pre tlač"]),
    ("/magneticke-materialy/", [PARENT, "Fólie pre tlač"]),
    ("/rezana-reklama/", [PARENT, "Rezaná reklama"]),
    ("/svetelna-reklama/", [PARENT, "Svetelná reklama"]), ("/folie-translucentne/", [PARENT, "Svetelná reklama"]),
    ("/laminacie/", [PARENT, "Laminácie"]), ("/antigraffity/", [PARENT, "Laminácie"]),
    ("/nazehlovanie/", [PARENT, "Nažehlovanie"]),
    ("/pasky-a-lepidla/", [PARENT, "Pásky a lepidlá"]), ("/elektro", [PARENT, "Pásky a lepidlá"]),
    ("/vyznacovacie-pasky/", [PARENT, "Pásky a lepidlá"]), ("/protismykove-pasky/", [PARENT, "Pásky a lepidlá"]),
    ("/bumpony/", [PARENT, "Pásky a lepidlá"]), ("/3m-scotchlok/", [PARENT, "Pásky a lepidlá"]),
    ("/kontaktne-pruziny/", [PARENT, "Pásky a lepidlá"]), ("/remienky-a-zakladne/", [PARENT, "Pásky a lepidlá"]),
    ("/architektura/", [PARENT, "Architektúra a sklo"]), ("/solarne-bezpecnostne/", [PARENT, "Architektúra a sklo"]),
    ("/bezpecnostne-", [PARENT, "Architektúra a sklo"]), ("/spektralne-selektivne-", [PARENT, "Architektúra a sklo"]),
    ("/ochranne-folie/", [PARENT, "Architektúra a sklo"]), ("/anti-graffiti/", [PARENT, "Architektúra a sklo"]),
    ("/neutralne/", [PARENT, "Architektúra a sklo"]), ("/speciality/", [PARENT, "Architektúra a sklo"]),
    ("/solar-prislusenstvo/", [PARENT, "Architektúra a sklo"]), ("/folia-proti-vtakom/", [PARENT, "Architektúra a sklo"]),
    ("/plexiskla/", [PARENT, "Architektúra a sklo"]),
    ("/vystrazne-materialy/", [PARENT, "Reflexné a výstražné materiály"]),
    ("/reflexne-prizmaticke-folie/", [PARENT, "Reflexné a výstražné materiály"]),
    ("/banner-", [PARENT, "Banner a textil"]), ("/prislusenstvo-na-banner/", [PARENT, "Banner a textil"]),
    ("/displej", [PARENT, "Displej a POP-UP"]),
    ("/doskove-materialy/", [PARENT, "Doskové materiály"]),
    ("/papier-a-harky/", [PARENT, "Papier a hárky"]),
    ("/hardware", [PARENT, "Hardware a atramenty"]), ("/atramenty-sts/", [PARENT, "Hardware a atramenty"]),
    ("/udrzba-prislusenstvo/", [PARENT, "Hardware a atramenty"]),
    ("/respiratory-a-ochranne-filtre/", [PARENT, G_TOOLS]), ("/balenie/", [PARENT, G_TOOLS]),
)
FALLBACK_PATH = [PARENT, "Ostatné z ideo"]
# Hlavné (L1 listingy) = ich vlastný názov sa do cesty nepridáva ako L3.
L1_LISTS = {"/rezana-reklama/", "/svetelna-reklama/", "/laminacie/", "/nazehlovanie/", "/pasky-a-lepidla/",
            "/architektura/", "/doskove-materialy/", "/papier-a-harky/", "/displej-a-pop-up/", "/prislusenstvo/",
            "/carwrap-a-tuning/", "/tlacove-folie/", "/solarne-bezpecnostne/", "/vystrazne-materialy/",
            "/hardware-atrament/", "/elektro/", "/folie-pre-tlac/"}


def list_category(list_path: str, list_h1: str) -> List[str]:
    """WC cesta (max 3 úrovne) pre rodinu, ktorej najkonkrétnejší listing je list_path."""
    base = None
    for prefix, path in LIST_RULES:
        if list_path.startswith(prefix):
            base = list(path)
            break
    if base is None:
        base = list(FALLBACK_PATH)
    h1 = re.sub(r"\s+", " ", (list_h1 or "")).strip()
    if h1 and list_path not in L1_LISTS and h1.lower() != base[-1].lower() and len(base) == 2:
        base.append(h1)
    return base


def shard_of(key: str, n: int) -> int:
    return zlib.crc32(key.encode("utf-8")) % max(1, n)

# Poradie = priorita. Bez zhody → žiadna kategória (žiadny fallback).
RULES: Tuple[Tuple[str, str], ...] = (
    # Náradie na odstraňovanie fólií/emblémov (nie chémia) — pred „odstraňovač“ v chémii.
    (r"odstra[ňn]ova[čc] (f[óo]li|embl)|kot[úu][čc]ov[ýy] odstra|gumovac[íi] kot|eraser\b|3m grs|"
     r"(plastov[ýy]|pet) rozpra[šs]ova[čc]|rozpra[šs]ova[čc] pet|mini500|vrec(e|ia) na odpad|[šs]pongi[ae] na nan[áa][šs]an", "Detailingové náradie"),
    # Stierky a filcové náhrady (aj „z mikrovlákna“) = náradie, nie utierky.
    (r"stier(k|ok)|filc|squeeg", "Detailingové náradie"),
    (r"sachet|ipa utierk", "Chémia pre fólie & PPF"),
    (r"microfib|mikrovl|utierk|handri|cloth|towel", "Mikrovlákno & utierky"),
    (r"avery[- ]?clean|avery\b.*(?:[čc]isti[čc]|cleaner)|wrap care", "Chémia pre fólie & PPF"),
    (r"[čc]isti[čc] (skl|skiel|sklen)|glass clean", "Exteriér & umývanie"),
    (r"lamin[aá]ci", "Chémia pre fólie & PPF"),
    (r"\bclay\b|hlina na [čc]isten", "Exteriér & umývanie"),
    (r"primer|adhesion promoter|aplika[čc]n[ýy] gel|ppf.*gel|edge seal|seal-it|3950|ipa sealant|"
     r"isoprop|alkohol|adhesive remover|odstra[ňn]ova|vhb (surface )?cleaner|industry cleaner", "Chémia pre fólie & PPF"),
    (r"odstra[ňn]ova[čc] (lepid|zvy[šs]k)|surface prep|montážn|aplika[čc]n[áa] (chémia|tekut)|šampón na aplik|slide-?on|film-?on|right ?o(n|ff)|ad-gel|industrial cleaner|pred apli", "Chémia pre fólie & PPF"),
    (r"riwax|vosk|wax|sealant(?!.*edge)|lešt|polish|compound", "Leštenie & vosky"),
    (r"cleaner|[čc]isti[čc]|power clean", "Exteriér & umývanie"),
    (r"aplik[áa]tor|[šs]pongi|roller|handroller|tweezer|pinzet|cutter|n[ôo][žz]|[čc]epel|blade|"
     r"reza[čc]|olfa|knifeless|edge finisher|wrapstick|gecko|wrapdragon|yellotwin|rubberlift|angelracer|"
     r"sassercut|škrabk|skrabk|rukavic|^rozpra[šs]ova|striekačk|jetspray|pravítk|pravitk|nožnic|noznic|"
     r"[čc]istiac(i|eho) pad|\bpad\b|žilet|zilet", "Detailingové náradie"),
)


def ideo_category(name: str) -> Optional[List[str]]:
    n = (name or "").lower()
    for pat, sub in RULES:
        if re.search(pat, n):
            return [L1, sub]
    return None


# Podkategórie ideo, ktoré sú zároveň „rodinou“ s variantmi rôznych značiek → nie sú súčasťou názvu.
GENERIC_FAMILY = re.compile(
    r"^(?:čistiaca|aplikačná) chémia$|^stierky\b|^utierky\b|^aplikátory$|^rezače\b|^náhradné čepele$|^nožnice\b|"
    r"^pravítka$|^rozprašovače$|^rukavice$|^iné pomôcky$|^filcové náhrady$|^škrabky$|^odstraňovanie fólií$|"
    r"^olfa príslušenstvo$|^rezacia podložka", re.I)


def clean_name(family: str, vname: str, spec: str) -> Tuple[str, str]:
    """(názov, značka). Generická rodina → „Popis (skrátený) Variant“, inak „Rodina Variant Balenie“."""
    spec = re.sub(r"\s+", " ", spec or "").strip()
    if GENERIC_FAMILY.search((family or "").strip()):
        head = re.split(r"\s[–-]\s|[.;,(]", spec, maxsplit=1)[0].strip()
        if len(head) > 70:
            head = head[:70].rsplit(" ", 1)[0]
        head = head[:1].upper() + head[1:] if head else ""
        name = " ".join(x for x in (head, vname) if x)
        if vname and head and vname.lower() in head.lower():
            name = head
        brand = re.split(r"[-\s]", vname or "", maxsplit=1)[0]
        brand = brand if len(brand) >= 3 and brand[:1].isupper() and brand.isalpha() else ""
        return name.strip() or vname or family, brand
    extra = vname if vname and vname.lower() not in family.lower() else ""
    return " ".join(x for x in (family, extra, spec) if x).strip(), (family.split()[0] if family else "")


# ---------------------------------------------------------------------------
# Predaj na metre (Samuel 13.12.2026: „ako ideo – 1 ks = 1 m / 1 m², zákazník zadá množstvo,
# reže sa na mieru; cena = ideo cena za jednotku + marža podľa existujúceho pravidla“).
# ---------------------------------------------------------------------------
_PER_M = {"bm": "bm", "m": "bm", "mb": "bm", "m2": "m²", "m²": "m²"}
_DIM_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(mm|cm|m)?\s*[×xX]\s*(\d+(?:[.,]\d+)?)\s*(mm|cm|m)?")
_UNIT_SUFFIX_RE = re.compile(r"\s*[–-]\s*cena za 1 (?:bm|m²)\s*$", re.I)


def metre_label(unit: str) -> Optional[str]:
    """'bm' | 'm²' ak je cena ideo za meter / m², inak None (ks, rolka, bal, mj …)."""
    return _PER_M.get((unit or "").strip().lower().replace("²", "2"))


def _fmt_len(val: str, unit: str) -> str:
    v = float(val.replace(",", "."))
    unit = (unit or "m").lower()
    if unit == "cm" and v < 10:   # ideo preklep „1.52cm“ = 1,52 m
        unit = "m"
    txt = (f"{v:.2f}".rstrip("0").rstrip(".")).replace(".", ",")
    return f"{txt} {unit}"


def split_dimension(dim: str) -> Tuple[str, str]:
    """„1.52m×25m“ → („1,52 m“, „25 m“); neznáme → („“, „“)."""
    m = _DIM_RE.search(dim or "")
    if not m:
        return "", ""
    w = _fmt_len(m.group(1), m.group(2) or m.group(4) or "m")
    ln = _fmt_len(m.group(3), m.group(4) or m.group(2) or "m")
    return w, ln


def strip_dimension(name: str, dim: str) -> str:
    """Odstráň z názvu rozmer role (aj preklepy) a starú príponu ‚cena za 1 …‘."""
    n = _UNIT_SUFFIX_RE.sub("", name or "").strip()
    if dim and dim.lower() in n.lower():
        i = n.lower().rfind(dim.lower())
        n = (n[:i] + n[i + len(dim):]).strip()
    else:
        n = re.sub(r"[\s,]*\d+(?:[.,]\d+)?\s*(?:mm|cm|m)?\s*[×xX]\s*\d+(?:[.,]\d+)?\s*(?:mm|cm|m)?\s*$", "", n).strip()
    n = re.sub(r",?\s*šírka [\d,]+ (?:mm|cm|m)\s*$", "", n).strip()
    return n.rstrip(",–- ").strip()


def metre_name(name: str, dim: str, label: str) -> str:
    w, _ = split_dimension(dim)
    base = strip_dimension(name, dim)
    return f"{base}, šírka {w} – cena za 1 {label}" if w else f"{base} – cena za 1 {label}"


def metre_note(dim: str, label: str) -> str:
    w, ln = split_dimension(dim)
    long_l = "bežný meter (bm)" if label == "bm" else "štvorcový meter (m²)"
    t = f"Predáva sa po metroch: cena je za 1 {long_l}, množstvo = počet {'metrov' if label == 'bm' else 'm²'} (minimum 1), tovar sa reže na mieru z role."
    if w:
        t += f" Šírka {w}" + (f", dĺžka role {ln}" if ln else "") + "."
    return t


def _num(s: str) -> Optional[float]:
    m = re.search(r"(\d[\d\s]*[.,]\d{2})", s or "")
    return float(m.group(1).replace(" ", "").replace("\u00a0", "").replace(",", ".")) if m else None


class IdeoSupplier(BaseSupplier):
    name = "ideo"

    def __init__(self, http=None, credentials=None):
        super().__init__(http=http, credentials=credentials or {})
        self.http.delay = max(float(getattr(self.http, "delay", 0) or 0), float(os.getenv("IDEO_DELAY", "1.5")))
        self._logged_in = False
        self._page_cache: Dict[str, str] = {}
        self._fam_info: Dict[str, dict] = {}
        self._tree_loaded = False

    # ------------------------------------------------------------ login
    def ensure_login(self) -> bool:
        if self._logged_in:
            return True
        u, p = self.credentials.get("user"), self.credentials.get("password")
        if not u or not p:
            return False
        url = BASE + SEEDS[0]
        page = self.http.get(url).text or ""
        m = re.search(r'name="_token_" value="([^"]+)"', page)
        data = {"email": u, "password": p, "do": "loginForm-submit"}
        if m:
            data["_token_"] = m.group(1)
        r = self.http.session.post(url, data=data, timeout=30)
        self._logged_in = "odhlás" in (r.text or "").lower()
        return self._logged_in

    def _get(self, path: str) -> str:
        url = urljoin(BASE, path)
        if url not in self._page_cache:
            self._page_cache[url] = self.http.get(url).text or ""
        return self._page_cache[url]

    @staticmethod
    def _content(h: str) -> str:
        i = h.find("<h1")
        j = h.find("ideo s.r.o., Vajnorská", i)
        return h[i:j] if i >= 0 else ""

    # ------------------------------------------------------------ strom (celý sortiment)
    def _fetch_nocache(self, path: str, tries: int = 4) -> Optional[str]:
        url = urljoin(BASE, path)
        for i in range(tries):
            try:
                return self.http.get(url).text or ""
            except Exception as exc:  # ideo.sk občas timeoutuje → opakuj s pauzou
                print(f"[ideo] {path}: {str(exc)[:80]} (pokus {i + 1}/{tries})", flush=True)
                time.sleep(3 * (i + 1))
        return None

    @staticmethod
    def _h1(h: str) -> str:
        m = re.search(r"<h1[^>]*>(.*?)</h1>", h, re.S)
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", m.group(1))).strip() if m else ""

    @staticmethod
    def _list_links(h: str) -> List[str]:
        """Rodiny (produktové karty) na jednej strane listingu."""
        i = h.find('id="snippet-productList-list"')
        seg = h[i:] if i >= 0 else ""
        return list(dict.fromkeys(re.findall(r'<h2><a href="(/[a-z0-9][^"#?]*)"', seg)))

    def list_families(self, path: str, max_pages: int = 400):
        """(h1, [rodiny]) — všetky strany listingu (?productList-vp-page=N)."""
        h = self._fetch_nocache(path)
        if h is None:
            return None, None
        fams = self._list_links(h)
        seen = set(fams)
        n = 2
        while n <= max_pages:
            hp = self._fetch_nocache(f"{path}?productList-vp-page={n}&do=productList-vp-change")
            if hp is None:
                break
            new = [l for l in self._list_links(hp) if l not in seen]
            if not new:
                break
            seen.update(new)
            fams += new
            n += 1
        return self._h1(h), fams

    def build_tree(self, state_path: str, out_path: str, deadline_ts: Optional[float] = None) -> bool:
        """Crawl všetkých listingov ideo.sk (so stránkovaním). Resumable: stav sa ukladá po každom listingu.
        True = hotovo, False = prerušené (deadline) — ďalší beh pokračuje."""
        self.ensure_login()
        skip = ("/nakupny-kosik", "/porovnat", "/moj-ucet", "/aktuality", "/assets", "/css", "/ako-s-nami",
                "/ceny-dopravy", "/kontakt", "/mapa", "/o-nas", "/obchodne")
        sp = Path(state_path)
        st = json.loads(sp.read_text("utf-8")) if sp.exists() else {}
        st.setdefault("lists", {})
        if not st.get("todo"):
            if st.get("todo") is None:
                home = self._fetch_nocache("/") or ""
                roots = sorted({l for l in re.findall(r'href="(/[a-z0-9][^"#?]*)"', home)
                                if not l.endswith(".html") and not l.startswith(skip) and l.endswith("/")})
                st["todo"] = roots
        todo: List[str] = st["todo"]
        while todo:
            if deadline_ts and time.time() > deadline_ts:
                sp.parent.mkdir(parents=True, exist_ok=True)
                sp.write_text(json.dumps(st, ensure_ascii=False), "utf-8")
                print(f"[ideo] strom: prerušené, zostáva {len(todo)} listingov", flush=True)
                return False
            path = todo.pop(0)
            if path in st["lists"]:
                continue
            h1, fams = self.list_families(path)
            if fams is None:
                st["lists"][path] = {"h1": "", "fams": [], "err": 1}
            else:
                st["lists"][path] = {"h1": h1, "fams": fams}
            sp.parent.mkdir(parents=True, exist_ok=True)
            sp.write_text(json.dumps(st, ensure_ascii=False), "utf-8")
        # rodina → najkonkrétnejší (najmenší) listing
        size = {p: len(v["fams"]) for p, v in st["lists"].items()}
        fam: Dict[str, dict] = {}
        for p, v in st["lists"].items():
            for f in v["fams"]:
                cur = fam.get(f)
                if cur is None or (size[p], -len(p)) < (size[cur["list"]], -len(cur["list"])):
                    fam[f] = {"list": p, "legacy": cur["legacy"] if cur else False}
                if p.startswith(LEGACY_LISTS):
                    fam[f]["legacy"] = True
        out = {"built": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "lists": {p: {"h1": v["h1"], "n": size[p]} for p, v in st["lists"].items()},
               "families": fam}
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        Path(out_path).write_text(json.dumps(out, ensure_ascii=False), "utf-8")
        print(f"[ideo] strom hotový: {len(st['lists'])} listingov, {len(fam)} rodín", flush=True)
        return True

    def load_tree(self) -> bool:
        if self._tree_loaded:
            return bool(self._fam_info)
        self._tree_loaded = True
        for cand in (os.getenv("SG_IDEO_TREE", ""), str(TREE_SEED)):
            if cand and Path(cand).exists():
                try:
                    d = json.loads(Path(cand).read_text("utf-8"))
                    lists = d.get("lists") or {}
                    for f, info in (d.get("families") or {}).items():
                        info = dict(info)
                        info["h1"] = (lists.get(info["list"]) or {}).get("h1", "")
                        self._fam_info[f] = info
                    print(f"[ideo] strom načítaný z {cand}: {len(self._fam_info)} rodín", flush=True)
                    return True
                except Exception as exc:
                    print(f"[ideo] strom {cand} nečitateľný: {exc}", flush=True)
        return False

    def _tree_urls(self) -> List[str]:
        """Rodiny celého sortimentu (shard podľa SG_IDEO_SHARD=i/N). Poradie: autofólie, potom zvyšok nového sortimentu, legacy (už načítané) nakoniec."""
        if not self.load_tree():
            return []
        shard = os.getenv("SG_IDEO_SHARD", "").strip()
        i = n = 0
        if "/" in shard:
            try:
                i, n = (int(x) for x in shard.split("/", 1))
            except ValueError:
                i = n = 0

        def prio(f: str) -> Tuple[int, str]:
            info = self._fam_info[f]
            lp = info["list"]
            return (2 if info.get("legacy") else 0 if lp.startswith(("/carwrap-a-tuning/", "/cys-tpu/", "/ochranne-pre-auta/")) else 1, f)

        fams = sorted(self._fam_info, key=prio)
        if n > 1:
            fams = [f for f in fams if shard_of(f, n) == i]
        return [urljoin(BASE, f) for f in fams]

    # ------------------------------------------------------------ crawl
    def discover_product_urls(self, limit: Optional[int] = None) -> List[str]:
        self.ensure_login()
        if os.getenv("SG_IDEO_FULL", "1") != "0":
            urls = self._tree_urls()
            if urls:
                return urls[:limit] if limit else urls
        seen, out = set(), []
        stack = [(s, 0) for s in SEEDS]
        while stack:
            path, depth = stack.pop(0)
            if path in seen:
                continue
            seen.add(path)
            h = self._get(path)
            if "table-variant" in h and depth > 0:
                out.append(urljoin(BASE, path))
                if limit and len(out) >= limit:
                    break
                continue
            body = self._content(h)
            for l in re.findall(r'href="(/[a-z0-9][^"#?]*)"', body):
                if l.endswith(".html") or l in seen or l.startswith(("/nakupny-kosik", "/porovnat")):
                    continue
                if depth < 3:
                    stack.append((l, depth + 1))
        return out

    def iter_catalog(self, limit: Optional[int] = None) -> Iterator[ProductRaw]:
        n = 0
        for url in self.discover_product_urls(None):
            for p in self.parse_variants(url):
                yield p
                n += 1
                if limit and n >= limit:
                    return

    def parse_product(self, url: str) -> Optional[ProductRaw]:
        """URL `…#ART12345` → presne ten variant (cena/sklad sync). Bez fragmentu len 1-variantová rodina."""
        base, _, art = url.partition("#")
        v = self.parse_variants(base)
        if art:
            return next((p for p in v if p.sku == f"IDEO-{art}"), None)
        return v[0] if len(v) == 1 else None

    def _category_for(self, url: str, text: str) -> Optional[List[str]]:
        info = self._fam_info.get(urlparse(url).path) if self._fam_info else None
        if info is None:
            return ideo_category(text)
        if info.get("legacy"):
            return ideo_category(text) or [PARENT, G_TOOLS]
        return list_category(info["list"], info.get("h1", ""))

    def parse_variants(self, url: str) -> List[ProductRaw]:
        url = url.split("#", 1)[0]
        h = self._get(url)
        soup = BeautifulSoup(h, "html.parser")
        h1 = soup.find("h1", attrs={"itemprop": "name"}) or soup.find("h1")
        family = h1.get_text(" ", strip=True) if h1 else ""
        desc = ""
        if h1:
            nxt = h1.find_next_sibling("p") or h1.find_next("p")
            desc = nxt.get_text(" ", strip=True)[:1200] if nxt else ""
        out: List[ProductRaw] = []
        table = soup.select_one("table.table-variant")
        if not table:
            return out
        _hdr = " ".join(x.get_text(" ", strip=True) for x in table.select("thead th") if x.get_text(" ", strip=True).lower().startswith("cena"))
        _hm = re.search(r"cena za\s*(m\s*2|m²|[^\s]+)", _hdr.lower())
        hdr_unit = re.sub(r"\s+", "", _hm.group(1)).replace("²", "2") if _hm else ""
        for tr in table.select("tbody tr[data-search-string]"):
            tds = tr.find_all("td")
            if len(tds) < 4:
                continue
            strong = tds[1].find("strong")
            art = (strong.get("title") or "").strip() if strong else ""
            vname = strong.get_text(" ", strip=True) if strong else ""
            status = (tr.get("data-product-status") or "").strip()
            spec = tds[2].get_text(" ", strip=True)
            price_el = tds[3].find(attrs={"itemprop": "price"})
            net = _num(price_el.get_text(" ", strip=True)) if price_el else None
            gross = _num(price_el.get("title") or "") if price_el else None
            if gross is None and net is not None:
                gross = round(net * 1.23, 2)
            tier = tds[3].find("span")
            tier_txt = tier.get_text(" ", strip=True) if tier else ""
            # Jednotka ceny: „od 1 bm“ / „od 1 ks“ … (m², bm = cena za meter → nie je cena za kus)
            _um = re.search(r"od\s*[\d.,]+\s*([^\s]+)", tier_txt)
            unit = (_um.group(1).lower().replace("²", "2") if _um and not _um.group(1).startswith("€") else "").strip(".,") or hdr_unit
            dim = (tr.get("data-dimension") or "").strip()
            img = tds[0].find("img")
            img_url = urljoin(BASE, img.get("data-original") or img.get("src") or "") if img else ""
            if not art or gross is None:
                continue
            name, brand = clean_name(family, vname, spec)
            mlabel = metre_label(unit)
            if mlabel:
                # cena ideo je za 1 bm / 1 m² → predávame po metroch (1 ks = 1 jednotka), názov to uvádza
                name = metre_name(name, dim, mlabel)
                unit = "bm" if mlabel == "bm" else "m2"
            elif dim and dim.lower() not in name.lower():
                name = f"{name} {dim}".strip()
            instock = status.lower().startswith("skladom")
            cat = self._category_for(url, f"{family} {vname} {spec}")
            out.append(ProductRaw(
                name=name, source="ideo", supplier_url=f"{url}#{art}", sku=f"IDEO-{art}", brand=brand,
                description=desc, short_description=((metre_note(dim, mlabel) + " ") if mlabel else "") + desc[:240], cost_price=f"{gross:.2f}",
                stock_status="instock" if instock else "onbackorder",
                delivery_text="2–3 pracovné dni" if instock else "na objednávku",
                attributes={"Balenie": spec} if spec else {},
                existing_images=[img_url] if img_url else [],
                raw_extra={"_sg_supplier": "ideo", "_sg_supplier_art_no": art, "catalog_url": url,
                           "price_basis": f"ideo dealer {net} € bez DPH / {gross} € s DPH ({tier_txt})",
                           "unit_cost": gross, "stock_text": status, "sg_category_path": cat or [],
                           "_sg_price_unit": unit, "_sg_dimension": dim, "_sg_unit_label": mlabel or "", "_sg_unit_verified": "1" if unit else "",
                           "media_source": "ideo.sk", "media_allowed": "pending"},
            ))
        return out
