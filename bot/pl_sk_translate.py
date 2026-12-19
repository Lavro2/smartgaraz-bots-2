"""Spoločný PL -> SK prekladač názvov autodielov pre toyo-parts.pl a carfrance24.pl.

Pipeline:
1. Ochrana OEM čísel, kódov motorov/modelov, značiek a skratiek (placeholdery ZQXnZ).
2. Plný neurónový strojový preklad PL -> SK (s in-memory + disk cache):
   - clients5.google.com/translate_a/t?client=dict-chrome-ex&sl=pl&tl=sk
   - translate.googleapis.com/translate_a/single?client=gtx&sl=pl&tl=sk&dt=t
   - api.mymemory.translated.net/get?langpair=pl|sk
   + bezpečný offline fallback na lokálny auto-slovník pri nedostupnosti siete.
3. Obnovenie chránených tokenov + post-MT auto-glosár (oprava auto-termínov,
   odstránenie prípadných zvyškových poľských slov a poľskej diakritiky).
4. Čistenie duplicitných slov, zdvojených smerov (napr. „pravý pravá“),
   zachovanie skratiek (ABS, ESP, FAP, DPF, LED, ŠPZ, OEM, ...) a pekná slovenčina.
"""

from __future__ import annotations

import html
import json
import logging
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional, Tuple

LOG = logging.getLogger("pl_sk_translate")

# ---------------------------------------------------------------------------
# Cache (in-memory + perzistentná disková cache)
# ---------------------------------------------------------------------------
_CACHE_PATH = Path(__file__).resolve().parent / "data" / "pl_sk_translate_cache.json"
_CACHE_LOCK = threading.Lock()
_MT_CACHE: Dict[str, str] = {}
_CACHE_LOADED = False
_CACHE_DIRTY = 0

_POLISH_DIACRITICS_RE = re.compile(r"[łąęśćźżńŁĄĘŚĆŹŻŃ]")


def _load_cache() -> None:
    global _CACHE_LOADED
    if _CACHE_LOADED:
        return
    with _CACHE_LOCK:
        if _CACHE_LOADED:
            return
        try:
            if _CACHE_PATH.is_file():
                raw = json.loads(_CACHE_PATH.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for k, v in raw.items():
                        if isinstance(k, str) and isinstance(v, str):
                            _MT_CACHE[k] = v
        except Exception:
            pass
        _CACHE_LOADED = True


def _save_cache(force: bool = False) -> None:
    global _CACHE_DIRTY
    with _CACHE_LOCK:
        if not force and _CACHE_DIRTY < 10:
            return
        try:
            _CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp = _CACHE_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(_MT_CACHE, ensure_ascii=False, indent=0), encoding="utf-8")
            os.replace(tmp, _CACHE_PATH)
            _CACHE_DIRTY = 0
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 1) Ochrana OEM čísel, modelov, značiek a skratiek pred strojom MT
# ---------------------------------------------------------------------------
_PROTECT_PATTERNS: List[re.Pattern] = [
    # Viacslovné technické výrazy a značky/modely
    re.compile(
        r"\b(?:"
        r"ESP\s+Off|Plug-in\s+Hybrid|Plug-in|FAP\s+DPF|DPF\s+FAP|Air\s+Bag|Start-Stop|"
        r"Alfa\s+Romeo|Mercedes-Benz|Land\s+Rover|"
        r"Corolla\s+Cross|Corolla\s+E\d+|RAV4\s+(?:II|III|IV|V|VI)|Auris\s+(?:I|II)|"
        r"Yaris\s+Cross|Yaris\s+(?:I|II|III|IV)|Prius\s+Plus|C-HR\s+I|C-HR|"
        r"C4\s+II|Scenic\s+III|Partner\s+II|Corsa\s+[A-F]|Astra\s+[A-K]|"
        r"Nový\s+originálny\s+diel|Použitý\s+diel"
        r")\b",
        re.IGNORECASE,
    ),
    # Motorizácie typu „1.6 e - hdi“, „1.2 16V“, „1.5 T4“, „2.5 Hybrid“
    re.compile(r"\b\d\.\d\s*(?:e\s*-\s*hdi|hdi|tdi|dci|tce|jtd|vti|thp|cdti|tsi|tfsi|t4|16v|8v|hybrid)\b", re.IGNORECASE),
    # Značky áut a modely
    re.compile(
        r"\b(?:"
        r"Toyota|Lexus|Peugeot|Citroen|Citroën|Renault|Opel|Fiat|Dacia|Nissan|Mazda|"
        r"Skoda|Škoda|Seat|Audi|Volkswagen|Volvo|Ford|Honda|Hyundai|Kia|Suzuki|Subaru|"
        r"Mitsubishi|Bosch|Siemens|Valeo|Denso|Purflux|Purflx|Climatronic|ISOFIX|"
        r"Corolla|Auris|Yaris|Prius|Avensis|Camry|Hilux|Aygo|Verso|C-HR|CHR|RAV4|"
        r"Megane|Clio|Kangoo|Laguna|Espace|Koleos|Talisman|Trafic|Master|Modus|"
        r"Boxer|Ducato|Jumper|Berlingo|Partner|Duster|Logan|Doblo|Punto|Bravo|"
        r"Multipla|Marea|Giulia|Corsa|Astra|Vectra|Zafira|Insignia|Passat|Touran|"
        r"Polo|Golf|Qashqai|Primastar|Aircross|Kombi|Sedan|Hatchback|Lift|Cbox"
        r")\b",
        re.IGNORECASE,
    ),
    # OEM a katalógové kódy (čísla s pomlčkami alebo alfanumerické kódy s číslicami, dĺžka >= 3)
    re.compile(r"\b(?=[A-Za-z0-9\-]*\d)[A-Za-z0-9]{2,}(?:-[A-Za-z0-9]+)+\b"),
    re.compile(r"\b(?=[A-Za-z0-9]*\d)(?=[A-Za-z0-9]*[A-Za-z])[A-Za-z0-9]{3,}\b"),
    re.compile(r"\b\d{4,}\b"),
    # Skratky
    re.compile(r"\b(?:ABS|ESP|EGR|DPF|FAP|LED|ECU|OEM|OE|VW|GM|PSA|HDI|JTD|TDI|DCI|TCE|VTI|THP|AC|DC|USB|TPMS|SRS|CAN|CVT|KB|HC|ŠPZ)\b"),
]


def _protect_tokens(text: str) -> Tuple[str, List[str]]:
    """Nahradí OEM čísla, modely a značky neutrálnymi zástupcami ZQXnZ."""
    tokens: List[str] = []

    def _repl(match: re.Match) -> str:
        val = match.group(0)
        if re.fullmatch(r"ZQX\d+Z", val):
            return val
        idx = len(tokens)
        tokens.append(val)
        return f"ZQX{idx}Z"

    out = text
    for rx in _PROTECT_PATTERNS:
        out = rx.sub(_repl, out)
    return out, tokens


def _restore_tokens(text: str, tokens: List[str]) -> str:
    """Obnoví chránené tokeny ZQXnZ (aj ak MT zmení veľkosť písmen alebo pridá medzeru)."""
    def _repl(match: re.Match) -> str:
        idx = int(match.group(1))
        if 0 <= idx < len(tokens):
            return tokens[idx]
        return match.group(0)

    return re.sub(r"ZQX\s*(\d+)\s*Z", _repl, text, flags=re.IGNORECASE)


# ---------------------------------------------------------------------------
# 2) Online strojový preklad PL -> SK (s kaskádou 3 endpointov + cache)
# ---------------------------------------------------------------------------
def _call_clients5_google(text: str, timeout: float = 8.0) -> Optional[str]:
    qs = urllib.parse.urlencode({"client": "dict-chrome-ex", "sl": "pl", "tl": "sk", "q": text})
    req = urllib.request.Request(
        f"https://clients5.google.com/translate_a/t?{qs}",
        headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if resp.status != 200:
            return None
        data = json.loads(resp.read().decode("utf-8"))
    if isinstance(data, list) and data:
        if isinstance(data[0], str):
            return data[0]
        if isinstance(data[0], list) and data[0] and isinstance(data[0][0], str):
            return data[0][0]
    return None


def _call_googleapis_gtx(text: str, timeout: float = 8.0) -> Optional[str]:
    qs = urllib.parse.urlencode({"client": "gtx", "sl": "pl", "tl": "sk", "dt": "t", "q": text})
    req = urllib.request.Request(
        f"https://translate.googleapis.com/translate_a/single?{qs}",
        headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if resp.status != 200:
            return None
        data = json.loads(resp.read().decode("utf-8"))
    if isinstance(data, list) and data and isinstance(data[0], list):
        parts = [seg[0] for seg in data[0] if isinstance(seg, list) and seg and isinstance(seg[0], str)]
        if parts:
            return "".join(parts)
    return None


def _call_mymemory(text: str, timeout: float = 8.0) -> Optional[str]:
    qs = urllib.parse.urlencode({"q": text, "langpair": "pl|sk"})
    req = urllib.request.Request(
        f"https://api.mymemory.translated.net/get?{qs}",
        headers={"User-Agent": "SmartGarazBot/1.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if resp.status != 200:
            return None
        data = json.loads(resp.read().decode("utf-8"))
    if isinstance(data, dict):
        if data.get("quotaFinished"):
            return None
        rd = data.get("responseData") or {}
        tr = rd.get("translatedText")
        if isinstance(tr, str) and tr.strip() and "MYMEMORY WARNING" not in tr.upper():
            return tr.strip()
    return None


def _machine_translate_pl_sk(text: str) -> Optional[str]:
    """Preloží text cez kaskádu bezplatných MT endpointov s in-memory a diskovou cache."""
    global _CACHE_DIRTY
    if os.environ.get("PL_SK_DISABLE_MT") == "1":
        return None
    key = text.strip()
    if not key:
        return ""
    _load_cache()
    with _CACHE_LOCK:
        if key in _MT_CACHE:
            return _MT_CACHE[key]

    for fn in (_call_clients5_google, _call_googleapis_gtx, _call_mymemory):
        try:
            res = fn(key)
            if res and res.strip():
                cleaned = html.unescape(res).strip()
                with _CACHE_LOCK:
                    _MT_CACHE[key] = cleaned
                    _CACHE_DIRTY += 1
                _save_cache(force=False)
                return cleaned
        except Exception as exc:
            LOG.debug("MT provider %s zlyhal: %s", fn.__name__, exc)
            continue
    return None


# ---------------------------------------------------------------------------
# 3) Viacslovné poľské frázy + post-MT auto-glosár
# ---------------------------------------------------------------------------
PL_TO_SK_REGEX_PHRASES: List[Tuple[str, str]] = [
    (r"\b(?:zestaw|sada)\s+do\s+holowania\s+ucho\s+hak\b", "sada na ťahanie ťažné oko hák"),
    (r"\bdo\s+holowania\b", "na ťahanie"),
    (r"\bwa[łl]ek\s+(?:rozrz[ąa]du|rozvodov)\b", "vačkový hriadeľ"),
    (r"\bpoduszka\s+(?:pasa[żz]era|spolujazdca)\s+air\s*bag\b", "airbag spolujazdca"),
    (r"\bpoduszka\s+(?:kierowcy|vodi[čc]a)\s+air\s*bag\b", "airbag vodiča"),
    (r"\bpoduszka\s+air\s*bag\b", "airbag"),
    (r"\bspinka\s+drut\s+rury\b", "spona / poistný drôt trubky"),
    (r"\bwysprz[ęe]glik\b", "spojkové vypínacie ložisko"),
    (r"\bprzycisk\s+prze[łl][ąa]cznik\s+kontroli\s+trakcji\b", "tlačidlo kontroly trakcie"),
    (r"\bprzycisk\s+prep[íi]na[čc]\s+kontroli\s+trakcji\b", "tlačidlo kontroly trakcie"),
    (r"\bprzycisk\s+kontroli\s+trakcji\b", "tlačidlo kontroly trakcie"),
    (r"\bprze[łl][ąa]cznik\s+kontroli\s+trakcji\b", "prepínač kontroly trakcie"),
    (r"\bprzycisk\s+p(?:od)?noszenia\s+(?:i\s+)?opuszczania\s+szyb[y]?\b", "tlačidlo ovládania okien"),
    (r"\bprzycisk\s+p(?:od)?noszenia\s+i\s+opuszczania\b", "tlačidlo ovládania okien"),
    (r"\bprzycisk\s+podnoszenia\s+szyb[y]?\b", "tlačidlo ovládania okien"),
    (r"\bprze[łl][ąa]cznik\s+manetka\s+kierunkowskaz(?:u|[óo]w)\b", "prepínač / páčka smeroviek"),
    (r"\bprze[łl][ąa]cznik\s+manetka\s+wycieraczk(?:i|ek)\b", "prepínač / páčka stieračov"),
    (r"\bprze[łl][ąa]cznik\s+zespolony\b", "združený prepínač pod volant"),
    (r"\bprze[łl][ąa]czniki\s+[śs]wiate[łl]\b", "prepínače svetiel"),
    (r"\bprze[łl][ąa]cznik\s+[śs]wiate[łl]\b", "prepínač svetiel"),
    (r"\bmanetka\s+kierunkowskaz(?:u|[óo]w)\b", "páčka smeroviek"),
    (r"\bmanetka\s+wycieraczk(?:i|ek)\b", "páčka stieračov"),
    (r"\bta[śs]ma\s+kierownicy\s+zwijak\s+air\s*bag\b", "krúžok airbagu pod volant"),
    (r"\bta[śs]ma\s+zwijacz\s+air\s*bag\b", "krúžok airbagu pod volant"),
    (r"\bta[śs]ma\s+kierownicy\s+air\s*bag\b", "krúžok airbagu pod volant"),
    (r"\bta[śs]ma\s+air\s*bag\b", "krúžok airbagu pod volant"),
    (r"\bta[śs]ma\s+kierownicy\b", "krúžok airbagu pod volant"),
    (r"\bpoduszka\s+powietrzna\s+air\s*bag\s+fotela\s+fotelowa\s+kierowcy\b", "bočný airbag sedadla vodiča"),
    (r"\bpoduszka\s+powietrzna\s+air\s*bag\s+fotela\s+fotelowa\s+pasa[żz]era\b", "bočný airbag sedadla spolujazdca"),
    (r"\bpoduszka\s+powietrzna\s+fotela\s+kierowcy\b", "bočný airbag sedadla vodiča"),
    (r"\bpoduszka\s+powietrzna\s+fotela\s+pasa[żz]era\b", "bočný airbag sedadla spolujazdca"),
    (r"\bpoduszka\s+powietrzna\s+kierowcy\b", "airbag vodiča"),
    (r"\bpoduszka\s+powietrzna\s+pasa[żz]era\b", "airbag spolujazdca"),
    (r"\bpoduszka\s+powietrzna\b", "airbag"),
    (r"\bkurtyna\s+powietrzna\b", "hlavový airbag"),
    (r"\bpodszybie\s+przednie\s+metalowe\s+metal\b", "predné kovové torpédo pod čelné sklo"),
    (r"\bpodszybie\s+predn[ée]\s+metalowe\s+metal\b", "predné kovové torpédo pod čelné sklo"),
    (r"\bpodszybie\s+przednie\s+szyby\s+czo[łl]owej\s+plastikowe\b", "predné plastové torpédo pod čelné sklo"),
    (r"\bpodszybie\s+predn[ée]\s+szyby\s+czo[łl]owej\s+plastikowe\b", "predné plastové torpédo pod čelné sklo"),
    (r"\bpodszybie\s+przednie\b", "predné torpédo pod čelné sklo"),
    (r"\bszyby\s+czo[łl]owej\s+przedniej\b", "čelného skla"),
    (r"\bszyby\s+przedniej\s+czo[łl]owej\b", "čelného skla"),
    (r"\bszyby\s+czo[łl]owej\b", "čelného skla"),
    (r"\bszyba\s+czo[łl]owa\b", "čelné sklo"),
    (r"\bszyba\s+przednia\b", "čelné sklo"),
    (r"\bszyba\s+tylna\b", "zadné sklo"),
    (r"\bszyba\s+boczna\b", "bočné sklo"),
    (r"\bnagrzewnica\s+powietrza\s+climatronic\s+wentylator\b", "kúrenie / ventilátor Climatronic"),
    (r"\bnagrzewnica\s+powietrza\b", "kúrenie / radiátor kúrenia"),
    (r"\bnagrzewnica\s+klimatyzacji\b", "radiátor kúrenia"),
    (r"\bprzek[łl]adnia\s+kierownicza\s+maglownica\b", "hrebeňové riadenie (prevodka riadenia)"),
    (r"\bprzek[łl]adnia\s+kierownicza\b", "hrebeňové riadenie"),
    (r"\blampk?a\s+o[śs]wietlenia\s+tablicy\s+rejestracyjnej\b", "lampička osvetlenia ŠPZ"),
    (r"\blampk?a\s+o[śs]wietlenia\s+wn[ęe]trza\b", "lampička osvetlenia interiéru"),
    (r"\blusterko\s+wsteczne\b", "spätné zrkadlo"),
    (r"\bkorek\s+wlewu\s+p[łl]ynu\s+ch[łl]odz(?:enia|niczego)\b", "viečko nádržky chladiacej kvapaliny"),
    (r"\bzbiornik\s+p[łl]ynu\b", "nádržka kvapaliny"),
    (r"\bopornica\s+wentylatora\b", "odpor ventilátora"),
    (r"\bwentylator\s+nadmuchu\b", "ventilátor kúrenia"),
    (r"\bwtryski\s+paliwa\b", "vstrekovače paliva"),
    (r"\bprzepustnica\s+powietrza\b", "škrtiaca klapka vzduchu"),
    (r"\bprzep[łl]ywomierz\s+powietrza\b", "váha vzduchu"),
    (r"\blistwa\s+wtryskowa\b", "vstrekovacia lišta"),
    (r"\bzestaw\s+startowy\b", "štartovacia sada"),
    (r"\b[łl]a[ńn]cuch\s+rozrz[ąa]du\b", "rozvodová reťaz"),
    (r"\bpasek\s+rozrz[ąa]du\b", "rozvodový remeň"),
    (r"\bklocki\s+hamulcowe\b", "brzdové doštičky"),
    (r"\btarcze\s+hamulcowe\b", "brzdové kotúče"),
    (r"\bzacisk\s+hamulcowy\b", "brzdový strmeň"),
    (r"\bsonda\s+lambda\b", "lambda sonda"),
    (r"\bskrzynia\s+bieg[óo]w\b", "prevodovka"),
    (r"\bskrzynka\s+bezpiecznik[óo]w\b", "poistková skrinka"),
    (r"\bfiltr\s+powietrza\b", "vzduchový filter"),
    (r"\bfiltr\s+oleju\b", "olejový filter"),
    (r"\bfiltr\s+paliwa\b", "palivový filter"),
    (r"\bfiltr\s+kabinowy\b", "kabínový filter"),
    (r"\bdywaniki\s+gumowe\b", "gumové rohože"),
    (r"\bklapa\s+baga[żz]nika\b", "veko batožinového priestoru"),
    (r"\bdeska\s+rozdzielcza\b", "palubná doska"),
    (r"\bpas\s+bezpiecze[ńn]stwa\b", "bezpečnostný pás"),
    (r"\brami[ęe]\s+wycieraczki\b", "ramienko stierača"),
    (r"\bmechanizm\s+wycieraczek\b", "mechanizmus stieračov"),
    (r"\blampa\s+tylna\b", "zadné svetlo"),
    (r"\blampa\s+przednia\b", "predný svetlomet"),
    (r"\bzderzak\s+przedni\b", "predný nárazník"),
    (r"\bzderzak\s+tylny\b", "zadný nárazník"),
    (r"\bb[łl]otnik\s+przedni\b", "predný blatník"),
    (r"\bb[łl]otnik\s+tylny\b", "zadný blatník"),
]

_COMPILED_PHRASES: List[Tuple[re.Pattern, str]] = [
    (re.compile(pat, re.IGNORECASE), rep) for pat, rep in PL_TO_SK_REGEX_PHRASES
]

# Post-MT auto-glosár (opraví najčastejšie nepresnosti strojového prekladu pre autodiely)
_POST_MT_FIXES: List[Tuple[re.Pattern, str]] = [
    (re.compile(r"\bva[čc]kov[ýy]\s+hriade[ľl]\s+rozvodov\b", re.I), "vačkový hriadeľ"),
    (re.compile(r"\bhriade[ľl]\s+rozvodov\b", re.I), "vačkový hriadeľ"),
    (re.compile(r"\bairbag\s+spolujazdca\s+airbag\b", re.I), "airbag spolujazdca"),
    (re.compile(r"\bairbag\s+vodi[čc]a\s+airbag\b", re.I), "airbag vodiča"),
    (re.compile(r"\bvank[úu][šs]\s+spolujazdca\s+airbag\b", re.I), "airbag spolujazdca"),
    (re.compile(r"\bvank[úu][šs]\s+vodi[čc]a\s+airbag\b", re.I), "airbag vodiča"),
    (re.compile(r"\bvank[úu][šs]\s+airbag\b", re.I), "airbag"),
    (re.compile(r"\buvo[ľl][ňn]ovacie\s+lo[žz]isko\b", re.I), "spojkové vypínacie ložisko"),
    (re.compile(r"\bklip\s+dr[ôo]tu\s+potrubia\b", re.I), "spona / poistný drôt trubky"),
    (re.compile(r"\bklip\s+dr[ôo]t\s+trubky\b", re.I), "spona / poistný drôt trubky"),
    # Google MT preloží „nagrzewnica powietrza“ na „ohrievač vzduchu“ → chceme slovenské „kúrenie“
    (re.compile(r"\bohrieva[čc]\s+vzduchu\b", re.I), "kúrenie / ohrievač vzduchu"),
    # Google MT pri zmiešanom texte niekedy preloží SK „blatník“ nesprávne ako „prázdna“
    (re.compile(r"\bpr[áa]zdna\s+li[šs]ta\b", re.I), "lišta blatníka"),
    # „uzáver plniaceho hrdla chladiacej kvapaliny“ -> prirodzenejšie „viečko nádržky chladiacej kvapaliny“
    (re.compile(r"\buz[áa]ver\s+plniaceho\s+hrdla\s+chladiacej\s+kvapaliny\b", re.I), "viečko nádržky chladiacej kvapaliny"),
    (re.compile(r"\bsp[íi]na[čc]\s+smerov[ýy]ch\s+svetiel\b", re.I), "prepínač smeroviek"),
    (re.compile(r"\bprekl[áa]da[čc]\s+riadenia\b", re.I), "hrebeňové riadenie"),
    (re.compile(r"\bpl[áa]tn[ýy]\s+kolesa\b", re.I), "podblatník"),
    (re.compile(r"\bkomora\s+motora\b", re.I), "motorového priestoru"),
]

PL_TO_SK_WORDS: Dict[str, str] = {
    "wałek": "vačkový hriadeľ", "walek": "vačkový hriadeľ",
    "wysprzęglik": "spojkové vypínacie ložisko", "wysprzeglik": "spojkové vypínacie ložisko",
    "spinka": "spona", "drut": "poistný drôt", "rury": "trubky",
    "holowania": "ťahania", "ucho": "ťažné oko", "hak": "hák",
    "poduszka": "airbag",
    "lewy": "ľavý", "lewa": "ľavá", "lewe": "ľavé", "lewych": "ľavých", "lewego": "ľavého", "lewej": "ľavej",
    "prawy": "pravý", "prawa": "pravá", "prawe": "pravé", "prawych": "pravých", "prawego": "pravého", "prawej": "pravej",
    "przód": "predný", "przod": "predný", "przedni": "predný", "przednia": "predná", "przednie": "predné",
    "przednich": "predných", "przedniego": "predného", "przedniej": "prednej",
    "tył": "zadný", "tyl": "zadný", "tylny": "zadný", "tylna": "zadná", "tylne": "zadné",
    "tylnych": "zadných", "tylnego": "zadného", "tylnej": "zadnej",
    "góra": "horný", "górny": "horný", "górna": "horná", "górne": "horné",
    "dół": "spodný", "dolny": "spodný", "dolna": "spodná", "dolne": "spodné",
    "środkowy": "stredný", "środkowa": "stredová", "środkowe": "stredové",
    "boczny": "bočný", "boczna": "bočná", "boczne": "bočné", "bocznych": "bočných",
    "wewnętrzny": "vnútorný", "wewnętrzna": "vnútorná", "wewnętrzne": "vnútorné",
    "zewnętrzny": "vonkajší", "zewnętrzna": "vonkajšia", "zewnętrzne": "vonkajšie",
    "kierowcy": "vodiča", "pasażera": "spolujazdca", "trzecie": "tretie",
    "hybryda": "Hybrid", "komplet": "komplet", "kompletny": "kompletný", "kompletna": "kompletná", "kompletne": "kompletné",
    "oryginał": "originál", "oryginal": "originál", "oryginalny": "originálny", "oryginalna": "originálna",
    "nowy": "nový", "nowa": "nová", "nowe": "nové",
    "używany": "použitý", "uzywany": "použitý", "używana": "použitá", "używane": "použité",
    "regenerowany": "repasovaný", "metalowe": "kovové", "plastikowe": "plastové", "gumowe": "gumové",
    "fotochromatyczne": "samostmievacie", "sztuk": "ks", "sztuki": "ks",
    "drzwi": "dvere", "błotnik": "blatník", "blotnik": "blatník", "błotnika": "blatníka", "blotnika": "blatníka",
    "zderzak": "nárazník", "zderzaka": "nárazníka", "maska": "kapota", "maski": "kapoty",
    "klapa": "veko kufra", "klapy": "veka kufra", "pokrywy": "veka", "bagażnik": "kufor", "bagażnika": "kufra",
    "dach": "strecha", "szyba": "sklo", "szyby": "skla", "podszybie": "torpédo pod čelné sklo", "podszybia": "torpéda",
    "lusterko": "zrkadlo", "lampa": "svetlo", "lampę": "svetlo", "lampka": "lampička", "reflektor": "svetlomet",
    "kierunkowskaz": "smerovka", "kierunkowskazu": "smerovky", "oświetlenia": "osvetlenia",
    "zamek": "zámok", "zamka": "zámku", "klamka": "kľučka", "zawias": "pánt", "podnośnik": "sťahovačka",
    "siłownik": "vzpera", "nadkole": "podblatník", "listwa": "lišta", "listwy": "lišty",
    "atrapa": "mriežka", "kratka": "mriežka", "zaślepka": "záslepka", "osłona": "kryt", "oslona": "kryt",
    "uchwyt": "držiak", "wspornik": "konzola", "ślizg": "klzný držiak", "podstawa": "držiak",
    "belka": "výstuha", "emblemat": "znak", "ramka": "rámik", "zakończenie": "zakončenie",
    "wypełnienie": "výplň", "wypelnienie": "výplň", "wygłuszenie": "odhlučnenie", "wygluszenie": "odhlučnenie",
    "podłogi": "podlahy", "wnętrza": "interiéru", "wnetrza": "interiéru", "pojazdu": "vozidla", "styropian": "polystyrén",
    "wycieraczka": "stierač", "wycieraczki": "stierača", "wycieraczek": "stieračov",
    "ramię": "ramienko", "ramienia": "ramienka", "mechanizm": "mechanizmus", "szyna": "koľajnica", "prowadnica": "vodiaca lišta",
    "przycisk": "tlačidlo", "przełącznik": "prepínač", "przelacznik": "prepínač", "manetka": "páčka",
    "stacyjka": "spínacia skrinka", "stacyjki": "spínacej skrinky", "wiązka": "kabeláž", "wiazka": "kabeláž",
    "wtyczka": "konektor", "gniazdo": "zásuvka", "gniazdko": "zásuvka", "ładowania": "nabíjania",
    "baterii": "batérie", "akumulator": "autobatéria", "akumulatora": "akumulátora",
    "czujnik": "snímač", "sterownik": "riadiaca jednotka", "komputer": "riadiaca jednotka",
    "moduł": "modul", "modul": "modul", "przekaźnik": "relé", "bezpiecznik": "poistka",
    "opornica": "odpor", "opornik": "odpor", "wyświetlacz": "displej", "licznik": "prístrojový panel",
    "zegary": "prístrojový panel", "głośnik": "reproduktor", "radio": "autorádio",
    "rozrusznik": "štartér", "alternator": "alternátor", "cewka": "cievka", "świeca": "sviečka",
    "taśma": "krúžok", "zwijak": "krúžok", "amortyzator": "tlmič", "sprężyna": "pružina",
    "wahacz": "rameno nápravy", "zwrotnica": "tehlica", "piasta": "náboj", "łożysko": "ložisko",
    "półoś": "poloos", "przegub": "kĺb", "krzyżak": "kĺb", "kolumna": "stĺpik", "kolumny": "stĺpika",
    "kierownica": "volant", "kierownicy": "volantu", "przekładnia": "prevodka riadenia", "maglownica": "hrebeňové riadenie",
    "wspomaganie": "posilňovač riadenia", "wspomagania": "posilňovača riadenia",
    "zacisk": "brzdový strmeň", "tarcza": "brzdový kotúč", "tarcze": "brzdové kotúče",
    "klocek": "brzdová doštička", "klocki": "brzdové doštičky", "felga": "disk kolesa",
    "koło": "koleso", "koła": "kolesa", "kół": "kolies", "nakrętki": "matice", "śruby": "skrutky",
    "silnik": "motor", "silnika": "motora", "silniczek": "motorček", "skrzynia": "prevodovka", "skrzyni": "prevodovky",
    "sprzęgło": "spojka", "chłodnica": "chladič", "chłodnic": "chladičov", "chłodzenia": "chladenia",
    "wentylator": "ventilátor", "wentylatora": "ventilátora", "dmuchawy": "ventilátora", "nadmuchu": "kúrenia",
    "nagrzewnica": "kúrenie", "parownik": "výparník", "sprężarka": "kompresor", "klimatyzacji": "klimatizácie",
    "pompa": "čerpadlo", "zbiornik": "nádrž", "zbiornika": "nádrže", "zbiorniczek": "nádržka",
    "korek": "viečko", "wlewu": "plnenia", "płynu": "kvapaliny", "wody": "vody", "oleju": "oleja",
    "paliwa": "paliva", "powietrza": "vzduchu", "ciśnienia": "tlaku", "podciśnienia": "podtlaku",
    "przewód": "hadica", "przewod": "hadica", "rura": "trubka", "rurka": "trubka", "wąż": "hadica",
    "zawór": "ventil", "zaworów": "ventilov", "przepustnica": "škrtiaca klapka", "przepływomierz": "váha vzduchu",
    "wtryskiwacz": "vstrekovač", "wtryski": "vstrekovače", "wtrysk": "vstrekovač",
    "turbosprężarka": "turbodúchadlo", "tłumik": "tlmič výfuku", "katalizator": "katalyzátor",
    "uszczelka": "tesnenie", "uszczelniacz": "gufero", "obudowa": "teleso", "głowicy": "hlavy valcov",
    "rozrządu": "rozvodov", "łańcuch": "reťaz", "napinacz": "napínač", "bagnet": "mierka oleja",
    "fotel": "sedadlo", "fotela": "sedadla", "kanapa": "zadná lavica", "kanapy": "zadnej lavice",
    "podłokietnik": "lakťová opierka", "schowek": "odkladacia schránka", "dywanik": "koberček",
    "dywaniki": "rohože", "półka": "plato", "kontroli": "kontroly", "trakcji": "trakcie",
}

_PRESERVE_UPPER = {
    "RAV4", "C-HR", "CHR", "ABS", "ESP", "EGR", "DPF", "FAP", "LED", "ECU",
    "ŠPZ", "OEM", "OE", "SUV", "4X4", "AWD", "4WD", "VVTI", "VVT-I", "D-4D",
    "D4D", "HSD", "PHEV", "EV", "AC", "DC", "USB", "ISOFIX", "UX", "NX", "RX",
    "IS", "ES", "GS", "LS", "CT", "LC", "LX", "GX", "GT86", "GR86", "MR2",
    "E21", "E210", "E15", "E18", "XA50", "XA40", "XA30", "XP13", "XP21",
    "T25", "T27", "II", "III", "IV", "V", "VI", "VII", "MAP", "MAF", "TPMS",
    "SRS", "CAN", "LIN", "CVT", "ATF", "VW", "GM", "PSA", "HDI", "JTD",
    "TDI", "DCI", "TCE", "VTI", "THP", "CDTI", "TSI", "TFSI", "BSI", "BSM",
    "RCZ", "KB", "HC",
}

POLISH_LEAK_WORDS = {
    "wałek", "walek", "wysprzęglik", "wysprzeglik", "spinka", "drut", "rury", "holowania", "poduszka",
    "przycisk", "przełącznik", "przelacznik", "manetka", "stacyjka", "wiązka",
    "czujnik", "osłona", "uchwyt", "wspornik", "przewód", "zbiornik", "zbiorniczek",
    "korek", "klamka", "podnośnik", "szyba", "szyby", "lusterko", "zderzak",
    "zderzaka", "błotnik", "błotnika", "maski", "klapy", "drzwi", "bagażnika",
    "silnika", "kierownicy", "wycieraczka", "wycieraczki", "wycieraczek",
    "oświetlenia", "chłodnic", "chłodnica", "wentylator", "wentylatora",
    "nagrzewnica", "opornica", "wtryski", "płynu", "podciśnienia", "ciśnienia",
    "podszybie", "podszybia", "zawias", "ślizg", "taśma", "zwijak", "szyna",
    "prowadnica", "nakrętki", "wypełnienie", "styropian", "gniazdo", "wtyczka",
    "nadmuchu", "wlewu", "kontroli", "trakcji", "przedniego", "tylnego",
    "przednich", "czołowej", "baterii", "trakcyjnej", "hybrydowej", "wnętrza",
    "wnetrza", "podłogi", "pojazdu", "grodziowej", "siedziska", "kanapy",
    "rurka", "rura", "rygla", "pokrywy", "akumulatora", "metalowe", "plastikowe",
    "fotochromatyczne", "wewnętrzne", "trzecie", "boczna", "listwa",
}

_SYNONYM_COLLAPSE: List[Tuple[re.Pattern, str]] = [
    (re.compile(r"\btla[čc]idlo\s+prep[íi]na[čc]\b", re.I), "tlačidlo"),
    (re.compile(r"\bprep[íi]na[čc]\s+tla[čc]idlo\b", re.I), "tlačidlo"),
    (re.compile(r"\bklzn[ýy]\s+dr[žz]iak\s+dr[žz]iak\b", re.I), "klzný držiak"),
    (re.compile(r"\bdr[žz]iak\s+dr[žz]iak\b", re.I), "držiak"),
    (re.compile(r"\bkryt\s+z[áa]slepka\b", re.I), "krytka"),
    (re.compile(r"\btrubka\s+hadica\b", re.I), "trubka"),
    (re.compile(r"\bhadica\s+trubka\b", re.I), "trubka"),
    (re.compile(r"\bmodu[łl]\s+riadiaca\s+jednotka\b", re.I), "riadiaca jednotka"),
    (re.compile(r"\b(prav[ýáé])\s+prav[ýáé]\b", re.I), r"\1"),
    (re.compile(r"\b([ľl]av[ýáé])\s+[ľl]av[ýáé]\b", re.I), r"\1"),
    (re.compile(r"\b(predn[ýáé])\s+predn[ýáé]\b", re.I), r"\1"),
    (re.compile(r"\b(zadn[ýáé])\s+zadn[ýáé]\b", re.I), r"\1"),
    (re.compile(r"\b(predn[ýáé])\s+([ľl]av[ýáé]|prav[ýáé])\s+predn[ýáé]\b", re.I), r"\1 \2"),
    (re.compile(r"\b(zadn[ýáé])\s+([ľl]av[ýáé]|prav[ýáé])\s+zadn[ýáé]\b", re.I), r"\1 \2"),
]

_STRIP_CONDITION_RE = re.compile(
    r"\b(?:orygina[łl]\s+nowy|nowy\s+orygina[łl]|u[żz]ywany\s+orygina[łl]|orygina[łl]\s+u[żz]ywany|"
    r"nowy\s+oryginalny|oryginalny\s+nowy|orygina[łl]|nowy|u[żz]ywany)\b",
    re.IGNORECASE,
)

# Slovník bežných už preložených SK slov, ktoré nechceme posielať do PL->SK MT (aby ich MT nepoplietlo)
_PROTECT_EXISTING_SK_RE = re.compile(
    r"\b(?:krytk?[ay]?|li[šs]t[ay]|p[áa]nt[y]?|z[áa]mok|k[ľl]u[čc]k[ay]|poistk[ay]|rel[ée]|k[áa]bel|trubk[ay]|hadic[ae]|n[áa]dr[žz]k[ay]|vie[čc]k[oa]|ventil[áa]tor[a]?|chladi[čc][a]?|tlmi[čc]|pru[žz]in[ay]|ramienk[oa]|sp[äa]tn[ée]|svetl[oa]|lampi[čc]k[ay]|tesnenie|lo[žz]isk[oa]|koles[oa]|volant[u]?|sedadl[oa]|dvere|skl[oa]|motor[a]?|v[ýy]stuh[ay]|podblatn[íi]k|k[úu]renie|odpor|blatn[íi]k[a]?|n[áa]razn[íi]k[a]?|kapot[ay]|stiera[čc][a]?|zrkadl[oa]|tla[čc]idl[oa]|"
    r"sn[íi]ma[čc]|dr[žz]iak|odhlu[čc]nenie|v[ýy]pl[ňn]|torp[ée]d[oa]|svetlomet|smerovk[ay]|"
    r"vstrekova[čc][e]?|prevodovk[ay]|riadiaca\s+jednotka|vzduchov[ýy]\s+filter|olejov[ýy]\s+filter|"
    r"va[čc]kov[ýy]\s+hriade[ľl]|airbag\s+spolujazdca|airbag\s+vodi[čc]a|spojkov[ée]\s+vyp[íi]nacie\s+lo[žz]isko|"
    r"spona\s*/\s*poistn[ýy]\s+dr[ôo]t\s+trubky|sada\s+na\s+[ťt]ahanie\s+[ťt]a[žz]n[ée]\s+oko\s+h[áa]k)\b",
    re.IGNORECASE,
)


def _apply_local_dict_and_cleanup(text: str) -> str:
    """Aplikuje lokálny PL->SK slovník, opravy auto-termínov, normalizáciu skratiek a deduplikáciu."""
    for rx, repl in _COMPILED_PHRASES:
        text = rx.sub(repl, text)
    for rx, repl in _POST_MT_FIXES:
        text = rx.sub(repl, text)

    tokens = text.split(" ")
    out_tokens: List[str] = []
    for tok in tokens:
        if not tok:
            continue
        clean = tok.strip(" ,;:-/()[]|")
        low = clean.lower()
        if low in PL_TO_SK_WORDS:
            repl = PL_TO_SK_WORDS[low]
            tok_out = re.sub(re.escape(clean), repl, tok, count=1) if clean else tok
            out_tokens.append(tok_out)
        else:
            upper_clean = clean.upper()
            has_digit = any(ch.isdigit() for ch in clean)
            if upper_clean in _PRESERVE_UPPER:
                out_tokens.append(re.sub(re.escape(clean), upper_clean, tok, count=1) if clean else tok)
            elif has_digit:
                out_tokens.append(tok)
            elif clean.isalpha() and tok.isupper() and len(clean) >= 3:
                out_tokens.append(tok.capitalize())
            else:
                out_tokens.append(tok)

    result = re.sub(r"\s+", " ", " ".join(out_tokens)).strip()

    for rx, repl in _SYNONYM_COLLAPSE:
        result = rx.sub(repl, result)
    result = re.sub(r"\b(\w+)(\s+\1)+\b", r"\1", result, flags=re.IGNORECASE)
    result = re.sub(r"\s*[,;|/]+\s*$", "", result)
    result = re.sub(r"\s{2,}", " ", result).strip()

    # Odstrániť prípadné zvyškové poľské znaky (ak by sa objavil vzácny vlastný tvar)
    if _POLISH_DIACRITICS_RE.search(result):
        result = result.translate(str.maketrans("łąęśćźżńŁĄĘŚĆŹŻŃ", "laesczznLAESCZZN"))

    if result:
        result = result[0].upper() + result[1:]
    return result


def translate_pl_to_sk(
    title_pl: str,
    *,
    condition: Optional[str] = None,
    strip_condition_tokens: bool = False,
    use_mt: bool = True,
) -> str:
    """Preloží poľský názov autodielu do prirodzenej slovenčiny (MT + auto-glosár + fallback)."""
    raw = html.unescape(str(title_pl or "")).strip()
    if not raw:
        return ""

    text = re.sub(r">(\S)", r"> \1", raw)
    text = re.sub(r"\bOpel\s+l\s+Corsa\b", "Opel Corsa", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text).strip()

    if strip_condition_tokens:
        text = _STRIP_CONDITION_RE.sub("", text)
        text = re.sub(r"\s+", " ", text).strip()

    # Predbežná oprava známych zmiešaných PL/SK a špecifických auto-fráz pred MT
    text = re.sub(r"\bwa[łl]ek\s+(?:rozrz[ąa]du|rozvodov)\b", "vačkový hriadeľ", text, flags=re.IGNORECASE)
    text = re.sub(r"\bpoduszka\s+(?:pasa[żz]era|spolujazdca)\s+air\s*bag\b", "airbag spolujazdca", text, flags=re.IGNORECASE)
    text = re.sub(r"\bpoduszka\s+(?:kierowcy|vodi[čc]a)\s+air\s*bag\b", "airbag vodiča", text, flags=re.IGNORECASE)
    text = re.sub(r"\bwysprz[ęe]glik\b", "spojkové vypínacie ložisko", text, flags=re.IGNORECASE)
    text = re.sub(r"\bspinka\s+drut\s+rury\b", "spona / poistný drôt trubky", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(?:zestaw|sada)\s+do\s+holowania\s+ucho\s+hak\b", "sada na ťahanie ťažné oko hák", text, flags=re.IGNORECASE)

    # 1) Ochrana OEM čísel, modelov, značiek a už preložených SK auto-slov
    protected, saved_tokens = _protect_tokens(text)

    def _protect_sk(m: re.Match) -> str:
        idx = len(saved_tokens)
        saved_tokens.append(m.group(0))
        return f"ZQX{idx}Z"

    protected = _PROTECT_EXISTING_SK_RE.sub(_protect_sk, protected)

    # 2) Pokus o plný neurónový preklad PL -> SK (ak v texte ostali nechránené slová)
    unprotected_letters = re.sub(r"ZQX\d+Z", "", protected)
    mt_result: Optional[str] = None
    if use_mt and re.search(r"[A-Za-ząćęłńóśźżĄĆĘŁŃÓŚŹŻ]{2,}", unprotected_letters):
        mt_raw = _machine_translate_pl_sk(protected)
        if mt_raw:
            mt_result = _restore_tokens(mt_raw, saved_tokens)

    # 3) Post-MT auto-glosár & čistenie (alebo offline fallback na lokálny slovník)
    working = mt_result if mt_result else text
    result = _apply_local_dict_and_cleanup(working)

    if condition == "new" and "nový" not in result.lower():
        result = f"{result} (Nový originálny diel)"
    elif condition == "used" and "použitý" not in result.lower():
        result = f"{result} (Použitý diel)"

    return result


def find_untranslated_polish(text: str) -> List[str]:
    """Vráti zoznam podozrivých nepreložených poľských slov alebo poľskej diakritiky v texte."""
    hits: List[str] = []
    if _POLISH_DIACRITICS_RE.search(text or ""):
        hits.append("polish_diacritics")
    words = re.findall(r"[A-Za-ząćęłńóśźżĄĆĘŁŃÓŚŹŻ]+", text or "")
    for w in words:
        lw = w.lower()
        if lw in POLISH_LEAK_WORDS and lw not in hits:
            hits.append(lw)
    return hits
