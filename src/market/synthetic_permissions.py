# -*- coding: utf-8 -*-
"""テスト用の合成データのための許可設定（本番の入口からは使えない）。

pytest の外（本番の入口）で `synthetic()` を呼ぶと例外になる。本番のスクリプト（scripts/*.py）はこのモジュールを import しない
（tests/test_production_entry_guard.py が静的に確認する）。合成データの商品は本番の商品数に加えない。
"""
from __future__ import annotations

import sys

from src.market import permissions as perm


def synthetic(*, allowed=lambda s: True, storable=lambda s: True, resale_ok_domains=(), registry: dict | None = None) -> perm.Permissions:
    if "pytest" not in sys.modules:
        raise RuntimeError("合成データ用の許可設定は、テストの中でしか作れません（本番の入口では使えません）")
    reg = dict(perm.BUILTIN_RESALE)
    for d in resale_ok_domains:
        reg[d] = {"status": perm.OK, "evidence_url": "https://synthetic.example/terms", "checked_on": "2026-01-01"}
    reg.update(registry or {})
    reg = {d: (e if isinstance(e, dict) else {"status": e, "evidence_url": "", "checked_on": ""}) for d, e in reg.items()}
    return perm.Permissions(allowed=allowed, storable=storable, registry=reg, synthetic=True, label="synthetic")
