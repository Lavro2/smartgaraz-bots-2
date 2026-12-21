[... earlier output omitted: 658 lines, 26210 characters dropped from the start ...]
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
    retries: int = 4,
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
            time.sleep(min(20.0, 1.5 * (attempt + 1)))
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
