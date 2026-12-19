#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit testy pre bot/import_toyo_parts.py a cenotvorbu toyo-parts v bot/pricing.py."""

from __future__ import annotations

import json
import os
import sys
from unittest.mock import MagicMock, patch

import pytest

_BOT_DIR = os.path.dirname(os.path.abspath(__file__))
if _BOT_DIR not in sys.path:
    sys.path.insert(0, _BOT_DIR)

import import_toyo_parts as itp  # noqa: E402
import pricing  # noqa: E402
import taxonomy  # noqa: E402


def _sample_used_product() -> dict:
    return {
        "id": 578894201,
        "name": "RAV4 V PLUG-IN NAGRZEWNICA POWIETRZA CLIMATRONIC WENTYLATOR KOMPLETNA",
        "sku": "OYT34312",
        "permalink": "https://toyo-parts.pl/produkt/rav4-v-nagrzewnica/",
        "is_in_stock": True,
        "is_purchasable": True,
        "add_to_cart": {"maximum": 1},
        "prices": {"price": "45800", "regular_price": "45800", "currency_code": "PLN", "currency_minor_unit": 2},
        "categories": [{"id": 5999, "name": "Nagrzewnice"}],
        "images": [{"src": "https://toyo-parts.pl/img/1.jpg"}],
        "description": (
            "<h2>WITAM!!!</h2><h1>DZIŚ W NASZEJ OFERCIE</h1><h1>DO SPRZEDANIA:</h1>"
            "<p>NAGRZEWNICA</p><p>DO</p><ul><li><p><b>Toyota RAV 4 (XA50) RAV 4</b></p></li></ul>"
            "<p>ROK PRODUKCJI 2024</p><p>ELEMENT W STANIE <b>JAK NA ZDJĘCIACH !!!</b></p>"
            "<p>NUMER CZĘŚCI:</p><p><b>8713042491</b></p>"
        ),
        "attributes": [
            {"name": "Stan", "terms": [{"name": "Używany"}]},
            {"name": "Producent części", "terms": [{"name": "Toyota OE"}]},
            {"name": "Numer katalogowy części", "terms": [{"name": "OYT34312"}]},
            {"name": "Numer katalogowy oryginału", "terms": [{"name": "8713042491"}]},
        ],
    }


def _sample_new_product() -> dict:
    return {
        "id": 578999999,
        "name": "TOYOTA COROLLA E21 FILTR POWIETRZA NOWY ORYGINAŁ 17801-21060",
        "sku": "OYT99901",
        "permalink": "https://toyo-parts.pl/produkt/corolla-filtr-nowy/",
        "is_in_stock": True,
        "is_purchasable": True,
        "add_to_cart": {"maximum": 5},
        "prices": {"price": "10000", "regular_price": "10000", "currency_code": "PLN", "currency_minor_unit": 2},
        "categories": [{"id": 6001, "name": "Filtry powietrza"}],
        "images": [{"src": "https://toyo-parts.pl/img/new.jpg"}],
        "description": "<p>FABRYCZNIE NOWY FILTR POWIETRZA TOYOTA OE.</p><p>NUMER OE: 17801-21060</p>",
        "attributes": [
            {"name": "Stan", "terms": [{"name": "Nowy"}]},
            {"name": "Producent części", "terms": [{"name": "Toyota OE"}]},
            {"name": "Numer katalogowy oryginału", "terms": [{"name": "17801-21060"}]},
        ],
    }


def test_pricing_toyo_100_percent_margin() -> None:
    # 68 PLN / 4.25 = 16.00 EUR; (16.00 + 0.60) * 2.00 = 33.20 → 33.90 EUR
    cost_eur, res = itp.compute_toyo_pricing(68.00, 4.25)
    assert cost_eur == 16.00
    assert res.retail_price == 33.90
    assert res.margin_percent == 100.0
    assert res.shipping == 0.60

    # 458 PLN / 4.4383 = 103.19 EUR; (103.19266 + 0.60) * 2.00 = 207.585 → 207.90 EUR
    cost_eur2, res2 = itp.compute_toyo_pricing(458.00, 4.4383)
    assert cost_eur2 == 103.19
    assert res2.retail_price == 207.90

    # Overenie priamo cez pricing.calculate_retail (použitý = +100 %, nový = +50 %)
    direct = pricing.calculate_retail(50.0, supplier="toyo-parts")
    assert direct.retail_price == 101.90  # (50 + 0.60) * 2 = 101.20 → 101.90
    direct_new = pricing.calculate_retail(50.0, supplier="toyo-parts", condition="new")
    assert direct_new.margin_percent == 50.0
    assert direct_new.retail_price == 75.90  # (50 + 0.60) * 1.50 = 75.90 → 75.90


def test_pricing_toyo_new_50_percent_vs_used_and_refurbished_100_percent() -> None:
    # Nový diel 50057881 (5071.03 PLN / 4.4383 = 1142.56 EUR): (1142.56 + 0.60) * 1.50 = 1714.74 → 1714.90 EUR
    cost_new, res_new = itp.compute_toyo_pricing(5071.03, 4.4383, condition="new")
    assert cost_new == 1142.56
    assert res_new.margin_percent == 50.0
    assert res_new.retail_price == 1714.90

    # Repasovaný diel ostáva na +100 %
    _, res_refurb = itp.compute_toyo_pricing(100.00, 4.4383, condition="refurbished")
    assert res_refurb.margin_percent == 100.0
    assert res_refurb.retail_price == 46.90  # (22.5311 + 0.60) * 2.00 = 46.26 → 46.90

    # transform_product automaticky použije +50 % na nový diel a +100 % na použitý diel
    new_item = itp.transform_product(_sample_new_product(), 4.4383)
    used_item = itp.transform_product(_sample_used_product(), 4.4383)
    assert new_item is not None and used_item is not None
    assert new_item["margin_percent"] == 50.0
    assert new_item["retail_eur"] == 34.90  # (22.5311 + 0.60) * 1.50 = 34.6967 → 34.90
    assert used_item["margin_percent"] == 100.0
    assert used_item["retail_eur"] == 207.90


def test_fetch_ecb_rate_xml_parsing() -> None:
    xml_bytes = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01" '
        b'xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">'
        b'<Cube><Cube time="2026-12-18"><Cube currency="USD" rate="1.05"/><Cube currency="PLN" rate="4.4383"/></Cube></Cube>'
        b'</gesmes:Envelope>'
    )
    mock_resp = MagicMock()
    mock_resp.content = xml_bytes
    mock_resp.raise_for_status = MagicMock()
    mock_sess = MagicMock()
    mock_sess.get.return_value = mock_resp

    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("TOYO_PLN_EUR_RATE", None)
        rate, src = itp.fetch_ecb_pln_eur_rate(session=mock_sess)
    assert rate == pytest.approx(4.4383)
    assert src == "ecb:2026-12-18"


def test_fetch_ecb_rate_fallback_on_error() -> None:
    mock_sess = MagicMock()
    mock_sess.get.side_effect = RuntimeError("network down")
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("TOYO_PLN_EUR_RATE", None)
        rate, src = itp.fetch_ecb_pln_eur_rate(session=mock_sess, fallback=4.25)
    assert rate == 4.25
    assert src == "fallback"


def test_condition_detection_used_vs_new_vs_refurbished() -> None:
    assert itp.detect_condition(_sample_used_product())[:2] == ("used", "Použitý diel")
    assert itp.detect_condition(_sample_new_product())[:2] == ("new", "Nový diel")

    # Bez atribútu Stan, ale „NOWY“ v názve
    p_title_new = {"name": "TOYOTA YARIS FILTR OLEJU NOWY", "description": "", "attributes": []}
    assert itp.detect_condition(p_title_new)[:2] == ("new", "Nový diel")

    # „nowy model“ nesmie byť falošne vyhodnotené ako nový diel
    p_false_new = {"name": "RAV4 NOWY MODEL ZDERZAK", "description": "UŻYWANY Z DEMONTAŻU", "attributes": []}
    assert itp.detect_condition(p_false_new)[:2] == ("used", "Použitý diel")

    # Regenerovaný
    p_refurb = {"name": "ALTERNATOR TOYOTA", "attributes": [{"name": "Stan", "terms": [{"name": "Regenerowany"}]}]}
    assert itp.detect_condition(p_refurb)[:2] == ("refurbished", "Repasovaný diel")


def test_used_legal_notice_only_on_used_parts() -> None:
    used_item = itp.transform_product(_sample_used_product(), 4.4383)
    new_item = itp.transform_product(_sample_new_product(), 4.4383)
    assert used_item is not None and new_item is not None

    # Použitý diel MUSÍ obsahovať presnú právnu formulku
    assert used_item["condition"] == "used"
    assert used_item["has_used_legal_notice"] is True
    assert itp.USED_PART_LEGAL_NOTICE in used_item["wc_payload"]["description"]
    assert "WITAM" not in used_item["wc_payload"]["description"]

    # Nový diel NESMIE obsahovať právnu formulku pre použité diely!
    assert new_item["condition"] == "new"
    assert new_item["has_used_legal_notice"] is False
    assert itp.USED_PART_LEGAL_NOTICE not in new_item["wc_payload"]["description"]
    assert "§ 619" not in new_item["wc_payload"]["description"]


def test_oem_extraction_and_meta_fields() -> None:
    item = itp.transform_product(_sample_used_product(), 4.4383)
    assert item is not None
    assert item["oem"] == "8713042491"
    assert item["sku"] == "TOYO-OYT34312"
    assert item["delivery_text"] == "7–14 dní"

    meta = {m["key"]: m["value"] for m in item["wc_payload"]["meta_data"]}
    assert meta["_sg_supplier"] == "toyo-parts"
    assert meta["_sg_oem"] == "8713042491"
    assert meta["_delivery_text"] == "7–14 dní"
    assert meta["_sg_avail"] == "eu"
    assert meta["_sg_condition"] == "used"
    assert meta["_cost_price"] == "103.19"


def test_slovak_translation_and_taxonomy_categorization() -> None:
    allowed = taxonomy.all_allowed_names()

    used_item = itp.transform_product(_sample_used_product(), 4.4383)
    assert used_item is not None
    assert "kúrenie" in used_item["name_sk"].lower()
    assert used_item["category_sk_path"] == ["Náhradné diely", "Chladenie & kúrenie", "Kúrenie & výparníky"]
    assert all(seg in allowed for seg in used_item["category_sk_path"])

    new_item = itp.transform_product(_sample_new_product(), 4.4383)
    assert new_item is not None
    assert new_item["category_sk_path"] == ["Náhradné diely", "Filtre", "Vzduchové filtre"]
    assert all(seg in allowed for seg in new_item["category_sk_path"])

    # Przekładnia kierownicza → Hrebene riadenia
    rack = {
        "id": 123,
        "name": "RAV4 V 2.5 HYBRYDA PLUG-IN PRZEKŁADNIA KIEROWNICZA MAGLOWNICA",
        "sku": "OYT34314",
        "is_in_stock": True,
        "prices": {"price": "130800", "currency_minor_unit": 2},
        "categories": [{"name": "Przekładnie kierownicze"}],
        "attributes": [{"name": "Stan", "terms": [{"name": "Używany"}]}],
    }
    rack_item = itp.transform_product(rack, 4.4383)
    assert rack_item is not None
    assert rack_item["category_sk_path"] == ["Náhradné diely", "Riadenie", "Hrebene riadenia"]
    assert all(seg in allowed for seg in rack_item["category_sk_path"])


def test_atomic_state_and_sync_stock(tmp_path) -> None:
    state_file = tmp_path / "toyo_state.json"
    state = {
        "imported_ids": {
            "100": {"wc_id": 1001, "sku": "TOYO-A", "stock_status": "instock"},
            "200": {"wc_id": 1002, "sku": "TOYO-B", "stock_status": "instock"},
        },
        "last_page": 2,
    }
    itp.save_state_atomic(str(state_file), state)
    loaded = itp.load_state(str(state_file))
    assert loaded["imported_ids"]["100"]["wc_id"] == 1001

    # Simuluj sync-stock: ID 100 ostáva skladom, ID 200 sa predalo → outofstock
    mock_wc = MagicMock()
    args = itp.build_parser().parse_args(["--mode", "sync-stock", "--state-file", str(state_file)])
    with patch.object(itp, "fetch_toyo_page", return_value=([{"id": 100, "is_in_stock": True, "is_purchasable": True}], 1, 1)), \
         patch.object(itp, "_make_wc_client", return_value=mock_wc):
        res = itp.run_sync_stock(args)

    assert res["marked_oos"] == 1
    assert res["restored_instock"] == 0
    mock_wc.batch_update_products.assert_called_once()
    sent = mock_wc.batch_update_products.call_args[0][0]
    assert len(sent) == 1
    assert sent[0]["id"] == 1002
    assert sent[0]["stock_status"] == "outofstock"

    # Stav sa atomicky uložil
    updated_state = json.loads(state_file.read_text(encoding="utf-8"))
    assert updated_state["imported_ids"]["200"]["stock_status"] == "outofstock"
