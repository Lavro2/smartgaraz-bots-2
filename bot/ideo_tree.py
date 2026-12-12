#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Nočné zostavenie stromu ideo.sk (všetky listingy + stránkovanie) → bot/data/ideo_tree.json.
Resumable (stav v .sg_state/ideo_tree_state.json cez actions/cache). Shardy ho načítajú cez SG_IDEO_TREE."""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from suppliers.ideo import IdeoSupplier  # noqa: E402

STATE = Path(".sg_state/ideo_tree_state.json")
OUT = "bot/data/ideo_tree.json"


def main() -> int:
    s = IdeoSupplier(credentials={"user": os.environ.get("IDEO_USER", ""), "password": os.environ.get("IDEO_PASSWORD", "")})
    s.http.delay = max(s.http.delay, 0.8)
    if not s.ensure_login():
        print("::error::ideo login zlyhal – strom sa nezostavil (shardy použijú uložený seed)")
        return 1
    if STATE.exists():
        try:
            import json
            if not json.loads(STATE.read_text("utf-8")).get("todo"):
                STATE.unlink()  # hotový starý crawl → nový od nuly
        except Exception:
            STATE.unlink()
    done = s.build_tree(str(STATE), OUT, deadline_ts=time.time() + 100 * 60)
    return 0 if done else 2


if __name__ == "__main__":
    sys.exit(main())
