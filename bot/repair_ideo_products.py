#!/usr/bin/env python3
"""Oprava ideo konceptov: čistý názov, kategória z ideo mapy (bez „Auto chémia“),
supplier_url s #ART (variant). Len koncepty; publikované sa nemenia.

Podporuje časový rozpočet (--max-minutes), limit dávky (--batch-size) a ukladanie
pozície (--state-file), aby beh v GitHub Actions nikdy neprekročil 90-minútový timeout
a nasledujúci beh plynule pokračoval tam, kde predchádzajúci skončil.

  python bot/repair_ideo_products.py [--dry-run] [--max-minutes 65] [--batch-size 0]
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Set

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
LOG = logging.getLogger("repair_ideo")
DEFAULT_STATE_PATH = ROOT / "data" / "repair_ideo_state.json"
DEFAULT_MAX_MINUTES = 65.0
STATE_SAVE_EVERY = 20


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_state(path: Path) -> Dict[str, Any]:
    empty: Dict[str, Any] = {
        "processed": [],
        "cycle_started_at": None,
        "updated_at": None,
        "completed_cycles": 0,
    }
    if not path.exists():
        return empty
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return empty
        processed = raw.get("processed")
        if not isinstance(processed, list):
            processed = []
        return {
            "processed": [str(x) for x in processed if x],
            "cycle_started_at": raw.get("cycle_started_at"),
            "updated_at": raw.get("updated_at"),
            "completed_cycles": int(raw.get("completed_cycles") or 0),
        }
    except Exception as exc:
        LOG.warning("Nepodarilo sa načítať stav %s (%s) — začínam odznova", path, exc)
        return empty


def save_state(path: Path, state: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "processed": sorted({str(x) for x in (state.get("processed") or []) if x}),
        "cycle_started_at": state.get("cycle_started_at") or _now_iso(),
        "updated_at": _now_iso(),
        "completed_cycles": int(state.get("completed_cycles") or 0),
    }
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def select_pending_skus(all_skus: List[str], state: Dict[str, Any]) -> tuple[List[str], Set[str], bool]:
    """Vráti (pending_skus, processed_set, started_new_cycle).
    Ak už boli všetky známe SKU spracované v aktuálnom cykle, spustí nový cyklus."""
    processed: Set[str] = {str(x) for x in (state.get("processed") or []) if x}
    pending = [s for s in all_skus if s not in processed]
    started_new_cycle = False
    if all_skus and not pending:
        processed = set()
        state["processed"] = []
        state["completed_cycles"] = int(state.get("completed_cycles") or 0) + 1
        state["cycle_started_at"] = _now_iso()
        pending = list(all_skus)
        started_new_cycle = True
    elif not state.get("cycle_started_at"):
        state["cycle_started_at"] = _now_iso()
    return pending, processed, started_new_cycle


def ideo_skus() -> list:
    import requests
    tok = os.environ["HQ_SYNC_TOKEN"]
    r = requests.get(
        "https://hq.smartgaraz.sk/api/sync/existing-skus",
        params={},
        timeout=60,
        headers={
            "Authorization": f"Bearer {tok}",
            "Accept-Encoding": "gzip",
            "User-Agent": "smartgaraz-bot",
        },
    )
    r.raise_for_status()
    return sorted(s for s in r.json().get("skus", []) if s.startswith("IDEO-"))


def _budget_exceeded(started_at: float, max_minutes: float) -> bool:
    if max_minutes <= 0:
        return False
    return (time.monotonic() - started_at) >= (max_minutes * 60.0)


def main(argv: List[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)-7s | %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument(
        "--max-minutes",
        type=float,
        default=DEFAULT_MAX_MINUTES,
        help="Časový rozpočet v minútach (0 = bez limitu; default 65 pre 90m GH timeout)",
    )
    ap.add_argument(
        "--batch-size",
        type=int,
        default=0,
        help="Max počet SKU v jednom behu (0 = len podľa --max-minutes)",
    )
    ap.add_argument(
        "--state-file",
        default=str(DEFAULT_STATE_PATH),
        help="Cesta k súboru so stavom spracovaných SKU",
    )
    ap.add_argument("--reset-state", action="store_true", help="Vynulovať uloženú pozíciu")
    a = ap.parse_args(argv)

    import requests
    from suppliers import get_supplier
    from ai_engine import Config, WooCommerceClient
    from taxonomy import sanitize_category_path
    from shop_guard import wait_if_slow

    started_at = time.monotonic()
    state_path = Path(a.state_file)
    state = (
        {"processed": [], "cycle_started_at": _now_iso(), "updated_at": None, "completed_cycles": 0}
        if a.reset_state
        else load_state(state_path)
    )

    wc_url = os.environ["WC_URL"].rstrip("/")
    auth = (os.environ["WC_CONSUMER_KEY"], os.environ["WC_CONSUMER_SECRET"])
    wc = WooCommerceClient(Config())
    sup = get_supplier("ideo")
    if not sup.ensure_login():
        print("SG_RESULT " + json.dumps({"ok": False, "msg": "ideo login zlyhal"}))
        return 1

    skus = set(ideo_skus())
    # HQ mirror môže zaostávať → doplň IDEO- SKU priamo z WC (search).
    for page in range(1, 20):
        if _budget_exceeded(started_at, a.max_minutes):
            LOG.info("Časový rozpočet %.1f min dosiahnutý počas načítania SKU", a.max_minutes)
            break
        wait_if_slow()
        r = requests.get(
            f"{wc_url}/wp-json/wc/v3/products",
            auth=auth,
            timeout=120,
            params={"search": "IDEO-", "status": "any", "per_page": 100, "page": page, "_fields": "sku"},
        )
        rows = r.json() if r.ok else []
        skus |= {str(x.get("sku") or "") for x in rows if str(x.get("sku") or "").startswith("IDEO-")}
        if len(rows) < 100:
            break
    all_skus = sorted(skus)
    pending, processed, new_cycle = select_pending_skus(all_skus, state)
    if new_cycle:
        LOG.info("Všetkých %d IDEO SKU bolo spracovaných — spúšťam nový cyklus #%d", len(all_skus), state["completed_cycles"])
    LOG.info(
        "ideo SKU spolu=%d, už spracované=%d, zostáva=%d (max_minutes=%.1f, batch_size=%d)",
        len(all_skus),
        len(processed),
        len(pending),
        a.max_minutes,
        a.batch_size,
    )

    stats: Dict[str, Any] = {
        "total": len(all_skus),
        "processed_this_run": 0,
        "already_done": len(processed),
        "remaining": len(pending),
        "renamed": 0,
        "recategorized": 0,
        "unchanged": 0,
        "no_category": 0,
        "skipped_published": 0,
        "not_found": 0,
        "failed": 0,
        "stopped_reason": "completed",
    }
    examples, no_cat = [], []
    variants_cache: dict = {}
    since_save = 0

    try:
        for sku in pending:
            if _budget_exceeded(started_at, a.max_minutes):
                stats["stopped_reason"] = "time_budget"
                LOG.info("Časový rozpočet %.1f min dosiahnutý — ukončujem čisto", a.max_minutes)
                break
            if a.batch_size > 0 and stats["processed_this_run"] >= a.batch_size:
                stats["stopped_reason"] = "batch_size"
                LOG.info("Dávka %d SKU hotová — ukončujem čisto", a.batch_size)
                break

            wait_if_slow()
            if _budget_exceeded(started_at, a.max_minutes):
                stats["stopped_reason"] = "time_budget"
                LOG.info("Časový rozpočet %.1f min dosiahnutý po shop_guard — ukončujem čisto", a.max_minutes)
                break

            sku_ok = False
            try:
                r = requests.get(
                    f"{wc_url}/wp-json/wc/v3/products",
                    auth=auth,
                    timeout=90,
                    params={"sku": sku, "status": "any", "_fields": "id,name,status,categories,meta_data"},
                )
                if not r.ok:
                    stats["failed"] += 1
                    LOG.warning("GET %s HTTP %s", sku, r.status_code)
                    continue
                rows = r.json()
                if not rows:
                    stats["not_found"] += 1
                    sku_ok = True
                    continue
                p = rows[0]
                if p.get("status") == "publish":
                    stats["skipped_published"] += 1
                    sku_ok = True
                    continue
                meta = {m["key"]: m["value"] for m in p.get("meta_data") or [] if isinstance(m, dict)}
                base = str(meta.get("supplier_url") or "").split("#")[0]
                if not base:
                    stats["not_found"] += 1
                    sku_ok = True
                    continue
                if base not in variants_cache:
                    variants_cache[base] = {v.sku: v for v in sup.parse_variants(base)}
                v = variants_cache[base].get(sku)
                if not v:
                    stats["not_found"] += 1
                    sku_ok = True
                    continue
                path = (v.raw_extra or {}).get("sg_category_path") or []
                upd: Dict[str, Any] = {
                    "name": v.name,
                    "meta_data": [{"key": "supplier_url", "value": v.supplier_url}],
                }
                cid = None
                cur_cat_ids = [c.get("id") for c in p.get("categories") or []]
                if path:
                    cid = wc.ensure_category_path(sanitize_category_path(path))
                    if cid:
                        upd["categories"] = [{"id": cid}]
                        if cur_cat_ids != [cid]:
                            stats["recategorized"] += 1
                else:
                    stats["no_category"] += 1
                    no_cat.append(f"{sku} {v.name[:60]}")
                same_name = v.name == p.get("name")
                if not same_name:
                    stats["renamed"] += 1
                same_url = str(meta.get("supplier_url") or "") == str(v.supplier_url or "")
                same_cat = (not path) or (cid is None) or (cur_cat_ids == [cid])
                if len(examples) < 8 and not (same_name and same_url and same_cat):
                    examples.append(
                        {
                            "sku": sku,
                            "old": p.get("name", "")[:70],
                            "new": v.name[:70],
                            "cat": " > ".join(path) or "—",
                        }
                    )
                if same_name and same_url and same_cat:
                    stats["unchanged"] += 1
                    sku_ok = True
                elif not a.dry_run:
                    u = requests.put(f"{wc_url}/wp-json/wc/v3/products/{p['id']}", auth=auth, json=upd, timeout=90)
                    if not u.ok:
                        stats["failed"] += 1
                        LOG.warning("PUT %s HTTP %s", p["id"], u.status_code)
                    else:
                        sku_ok = True
                else:
                    sku_ok = True
                time.sleep(0.3)
            except Exception as exc:
                stats["failed"] += 1
                LOG.warning("%s zlyhalo: %s", sku, exc)
            finally:
                if sku_ok:
                    processed.add(sku)
                    stats["processed_this_run"] += 1
                    since_save += 1
                    if not a.dry_run and since_save >= STATE_SAVE_EVERY:
                        state["processed"] = sorted(processed)
                        save_state(state_path, state)
                        since_save = 0
    finally:
        stats["remaining"] = sum(1 for s in all_skus if s not in processed)
        stats["elapsed_minutes"] = round((time.monotonic() - started_at) / 60.0, 2)
        if not a.dry_run:
            state["processed"] = sorted(processed)
            save_state(state_path, state)

    print(
        "SG_RESULT "
        + json.dumps(
            {
                "ok": True,
                **stats,
                "examples": examples,
                "no_category": no_cat[:30],
                "dry_run": a.dry_run,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
