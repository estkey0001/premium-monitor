# -*- coding: utf-8 -*-
"""取得の優先順位（逆引きの結果 × 購入側の状態）。監視対象全体を同じ頻度で取らない。

区分: 利益候補（見積利益が5,000円以上で、除外でない）／再販待ち（在庫なし・予約で利益が見込める）／抽選開始待ち／通常／休止（除外）
頻度の下限は polite の最短間隔（MIN_INTERVAL_MIN = 30分）。取得先の利用条件・アクセス間隔を優先し、これより短くしない。
在庫の有効期間（3時間）は延ばさない: 利益候補は有効期間内に必ず再確認できる間隔（90分）にする。
"""
from __future__ import annotations

from src.market.stock_probe import MIN_INTERVAL_MIN

PROFIT, RESTOCK, LOTTERY, NORMAL, PAUSED = "profit_candidate", "restock_wait", "lottery_wait", "normal", "paused"
INTERVAL_MIN = {PROFIT: 90.0, RESTOCK: 120.0, LOTTERY: 120.0, NORMAL: 360.0, PAUSED: None}      # None = 取得しない
ORDER = (PROFIT, LOTTERY, RESTOCK, NORMAL, PAUSED)


def classify(rec: dict) -> str:
    """逆引きの1件（reverse_history.analyze_product の結果）→ 取得の区分。"""
    status, net = rec.get("status", ""), rec.get("net_estimated")
    if status == "除外" and (net is None or net < 0 or rec.get("resale_sourcing") == "NG"):
        return PAUSED if rec.get("resale_sourcing") == "NG" or (net is not None and net < 0) else NORMAL
    avail = str(rec.get("availability") or "")
    if status.startswith("実行可能") or (net is not None and net >= 5000 and status in ("参考", "監視")):
        if avail.startswith(("LOTTERY", "PREORDER")):
            return LOTTERY
        if not rec.get("purchasable_now") and status == "監視":
            return RESTOCK
        return PROFIT
    if status == "監視":
        return LOTTERY if avail.startswith(("LOTTERY", "PREORDER")) else RESTOCK
    return NORMAL


def intervals(records: list[dict]) -> dict:
    """{product_id: 取得間隔（分）。None は取得しない}。間隔は polite の最短間隔を下回らない。"""
    out = {}
    for r in records:
        m = INTERVAL_MIN[classify(r)]
        out[r["product_id"]] = None if m is None else max(m, MIN_INTERVAL_MIN)
    return out


def plan(records: list[dict]) -> list[dict]:
    """優先順位の高い順の取得計画。"""
    rows = [{"product_id": r["product_id"], "class": classify(r), "interval_min": intervals([r])[r["product_id"]],
             "net_estimated": r.get("net_estimated")} for r in records]
    return sorted(rows, key=lambda x: (ORDER.index(x["class"]), -(x["net_estimated"] or -10 ** 9)))
