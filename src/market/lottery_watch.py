# -*- coding: utf-8 -*-
"""抽選・予約・再販の優先監視（内部・非公開）。

既存の `compute_lottery_status`（日時は公式記載のものだけ。推測しない）の結果を、利益の判断で使う 8 区分にまとめる:
  今応募できる / 応募開始前 / 残り24時間以内 / 応募終了 / 当選者購入期間 / 次回抽選待ち / 日程未確認 / 取得失敗

- **当選者購入期間は一般購入可能ではない。** `general_purchasable` は常に False（当選者だけが買える）。
- 取得に失敗した取得元は「取得失敗」。「抽選なし」「応募終了」にしない。
- 抽選待ちの利益判定は、将来の定価の改定予定も反映する（改定で利益が消える商品を区別する）。
"""
from __future__ import annotations

from typing import Optional

from src.market import price_timeline as pt
from src.tcg.lottery import schema as ls

C_OPEN = "今応募できる"
C_UPCOMING = "応募開始前"
C_SOON = "残り24時間以内"
C_CLOSED = "応募終了"
C_WINNER = "当選者購入期間"
C_NEXT_WAIT = "次回抽選待ち"
C_UNKNOWN = "日程未確認"
C_FAILED = "取得失敗"
CLASSES = (C_OPEN, C_UPCOMING, C_SOON, C_CLOSED, C_WINNER, C_NEXT_WAIT, C_UNKNOWN, C_FAILED)

_MAP = {ls.L_OPEN: C_OPEN, ls.L_UPCOMING: C_UPCOMING, ls.L_ENDING_SOON: C_SOON, ls.L_CLOSED: C_CLOSED, ls.L_RESULT_PENDING: C_CLOSED,
        ls.L_WINNER_ANNOUNCED: C_CLOSED, ls.L_WINNER_PURCHASE_PERIOD: C_WINNER, ls.L_ENDED: C_NEXT_WAIT, ls.L_UNKNOWN: C_UNKNOWN}
APPLY_NOW = {C_OPEN, C_SOON}


def classify_event(ev: dict, now=None, *, fetch_ok: bool = True) -> dict:
    """1 件の抽選イベントを 8 区分へ。fetch_ok=False（取得元の取得に失敗した）なら「取得失敗」。"""
    if not fetch_ok:
        return {"class": C_FAILED, "general_purchasable": False, "can_apply": False, "internal": None}
    st = ls.compute_lottery_status(ev, now)
    c = _MAP.get(st, C_UNKNOWN)
    return {"class": c, "internal": st, "can_apply": c in APPLY_NOW, "winner_only_purchase": c == C_WINNER,
            "general_purchasable": False}               # 抽選・当選者購入期間は一般購入可能ではない


def classify_product(events: list, now=None, *, fetch_ok: bool = True) -> dict:
    """同じ商品の複数イベントから、いま最も行動に近い区分を選ぶ（応募できる > 24時間以内を含む > 開始前 > 当選者購入期間 > 応募終了 > 次回待ち > 未確認 > 取得失敗）。"""
    if not fetch_ok and not events:
        return {"class": C_FAILED, "events": [], "general_purchasable": False, "can_apply": False}
    rank = {C_SOON: 0, C_OPEN: 1, C_UPCOMING: 2, C_WINNER: 3, C_CLOSED: 4, C_NEXT_WAIT: 5, C_UNKNOWN: 6, C_FAILED: 7}
    out = [classify_event(e, now, fetch_ok=fetch_ok) for e in events]
    if not out:
        return {"class": C_NEXT_WAIT, "events": [], "general_purchasable": False, "can_apply": False}   # イベントが無い＝取得できているが抽選なし
    best = min(out, key=lambda o: rank[o["class"]])
    return {"class": best["class"], "events": out, "general_purchasable": False, "can_apply": any(o["can_apply"] for o in out),
            "winner_only_purchase": any(o.get("winner_only_purchase") for o in out)}


def wait_profit(product: dict, buyback: Optional[int], costs_total: Optional[int], now=None, *, channel: str = "lottery_winner", won_on=None) -> dict:
    """抽選待ち・再販待ちの利益。現行の公式価格と、将来の改定予定（あれば）の両方で計算し、改定で利益が消えるかを返す。"""
    d = now.date() if hasattr(now, "date") else now
    cp = pt.channel_price(product, channel, d, won_on=won_on)
    sc = pt.scenarios(buyback, product, costs_total, d)
    if not sc.get("computable"):
        return {"computable": False, "channel_price": cp, "reason": "買取価格または経費が未確認"}
    base = sc["scenarios"][0]                      # 買取が据え置きの行
    return {"computable": True, "channel_price": cp, "profit_vanishes_after_revision": bool(sc.get("profit_vanishes_after_revision")),
            "net_at_current": base.get("net_at_current"), "net_at_revised": base.get("net_at_revised"), "scenarios": sc}
