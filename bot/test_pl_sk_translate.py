"""Unit testy pre spoločný PL -> SK prekladač (MT + glosár + fallback) a term_exists."""

from __future__ import annotations

import os
import sys
from unittest.mock import MagicMock, patch

import requests

_BOT_DIR = os.path.dirname(os.path.abspath(__file__))
if _BOT_DIR not in sys.path:
    sys.path.insert(0, _BOT_DIR)

import import_carfrance24 as cf
import import_toyo_parts as itp
import pl_sk_translate as tr


def test_corolla_53827_02250_live_and_fallback() -> None:
    # Live MT test na reálnom poľskom názve aj rozbitom zmiešanom názve z webu
    src_pl = "Corolla E21 osłona wypełnienie wygłuszenie listwa błotnika prawa 53827-02250"
    out_live = tr.translate_pl_to_sk(src_pl)
    assert "53827-02250" in out_live
    assert "Corolla E21" in out_live
    assert tr.find_untranslated_polish(out_live) == [], f"Polish leak: {out_live}"

    src_mixed = "Corolla E21 kryt Wypełnienie odhlučnenie Listwa blatník pravé 53827-02250"
    out_mixed = tr.translate_pl_to_sk(src_mixed)
    assert "53827-02250" in out_mixed
    assert "blatník" in out_mixed.lower()
    assert tr.find_untranslated_polish(out_mixed) == [], f"Polish leak: {out_mixed}"

    # Offline fallback test (use_mt=False)
    out_offline = tr.translate_pl_to_sk(src_pl, use_mt=False)
    assert "53827-02250" in out_offline
    assert tr.find_untranslated_polish(out_offline) == [], f"Polish leak offline: {out_offline}"


def test_mocked_mt_preserves_placeholders_and_cleans_duplicates() -> None:
    with patch.object(
        tr,
        "_machine_translate_pl_sk",
        return_value="ZQX0Z kryt výplň a odhlučnenie pravého blatníka ZQX1Z",
    ) as mock_mt:
        out = tr.translate_pl_to_sk(
            "Corolla E21 osłona wypełnienie wygłuszenie błotnika prawa 53827-02250",
            use_mt=True,
        )
        assert mock_mt.called
        assert out == "Corolla E21 kryt výplň a odhlučnenie pravého blatníka 53827-02250"
        assert tr.find_untranslated_polish(out) == []


def test_mt_failure_gracefully_falls_back_to_local_dictionary() -> None:
    with patch.object(tr, "_machine_translate_pl_sk", return_value=None):
        out = tr.translate_pl_to_sk("Auris II Przycisk Kontroli Trakcji ESP Off", use_mt=True)
        assert out == "Auris II tlačidlo kontroly trakcie ESP Off"
        assert tr.find_untranslated_polish(out) == []


def test_real_polish_titles_live_mt_zero_polish_leaks() -> None:
    samples = [
        "Auris II Przycisk Kontroli Trakcji ESP Off",
        "Corolla E21 osłona wypełnienie wygłuszenie listwa błotnika prawa 53827-02250",
        "Corolla E21 Ramię Wycieraczki Szyby Czołowej Wycieraczka Prawe Prawa",
        "Corolla E21 Podszybie Przednie Szyby Czołowej Plastikowe (55783-02290)",
        "RAV4 V Plug-in Hybrid Stelaż Siedziska Kanapy Tylnej Przetwornic Inwerterów",
        "RAV4 V Plug-in Hybrid Gniazdo Ładowania Baterii Gniazdko Wtyczka Kabel",
        "Yaris III Lusterko Wsteczne Wewnętrzne Fotochromatyczne 87810-0D100",
        "Zbiornik Płynu Fap Dpf C4 II 1606340280 Citroen Peugeot",
        "Opornica Wentylatora Opel Corsa C 90535076 102596 40",
        "Wtryski Paliwa 1.6 e - hdi 0445110340",
        "Korek Wlewu Płynu Chłodzenia Opel Corsa",
    ]
    for title in samples:
        translated = tr.translate_pl_to_sk(title)
        assert "ZQX" not in translated, f"Placeholder leak in: {title} -> {translated}"
        assert tr.find_untranslated_polish(translated) == [], f"Polish leak in: {title} -> {translated}"


def test_preserves_oem_codes_and_acronyms() -> None:
    out = tr.translate_pl_to_sk("Riadiaca jednotka Sensor Airbag Seat Skoda Vw 5WK43340 1T0 909 606", use_mt=False)
    assert "5WK43340" in out
    assert "1T0" in out
    assert "VW" in out

    out2 = tr.translate_pl_to_sk("Vzduchový filter Purflux A1159 | 1444TF | 1444VQ", use_mt=False)
    assert "1444TF" in out2
    assert "1444VQ" in out2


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


def test_carfrance24_five_screenshot_titles() -> None:
    cases = [
        ("Sada Do Holowania Ucho Hak 8200376001", "8200376001", "ťahanie"),
        ("Wałek rozvodov Citroen Peugeot Ford 980442428", "980442428", "vačkový hriadeľ"),
        ("Poduszka spolujazdca Airbag Touran 1t088020", "1t088020", "airbag spolujazdca"),
        ("Wysprzęglik Laguna 3 Trafic 3 Movano", "Laguna", "vypínacie ložisko"),
        ("Spinka Drut Rury 144602862R", "144602862R", "poistný drôt"),
    ]
    for raw, must_keep, must_contain in cases:
        out = tr.translate_pl_to_sk(raw)
        assert "ZQX" not in out, f"Placeholder leak: {out}"
        assert tr.find_untranslated_polish(out) == [], f"Polish leak: {raw} -> {out}"
        assert must_keep.lower() in out.lower(), f"Missing {must_keep} in {out}"
        assert must_contain.lower() in out.lower(), f"Missing {must_contain} in {out}"
        # Bez duplicitného airbagu
        assert "airbag airbag" not in out.lower()
