"""Unit testy pre spoločný PL -> SK prekladač a ošetrenie term_exists v oboch botoch."""

from __future__ import annotations

import os
import sys
from unittest.mock import MagicMock

import requests

_BOT_DIR = os.path.dirname(os.path.abspath(__file__))
if _BOT_DIR not in sys.path:
    sys.path.insert(0, _BOT_DIR)

import import_carfrance24 as cf
import import_toyo_parts as itp
import pl_sk_translate as tr


def test_auris_przycisk_kontroli_trakcji_clean_slovak() -> None:
    out1 = tr.translate_pl_to_sk("Auris II Przycisk Kontroli Trakcji ESP Off")
    assert out1 == "Auris II tlačidlo kontroly trakcie ESP Off"
    assert tr.find_untranslated_polish(out1) == []

    # Aj pri spätnej oprave názvu, kde už ostalo „Przycisk prepínač“
    out2 = tr.translate_pl_to_sk("Auris II Przycisk prepínač Kontroli Trakcji ESP Off")
    assert out2 == "Auris II tlačidlo kontroly trakcie ESP Off"
    assert tr.find_untranslated_polish(out2) == []


def test_deduplication_and_side_collapsing() -> None:
    assert tr.translate_pl_to_sk("prepínač prepínač svetiel") == "Prepínač svetiel"
    assert tr.translate_pl_to_sk("tlačidlo tlačidlo ESP") == "Tlačidlo ESP"
    out = tr.translate_pl_to_sk("Corolla E21 ramienko stierača Szyby Czołowej Wycieraczka pravé pravá")
    assert out == "Corolla E21 ramienko stierača čelného skla pravé"
    assert tr.find_untranslated_polish(out) == []

    out_side = tr.translate_pl_to_sk("RAV4 V rameno nápravy predný ľavý predný Zawieszenia Przedniego 48069-42070")
    assert "predný ľavý" in out_side
    assert "predný ľavý predný" not in out_side
    assert tr.find_untranslated_polish(out_side) == []


def test_real_toyo_and_carfrance_titles_have_zero_polish_leaks() -> None:
    samples = [
        "Corolla E21 kryt Boczna Komory Silnika ľavá 51444-02320",
        "Corolla E21 Podszybie predné Szyby Czołowej Plastikowe (55783-02290)",
        "Corolla E21 Kombi Sedan Hatchback Zawias Maski Pokrywy Silnika ľavý 1l0",
        "Corolla E21 Kombi Hatchback Ślizg držiak Zderzaka Przedniego predný pravý (52115-02330)",
        "Auris II Taśma Kierownicy Zwijak Airbag",
        "Yaris Auris Prius Plus poistka Baterii Trakcyjnej Hybrydowej",
        "Toyota Lexus lampička Oświetlenia Wnetrza",
        "RAV4 V Plug-in Hybrid Gniazdo Ładowania Baterii Gniazdko Wtyczka Kabel",
        "Toyota Lexus Nakrętki DO Kół 8 Sztuk",
        "Zbiornik Płynu Fap Dpf C4 II 1606340280 Citroen Peugeot",
        "Opornica Wentylatora Opel Corsa C 90535076 102596 40",
        "Wtryski Paliwa 1.6 e - hdi 0445110340",
        "Korek Wlewu Płynu Chłodzenia Opel Corsa",
        "Ventilátor nadmuchu Opel Corsa Bez AC 006457P",
        "Lampa zadný pravá Opel Corsa C 90114337",
    ]
    for title in samples:
        translated = tr.translate_pl_to_sk(title)
        assert tr.find_untranslated_polish(translated) == [], f"Polish leak in: {title} -> {translated}"


def test_preserves_oem_codes_and_acronyms() -> None:
    out = tr.translate_pl_to_sk("Riadiaca jednotka Sensor Airbag Seat Skoda Vw 5WK43340 1T0 909 606")
    assert "5WK43340" in out
    assert "1T0" in out
    assert "VW" in out

    out2 = tr.translate_pl_to_sk("Vzduchový filter Purflux A1159 | 1444TF | 1444VQ")
    assert "1444TF" in out2
    assert "1444VQ" in out2

    out3 = tr.translate_pl_to_sk("CHR C-HR I Ślizg držiak Zderzaka Tylnego Pod Lampę pravý zadný (52562-F4010)")
    assert "52562-F4010" in out3


def test_toyo_ensure_category_path_reuses_term_exists_id() -> None:
    wc = itp.SmartGarazWC("https://example.test", "ck", "cs")
    wc._cats_loaded = True
    wc._cat_cache = {("náhradné diely", 0): 10}

    resp = MagicMock()
    resp.text = '{"code":"term_exists","message":"Term exists","data":{"status":400,"resource_id":777}}'
    http_err = requests.HTTPError("400 Client Error", response=resp)

    wc._req = MagicMock(side_effect=http_err)
    leaf_id = wc.ensure_category_path(["Náhradné diely", "Elektro & senzory"])
    assert leaf_id == 777
    assert wc._cat_cache[("elektro & senzory", 10)] == 777


def test_carfrance_ensure_category_path_reuses_term_exists_id() -> None:
    wc = cf.WooClient("https://example.test", "ck", "cs")

    def fake_req(method: str, endpoint: str, **kwargs):
        if method == "GET":
            return []
        raise RuntimeError(
            'WC POST products/categories HTTP 400: {"code":"term_exists","data":{"status":400,"resource_id":888}}'
        )

    wc._req = MagicMock(side_effect=fake_req)
    ids = wc.ensure_category_path(["Náhradné diely"])
    assert ids == [{"id": 888}]
    assert wc._cat_cache[("náhradné diely", 0)] == 888
