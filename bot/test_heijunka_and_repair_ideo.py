import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import heijunka_vehicle_parts as hvp
import repair_ideo_products as rip


class HeijunkaPermanentSkipTest(unittest.TestCase):
    def test_tesla_model3_is_permanent_skip(self):
        self.assertTrue(hvp._is_permanent_skip("tesla|model 3|electric||filtre"))
        self.assertTrue(hvp._is_permanent_skip("tesla|model 3|electric||kotúčová"))
        self.assertFalse(hvp._is_permanent_skip("skoda|octavia|2.0 TDI||filtre"))

    def test_permanent_finder_errors(self):
        self.assertTrue(
            hvp._is_permanent_finder_error(
                "finder failed: Nenašiel som match pre 'model 3' extra=''"
            )
        )
        self.assertTrue(
            hvp._is_permanent_finder_error(
                "finder failed: Nenašiel som (ani nested) match pre 'filtre'"
            )
        )
        self.assertTrue(
            hvp._is_permanent_finder_error("finder failed: Žiadny motor pre '2.0 TDI' kw=''")
        )
        self.assertTrue(hvp._is_permanent_finder_error("no engine found"))

    def test_transient_errors_are_not_permanent(self):
        self.assertFalse(hvp._is_permanent_finder_error("finder failed: LKQ login zlyhal"))
        self.assertFalse(
            hvp._is_permanent_finder_error("Catalogs/123 empty (check Referer/session)")
        )
        self.assertFalse(hvp._is_permanent_finder_error("import_pipeline rc=1"))
        self.assertFalse(hvp._is_permanent_finder_error(""))


class RepairIdeoBatchStateTest(unittest.TestCase):
    def test_state_roundtrip_and_cycle_rollover(self):
        with tempfile.TemporaryDirectory() as td:
            sp = Path(td) / "repair_ideo_state.json"
            state = rip.load_state(sp)
            self.assertEqual(state["processed"], [])

            all_skus = ["IDEO-1", "IDEO-2", "IDEO-3"]
            pending, processed, new_cycle = rip.select_pending_skus(all_skus, state)
            self.assertEqual(pending, all_skus)
            self.assertFalse(new_cycle)

            processed.add("IDEO-1")
            state["processed"] = sorted(processed)
            rip.save_state(sp, state)

            loaded = rip.load_state(sp)
            pending2, processed2, new_cycle2 = rip.select_pending_skus(all_skus, loaded)
            self.assertEqual(pending2, ["IDEO-2", "IDEO-3"])
            self.assertEqual(processed2, {"IDEO-1"})
            self.assertFalse(new_cycle2)

            # Finish all SKUs -> next call starts a fresh cycle
            loaded["processed"] = list(all_skus)
            rip.save_state(sp, loaded)
            loaded2 = rip.load_state(sp)
            pending3, processed3, new_cycle3 = rip.select_pending_skus(all_skus, loaded2)
            self.assertEqual(pending3, all_skus)
            self.assertEqual(processed3, set())
            self.assertTrue(new_cycle3)
            self.assertEqual(loaded2["completed_cycles"], 1)

    def test_budget_exceeded(self):
        self.assertFalse(rip._budget_exceeded(100.0, 0))
        with mock.patch("repair_ideo_products.time.monotonic", return_value=100.0 + 65 * 60):
            self.assertTrue(rip._budget_exceeded(100.0, 65.0))
        with mock.patch("repair_ideo_products.time.monotonic", return_value=100.0 + 64 * 60):
            self.assertFalse(rip._budget_exceeded(100.0, 65.0))

    def test_batch_resume_and_clean_exit(self):
        """End-to-end mocked run: batch_size=2 processes 2 SKUs, saves state, exits 0;
        second run resumes with the remaining SKU and skips PUT when unchanged."""
        with tempfile.TemporaryDirectory() as td:
            sp = Path(td) / "state.json"

            class FakeVariant:
                def __init__(self, sku):
                    self.sku = sku
                    self.name = f"Clean {sku}"
                    self.supplier_url = f"https://ideo.example/p#{sku}"
                    self.raw_extra = {"sg_category_path": ["Autodoplnky"]}

            class FakeSup:
                def ensure_login(self):
                    return True
                def parse_variants(self, base):
                    return [FakeVariant("IDEO-1"), FakeVariant("IDEO-2"), FakeVariant("IDEO-3")]

            class FakeWC:
                def __init__(self, _cfg):
                    pass
                def ensure_category_path(self, _path):
                    return 42

            class FakeResp:
                def __init__(self, payload, ok=True, status_code=200):
                    self._payload = payload
                    self.ok = ok
                    self.status_code = status_code
                def json(self):
                    return self._payload

            put_calls = []

            def fake_get(url, auth=None, timeout=None, params=None, **kwargs):
                if params and "search" in params:
                    return FakeResp([])
                sku = params["sku"]
                if sku == "IDEO-3":
                    # Already up-to-date -> should skip PUT
                    return FakeResp([{
                        "id": 3,
                        "name": "Clean IDEO-3",
                        "status": "draft",
                        "categories": [{"id": 42}],
                        "meta_data": [{"key": "supplier_url", "value": "https://ideo.example/p#IDEO-3"}],
                    }])
                return FakeResp([{
                    "id": int(sku.split("-")[1]),
                    "name": f"Old {sku}",
                    "status": "draft",
                    "categories": [{"id": 99}],
                    "meta_data": [{"key": "supplier_url", "value": "https://ideo.example/p"}],
                }])

            def fake_put(url, auth=None, json=None, timeout=None):
                put_calls.append((url, json))
                return FakeResp({}, ok=True)

            env = {
                "WC_URL": "https://shop.example",
                "WC_CONSUMER_KEY": "ck",
                "WC_CONSUMER_SECRET": "cs",
                "HQ_SYNC_TOKEN": "tok",
            }
            with (
                mock.patch.dict("os.environ", env, clear=False),
                mock.patch("repair_ideo_products.ideo_skus", return_value=["IDEO-1", "IDEO-2", "IDEO-3"]),
                mock.patch("suppliers.get_supplier", return_value=FakeSup()),
                mock.patch("ai_engine.WooCommerceClient", FakeWC),
                mock.patch("ai_engine.Config", lambda: object()),
                mock.patch("taxonomy.sanitize_category_path", lambda p: p),
                mock.patch("shop_guard.wait_if_slow", lambda: None),
                mock.patch("requests.get", side_effect=fake_get),
                mock.patch("requests.put", side_effect=fake_put),
                mock.patch("repair_ideo_products.time.sleep", lambda _s: None),
            ):
                rc1 = rip.main(["--batch-size", "2", "--state-file", str(sp), "--max-minutes", "65"])
                self.assertEqual(rc1, 0)
                saved1 = json.loads(sp.read_text(encoding="utf-8"))
                self.assertEqual(saved1["processed"], ["IDEO-1", "IDEO-2"])
                self.assertEqual(len(put_calls), 2)

                rc2 = rip.main(["--batch-size", "2", "--state-file", str(sp), "--max-minutes", "65"])
                self.assertEqual(rc2, 0)
                saved2 = json.loads(sp.read_text(encoding="utf-8"))
                self.assertEqual(saved2["processed"], ["IDEO-1", "IDEO-2", "IDEO-3"])
                # IDEO-3 was already unchanged -> no extra PUT
                self.assertEqual(len(put_calls), 2)


if __name__ == "__main__":
    unittest.main()
