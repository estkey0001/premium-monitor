# -*- coding: utf-8 -*-
"""公式価格の時間軸（発売時定価・観測当時・現在・将来の改定・購入経路ごとの価格）と、過去の比較の根拠の分類。

価格の種類（混ぜない）:
  launch_list     発売時定価（商品マスターの `launch_list_price`。無ければ不明。retail_price・previous_registered_price は発売時定価ではない）
  observed        観測当時の公式販売価格（公式価格の履歴の観測。観測の日付ごと）
  current         現在の公式販売価格（retail_price。current_official_price_checked_on の日に確認した値）
  scheduled       将来の改定予定価格（announced_price_revision。適用日の前に現在価格として使わない）
  purchasable     実際に購入可能な価格（購入側の観測。ここでは決めない）
  lottery_winner  抽選当選者だけが買える価格 / member 会員限定価格 / campaign キャンペーン価格（購入経路ごと。商品マスターの purchase_channels）

過去の定価超えの比較根拠（A・B と C・D を同じ実績として数えない）:
  A  同日または有効な観測期間内（OBS_VALID_DAYS 日以内）の公式価格との比較
  B  当時の有効な価格改定履歴（price_revisions）との比較
  C  発売時定価だけを使った参考比較
  D  現行価格だけを使った参考比較
  E  商品状態・型番が不明で比較不可（現在の状態を過去の観測に遡って補完しない）
実績に数えるのは、状態・型番が確認できた A・B だけ。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from src.market.price_schedule import _d, current_official_price

OBS_VALID_DAYS = 3
SHOCKS = (0.0, -0.05, -0.10, 0.05, 0.10)           # 将来の買取価格のシナリオ（推測で確定しない）
SHOCK_LABEL = {0.0: "据え置き", -0.05: "5%下落", -0.10: "10%下落", 0.05: "5%上昇", 0.10: "10%上昇"}
CHANNELS = ("general", "lottery_winner", "member", "campaign")


def price_kinds(product: dict, on=None) -> dict:
    """商品の価格を種類ごとに分けて返す。不明な種類は None（他の種類で補わない）。"""
    cur = current_official_price(product, on or date.today())
    rev = product.get("announced_price_revision") or {}
    return {"launch_list": product.get("launch_list_price"), "current": product.get("retail_price"),
            "current_checked_on": product.get("current_official_price_checked_on"),
            "scheduled": {"price": rev.get("price"), "effective_on": str(rev.get("effective_on") or "")} if rev.get("price") else None,
            "in_effect": cur, "purchasable": None,
            "channels": {c: None for c in CHANNELS if c != "general"} | {k["channel"]: k for k in product.get("purchase_channels") or []}}


def channel_price(product: dict, channel: str, on, *, won_on=None) -> dict:
    """購入経路ごとの価格。改定前に当選した人に旧価格が適用されるかは、商品マスターの purchase_channels の price_rule で決める
    （price_at_lottery_time=当選時の価格 / price_at_purchase_time=購入時の価格 / 無ければ unconfirmed=確認できていない。推測しない）。"""
    day, k = _d(on), None
    for c in product.get("purchase_channels") or []:
        if c.get("channel") == channel:
            k = c
    base = current_official_price(product, day)
    if channel == "general" or k is None and channel not in CHANNELS:
        return {"channel": channel, "price": base["price"], "basis": base["basis"], "verified": base["verified"]}
    if k is None:
        return {"channel": channel, "price": None, "basis": "channel_price_unknown", "verified": False}
    if channel == "lottery_winner":
        rule = k.get("price_rule") or "unconfirmed"
        old = product.get("retail_price")
        eff = _d((product.get("announced_price_revision") or {}).get("effective_on"))
        w = _d(won_on)
        if rule == "price_at_lottery_time" and w is not None and eff is not None and w < eff:
            return {"channel": channel, "price": old, "basis": "old_price_applies_to_prior_winner", "verified": bool(k.get("verified"))}
        if rule == "price_at_purchase_time" or (w is not None and eff is not None and w >= eff):
            return {"channel": channel, "price": base["price"], "basis": base["basis"], "verified": base["verified"]}
        return {"channel": channel, "price": None, "basis": "unconfirmed_winner_price_rule", "verified": False}
    return {"channel": channel, "price": k.get("price"), "basis": f"{channel}_price", "verified": bool(k.get("verified")),
            "valid_until": k.get("valid_until")}


def scenarios(buyback, product: dict, costs_total, on=None) -> dict:
    """現在の買取価格を基準に、現行価格と改定後価格での利益を、将来の買取価格のシナリオごとに出す。"""
    if not buyback or costs_total is None:
        return {"computable": False}
    k = price_kinds(product, on)
    rows = []
    for s in SHOCKS:
        b = int(round(buyback * (1 + s)))
        row = {"shock": s, "label": SHOCK_LABEL[s], "buyback": b}
        if k["current"]:
            row["net_at_current"] = b - int(k["current"]) - costs_total
        if k["scheduled"]:
            row["net_at_revised"] = b - int(k["scheduled"]["price"]) - costs_total
        rows.append(row)
    base = rows[0]
    gone = base.get("net_at_current", -1) > 0 and base.get("net_at_revised", 1) <= 0 if k["scheduled"] else False
    return {"computable": True, "scenarios": rows, "profit_vanishes_after_revision": gone,
            "effective_on": k["scheduled"]["effective_on"] if k["scheduled"] else None,
            "note": "将来の買取価格は推測で確定しない（据え置きを基準に±5%・±10%を並べるだけ）"}


def basis_for_day(product: dict, d: date, official_points: dict, revisions: list | None = None) -> tuple:
    """日付 d の買取と比べる公式価格とその根拠（A〜D）。(価格, 根拠, 補足)。"""
    prior = [x for x in official_points if x <= d]
    if prior:
        near = max(prior)
        if (d - near).days <= OBS_VALID_DAYS:
            return official_points[near], "A", f"observed:{near.isoformat()}"
    for r in revisions or []:                         # 価格改定履歴（from, to, price）が d を覆う
        f, t = _d(r.get("from")), _d(r.get("to"))
        if f and f <= d and (t is None or d <= t):
            return int(r["price"]), "B", f"revision:{r.get('from')}"
    if product.get("launch_list_price"):
        return int(product["launch_list_price"]), "C", "launch_list_only"
    if product.get("retail_price"):
        return int(product["retail_price"]), "D", "current_only"
    return None, "E", "no_official_price"


def classify_over_list(product: dict, bb: dict, official_points: dict, today: date, days: int, *, comparable=lambda d: False,
                       revisions: list | None = None) -> dict:
    """過去 days 日の、買取が公式価格を上回った日を根拠 A〜E に分ける。comparable(d) は、その日の買取の状態・型番が確認できているか
    （確認できなければ E。現在の状態を過去に遡って補完しない）。実績 = comparable な A・B だけ。C・D は参考。"""
    out = {"A": [], "B": [], "C": [], "D": [], "E": []}
    compared = {"A": 0, "B": 0, "C": 0, "D": 0, "E": 0}                 # 超過の有無に関係なく、その日に比べられた根拠の数
    for d in sorted(bb):
        if not (today - timedelta(days=days) < d <= today):
            continue
        off, b, note = basis_for_day(product, d, official_points, revisions)
        compared[b] += 1
        if off is None or bb[d] <= off:
            continue
        rec = {"date": d.isoformat(), "buyback": bb[d], "official": off, "gap": bb[d] - off, "price_basis": b, "note": note}
        out["E" if not comparable(d) else b].append(rec)
        if not comparable(d):
            out["E"][-1]["price_basis_if_comparable"] = b
    return {"days": days, "compared_days_by_basis": compared, "counts": {k: len(v) for k, v in out.items()}, "achievement": len(out["A"]) + len(out["B"]),
            "reference_only": len(out["C"]) + len(out["D"]), "not_comparable": len(out["E"]), "detail": out}
