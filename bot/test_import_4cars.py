#!/usr/bin/env python3
# -*- coding: utf-8 -*-
from datetime import date
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import import_4cars as m  # noqa: E402


def test_preorder_delivery_switch():
    is_pre, txt, days, notice = m.resolve_delivery_info("2027-01-12", today=date(2026, 12, 21))
    assert is_pre is True
    assert "12. 1. 2027" in txt
    assert days == "14-21"
    assert "12. 1. 2027" in notice

    is_pre2, txt2, days2, notice2 = m.resolve_delivery_info("2027-01-12", today=date(2027, 1, 12))
    assert is_pre2 is False
    assert txt2 == m.NORMAL_DELIVERY_TEXT
    assert days2 == m.NORMAL_DELIVERY_DAYS
    assert notice2 == ""

    is_pre3, txt3, _, notice3 = m.resolve_delivery_info("", today=date(2026, 12, 21))
    assert is_pre3 is False
    assert txt3 == m.NORMAL_DELIVERY_TEXT
    assert notice3 == ""


def test_transform_product_pricing_and_meta():
    sample = {
        "id": "9362",
        "name": "FRESSO Christmas Box Infinity Bliss",
        "sku": "FRE00166",
        "ean": "9900015800002",
        "price": 16.03,
        "price_tax_excl": 16.03,
        "price_tax_incl": 19.7169,
        "base_tax_incl": 22.66,
        "tax_rate": 0.23,
        "stock": 32,
        "description": "<p>Darčeková sada.</p>",
        "images": ["https://zhyrjqwfpforobdnnaih.supabase.co/functions/v1/b2b-api?action=image&pid=9362&iid=11872"],
    }
    rec = m.transform_product(
        sample,
        brand="FRESSO",
        cat_id=291,
        parent_cat_id=288,
        cat_name="Interiér",
        status="draft",
        preorder_until="2027-01-12",
        today=date(2026, 12, 21),
    )
    assert rec is not None
    assert rec["sku"] == "4CARS-FRE00166"
    assert rec["retail_eur"] == 27.90
    assert rec["in_stock"] is True
    assert rec["category_sk_path"] == ["Autokozmetika & Detail", "Interiér"]
    assert rec["wc_payload"]["images"][0]["src"].endswith("&ext=.jpg")
    assert "12. 1. 2027" in rec["wc_payload"]["description"]


def test_categorize_never_uncategorized():
    p1 = m.categorize_4cars_product("Stierač FLAT 550mm", cat_id=164)
    assert p1 == ["Náhradné diely", "Karoséria & svetlá"]
    p2 = m.categorize_4cars_product("Motorový olej 5W-30 5L", cat_id=180)
    assert p2 == ["Motorové oleje & Kvapaliny", "Motorové oleje"]
    p3 = m.categorize_4cars_product("Neznámy autodoplnok", cat_id=99999)
    assert p3 == ["Autoelektronika & príslušenstvo", "Komfort & doplnky"]
