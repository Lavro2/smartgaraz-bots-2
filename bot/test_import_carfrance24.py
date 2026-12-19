#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit testy pre bot/import_carfrance24.py a Carfrance24 cenotvorbu v bot/pricing.py."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

BOT_DIR = Path(__file__).resolve().parent
if str(BOT_DIR) not in sys.path:
    sys.path.insert(0, str(BOT_DIR))

import import_carfrance24 as cf  # noqa: E402
from pricing import calculate_retail, calculate_retail_carfrance24  # noqa: E402


SAMPLE_ECB_XML = """<?xml version="1.0" encoding="UTF-8"?>
<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01" xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">
  <Cube>
    <Cube time="2026-12-18">
      <Cube currency="USD" rate="1.0521"/>
      <Cube currency="PLN" rate="4.4383"/>
    </Cube>
  </Cube>
</gesmes:Envelope>
"""


def _make_item(
    *,
    pid: int = 42,
    name: str = "Przełącznik Manetka Kierunkowskazu Opel 18541312268700",
    can_buy: bool = True,
    avail: str = "Ostatni w magazynie",
    pln: float = 40.0,
    cat: str = "Filtry cząstek stałych FAP czujniki",
    producer: str = "GM",
    short_desc: str = "",
) -> dict:
    return {
        "id": pid,
        "name": name,
        "can_buy": can_buy,
        "ean": "",
        "code": f"CF-{pid}",
        "url": f"https://www.carfrance24.pl/item-{pid}",
        "category": {"name": cat, "id": 156},
        "availability": {"name": avail},
        "price": {
            "gross": {"base_float": pln, "final_float": pln},
            "net": {"base_float": round(pln / 1.23, 2), "final_float": round(pln / 1.23, 2)},
        },
        "producer": {"name": producer, "id": 1},
        "shortDescription": short_desc,
        "main_image": "926",
        "main_image_filename": "926.jpg",
    }


class TestCarfrance24Pricing(unittest.TestCase):
    def test_margin_100_percent_and_90_rounding(self) -> None:
        # 49 PLN / 4.4383 = 11.04 EUR; (11.04 + 0.60) * 2.00 = 23.28 → 23.90
        eur_nc = round(49.0 / 4.4383, 2)
        res = calculate_retail(eur_nc, supplier="carfrance24")
        self.assertEqual(res.cost_price, 11.04)
        self.assertEqual(res.shipping, 0.60)
        self.assertEqual(res.margin_percent, 100.0)
        self.assertEqual(res.retail_price, 23.90)

    def test_direct_carfrance24_formula_no_double_vat(self) -> None:
        # 10.00 EUR NC → (10.00 + 0.60) * 2 = 21.20 → 21.90
        res = calculate_retail_carfrance24(10.00)
        self.assertEqual(res.retail_price, 21.90)
        # Presne .90 ostáva .90: (10.35 + 0.60) * 2 = 21.90 → 21.90
        res2 = calculate_retail_carfrance24(10.35)
        self.assertEqual(res2.retail_price, 21.90)

    def test_new_part_50_percent_margin_50057881_and_cf24_32326(self) -> None:
        # Diel 50057881: 5071.03 PLN / 4.4383 = 1142.56 EUR → (1142.56 + 0.60) * 1.50 = 1714.74 → 1714.90 EUR
        eur_50057881 = round(5071.03 / 4.4383, 2)
        self.assertEqual(eur_50057881, 1142.56)
        res = calculate_retail(eur_50057881, supplier="carfrance24", condition="new")
        self.assertEqual(res.margin_percent, 50.0)
        self.assertEqual(res.retail_price, 1714.90)

        # CF24-32326 (nový diel): 203.55 PLN / 4.4383 = 45.86 EUR → (45.86 + 0.60) * 1.50 = 69.69 → 69.90 EUR
        item_new = _make_item(
            pid=32326,
            name="Łańcuch Rozrządu 46347759 Fiat 500X 1.5 T4 Oryginał Nowy",
            cat="Mechanizmy rozrządu",
            producer="Fiat",
            pln=203.55,
        )
        rec_new = cf.build_product_record(item_new, pln_eur_rate=4.4383)
        self.assertEqual(rec_new["condition"], "new")
        self.assertEqual(rec_new["margin_percent"], 50.0)
        self.assertEqual(rec_new["eur_cost"], 45.86)
        self.assertEqual(rec_new["eur_retail"], 69.90)


class TestCarfrance24EcbAndStock(unittest.TestCase):
    def test_parse_ecb_xml(self) -> None:
        rate, dt = cf.parse_ecb_pln_rate(SAMPLE_ECB_XML)
        self.assertAlmostEqual(rate, 4.4383, places=4)
        self.assertEqual(dt, "2026-12-18")

    def test_is_in_stock_filters_brak_towaru(self) -> None:
        self.assertTrue(cf.is_in_stock(_make_item(can_buy=True, avail="Ostatni w magazynie", pln=40.0)))
        self.assertFalse(cf.is_in_stock(_make_item(can_buy=False, avail="Brak towaru", pln=40.0)))
        self.assertFalse(cf.is_in_stock(_make_item(can_buy=True, avail="Brak towaru", pln=40.0)))
        self.assertFalse(cf.is_in_stock(_make_item(can_buy=True, avail="Duża ilość", pln=0.0)))


class TestConditionAndLegalDisclaimer(unittest.TestCase):
    def test_new_part_detected_and_has_no_used_disclaimer(self) -> None:
        item = _make_item(
            pid=32326,
            name="Łańcuch Rozrządu 50057881 Fiat 500X 1.5 T4 Oryginał Nowy",
            cat="Mechanizmy rozrządu",
            producer="Fiat",
            pln=203.55,
        )
        rec = cf.build_product_record(item, pln_eur_rate=4.4383)
        self.assertEqual(rec["condition"], "new")
        self.assertFalse(rec["has_used_legal_disclaimer"])
        self.assertNotIn(cf.USED_LEGAL_DISCLAIMER, rec["wc_payload"]["description"])
        self.assertIn("Nový originálny diel", rec["sk_name"])
        meta = {m["key"]: m["value"] for m in rec["wc_payload"]["meta_data"]}
        self.assertEqual(meta["_sg_condition"], "new")

    def test_used_part_explicit_and_default_have_exact_legal_disclaimer(self) -> None:
        used_explicit = _make_item(
            pid=26294,
            name="Klamka Wewnętrzna Drzwi Prawych 96802455VV Używany Oryginał Peugeot Partner II",
            cat="Zamek drzwi",
            producer="PSA",
            pln=49.0,
        )
        rec1 = cf.build_product_record(used_explicit, pln_eur_rate=4.4383)
        self.assertEqual(rec1["condition"], "used")
        self.assertTrue(rec1["has_used_legal_disclaimer"])
        self.assertIn(cf.USED_LEGAL_DISCLAIMER, rec1["wc_payload"]["description"])

        used_default = _make_item(
            pid=42,
            name="Przełącznik Manetka Kierunkowskazu Opel 18541312268700",
            cat="Filtry cząstek stałych FAP czujniki",
            producer="GM",
            pln=40.0,
        )
        rec2 = cf.build_product_record(used_default, pln_eur_rate=4.4383)
        self.assertEqual(rec2["condition"], "used")
        self.assertTrue(rec2["has_used_legal_disclaimer"])
        self.assertIn(cf.USED_LEGAL_DISCLAIMER, rec2["wc_payload"]["description"])
        meta = {m["key"]: m["value"] for m in rec2["wc_payload"]["meta_data"]}
        self.assertEqual(meta["_sg_condition"], "used")
        self.assertEqual(meta["_delivery_text"], "7–14 dní")
        self.assertEqual(meta["_sg_supplier"], "carfrance24")

    def test_mixed_used_like_new_stays_used(self) -> None:
        self.assertEqual(cf.detect_condition("Alternator używany jak nowy 8200495308"), "used")


class TestOemTranslationAndCategories(unittest.TestCase):
    def test_extract_oem_numbers(self) -> None:
        self.assertEqual(
            cf.extract_oem_numbers("Przepustnica Powietrza 1,2 16 V Bosch 0280750044"),
            ["0280750044"],
        )
        oems = cf.extract_oem_numbers("Ramka Ozdoba Nawiewu 824464 8244.64 Środkowa Peugeot 207 Oryginał Nowy")
        self.assertIn("8244.64", oems)
        self.assertIn("824464", oems)
        self.assertNotIn("207", oems)

        oems2 = cf.extract_oem_numbers("Nadkole Prawy Tył 767480689R Dacia Duster II Oryginał Nowy")
        self.assertEqual(oems2, ["767480689R"])

    def test_mixed_categories_are_normalized_by_part_name(self) -> None:
        # Páčka smeroviek chybne v DPF/FAP kategórii → Elektro & senzory
        c1 = cf.classify_category_path(
            "Przełącznik Manetka Kierunkowskazu Opel 18541312268700",
            "Prepínač / páčka smeroviek Opel 18541312268700",
            pl_category="Filtry cząstek stałych FAP czujniki",
        )
        self.assertEqual(c1, ["Náhradné diely", "Elektro & senzory", "Relé & poistky"])

        # Brzdové doštičky chybne v „Przód“ → Brzdy > Brzdové doštičky
        c2 = cf.classify_category_path(
            "Klocki Hamulcowe 77362229 Fiat Multipla Oryginał Nowy",
            "Brzdové doštičky 77362229 Fiat Multipla",
            pl_category="Przód",
        )
        self.assertEqual(c2, ["Náhradné diely", "Brzdy", "Brzdové doštičky"])

        # Škrtiaca klapka → Motor & sanie > EGR / škrtiaca klapka
        c3 = cf.classify_category_path(
            "Przepustnica Powietrza 1,2 16 V Bosch 0280750044",
            "Škrtiaca klapka vzduchu 1,2 16 V Bosch 0280750044",
            pl_category="Systemy Tworzenia mieszanki paliwa",
        )
        self.assertEqual(c3, ["Náhradné diely", "Motor & sanie", "EGR / škrtiaca klapka"])

        # Motorček klapky klimatizácie → Chladenie & kúrenie > Diely klimatizácie
        c4 = cf.classify_category_path(
            "Silnik Klapki Klimatyzacji 77367144 Fiat Bravo Oryginał Nowy",
            "Motorček klapky klimatizácie 77367144 Fiat Bravo",
            pl_category="Ogrzewanie wentylacja klimatyzacja",
        )
        self.assertEqual(c4, ["Náhradné diely", "Chladenie & kúrenie", "Diely klimatizácie"])


class TestStateAndRunners(unittest.TestCase):
    def test_atomic_state_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            p = Path(tmpdir) / "state.json"
            st = cf.default_state()
            st["next_page"] = 17
            st["sku_to_wc_id"]["CF24-42"] = 999
            cf.save_state_atomic(st, p)
            loaded = cf.load_state(p)
            self.assertEqual(loaded["next_page"], 17)
            self.assertEqual(loaded["sku_to_wc_id"]["CF24-42"], 999)

    def test_run_import_and_sync_stock_dry_run(self) -> None:
        fake_client = MagicMock()
        fake_client.fetch_page.return_value = {
            "count": 3,
            "pages": 1,
            "page": 1,
            "list": [
                _make_item(pid=35, can_buy=False, avail="Brak towaru", pln=40.0),
                _make_item(pid=42, can_buy=True, avail="Ostatni w magazynie", pln=40.0),
                _make_item(
                    pid=32326,
                    name="Łańcuch Rozrządu 46347759 Fiat 500X 1.5 T4 Oryginał Nowy",
                    can_buy=True,
                    avail="Ostatni w magazynie",
                    pln=203.55,
                    cat="Mechanizmy rozrządu",
                ),
            ],
        }
        st = cf.default_state()
        imp = cf.run_import(fake_client, None, st, pln_eur_rate=4.4383, dry_run=True, limit=5)
        self.assertEqual(imp["processed_in_stock"], 2)
        self.assertEqual(imp["skipped_oos"], 1)
        self.assertEqual(imp["records"][0]["condition"], "used")
        self.assertEqual(imp["records"][1]["condition"], "new")

        self.assertEqual(imp["records"][0]["margin_percent"], 100.0)
        self.assertEqual(imp["records"][1]["margin_percent"], 50.0)
        self.assertEqual(imp["records"][1]["eur_retail"], 69.90)

        sync = cf.run_sync_stock(fake_client, None, cf.default_state(), pln_eur_rate=4.4383, dry_run=True, limit=5)
        self.assertEqual(sync["set_oos"], 1)
        self.assertEqual(sync["set_instock"], 2)
        instock_by_sku = {c["sku"]: c["eur_retail"] for c in sync["sample_changes"] if c["stock_status"] == "instock"}
        self.assertEqual(instock_by_sku["CF24-42"], 19.90)      # použitý: +100 %
        self.assertEqual(instock_by_sku["CF24-32326"], 69.90)   # nový: +50 %


    def test_shoper_client_403_falls_back_to_primp(self) -> None:
        client = cf.ShoperClient(delay_s=0.0, max_retries=2)
        resp_403 = MagicMock()
        resp_403.status_code = 403
        resp_403.headers = {"server": "cloudflare", "cf-mitigated": "challenge", "cf-ray": "test"}
        resp_403.text = "Just a moment..."
        client.session.get = MagicMock(return_value=resp_403)
        client._fetch_via_primp = MagicMock(return_value=(200, {"count": 1, "pages": 1, "list": []}, {"server": "cloudflare"}, ""))
        data = client.fetch_page(1, limit=5)
        self.assertEqual(data["count"], 1)
        self.assertTrue(client._use_primp)


if __name__ == "__main__":
    unittest.main()
