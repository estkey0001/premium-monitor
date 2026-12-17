# -*- coding: utf-8 -*-
"""購入側の1行が「いま購入できる候補」として適格かの判定（唯一の規則）。pick_buy_row と pick_cheapest はここを使う。

条件（すべて満たす行だけが適格。不適格な行は理由を残し、次に安い適格な行が選ばれる）:
- 販売経路が閉じていない（抽選終了・販売終了）
- 在庫が「在庫あり」で、在庫の確認時刻が在庫の有効期限（既定 3 時間。availability_classifier.TTL_HOURS）以内
  ※価格の有効期限（既定 24 時間）とは別。価格が24時間以内でも、在庫の期限が切れていれば現在購入可能にしない
- 価格が正で、価格の観測時刻が価格の有効期限以内
- 最新の取得が失敗・不明だった行（latest_attempt_ok が False で、在庫の確認より新しい）は、過去の在庫ありを復活させない
- 商品の識別: 行が観測した識別子（observed_*）が対象と一致する。設定値（expected_*）は観測ではないので照合に使わない
  対象にある項目が観測に無ければ「確認できない」。行が識別子を持たない公式ストアの行は product_id の対応だけ（identity_by_product_key）
- 状態: 新品・新品未開封と確認できた（resolve_buy_condition）。中古・展示・整備済み・不明は不適格
- 会員限定でない、かつ購入条件が確認済み（membership_required が False、または販売経路の登録が False と明記）
- 価格異常でない（3件以上の価格の中央値から50%以上外れていない）
比較は送料込みの仕入れ総額（価格＋送料）で行う。送料が不明の行は総額が不明（None）で、総額が分かる行より後に並べる（0円にしない）。
"""
from __future__ import annotations

import statistics
from datetime import datetime

ANOMALY_RATIO = 0.5
PRICE_HOURS_DEFAULT = 24.0
NEW_CONDITIONS = ("new", "new_unopened")


def _pc():
    from src.market import profit_classes as pc
    return pc


def _ac():
    from src.market import availability_classifier as ac
    return ac


def landed_cost(row) -> int | None:
    """送料込みの仕入れ総額。送料が不明（None・数でない・負）なら None。"""
    pc = _pc()
    price = pc._money(row.get("price"))
    ship = row.get("shipping_jpy")
    if price is None or isinstance(ship, bool) or not isinstance(ship, int) or ship < 0:
        return None
    return price + ship


def identity_check(row: dict, target: dict | None) -> tuple[bool, str]:
    """観測した識別子と対象の照合。target の項目: model_number / jan / capacity / color / edition。"""
    observed_keys = [k for k in row if k.startswith("observed_")]
    if not target or not any(target.values()):
        return True, ""
    if not observed_keys:
        return True, "identity_by_product_key"             # 公式ストアの行（行に識別子の観測が無い）
    for k, want in target.items():
        if not want:
            continue
        got = row.get(f"observed_{k}")
        if not got:
            return False, f"identity_unverified:{k}"
        if str(got).strip().upper() != str(want).strip().upper():
            return False, f"identity_mismatch:{k}"
    return True, ""


def anomaly(price, all_prices) -> bool:
    ps = [p for p in all_prices if isinstance(p, int) and p > 0]
    if len(ps) < 3 or not price:
        return False
    med = statistics.median(ps)
    return med > 0 and abs(price - med) / med >= ANOMALY_RATIO


def evaluate(row: dict, *, now: datetime, price_hours: float = PRICE_HOURS_DEFAULT, stock_ttl_hours: float | None = None,
             target: dict | None = None, registry: dict | None = None, product: dict | None = None,
             closed_domains=(), all_prices=()) -> dict:
    """{"eligible", "reasons", "condition", "condition_basis", "landed_cost"}"""
    pc, ac = _pc(), _ac()
    reasons: list[str] = []
    if pc._is_closed_row(row, closed_domains):
        reasons.append("closed_channel")
    price = pc._money(row.get("price"))
    if price is None:
        reasons.append("no_price")
    elif not pc.is_fresh(row.get("price_observed_at"), now, price_hours):
        reasons.append("price_expired")
    checked = pc._parse_dt(row.get("last_checked_at"))
    ttl = {**ac.TTL_HOURS, ac.IN_STOCK: stock_ttl_hours} if stock_ttl_hours is not None else None
    if str(row.get("state")) != "IN_STOCK":
        reasons.append("not_in_stock")
    elif ac.effective_state(ac.IN_STOCK, checked, now, ttl) != ac.IN_STOCK:
        reasons.append("stock_expired")                       # 価格が24時間以内でも、在庫の期限が切れていれば不可
    if row.get("latest_attempt_ok") is False:
        at = pc._parse_dt(row.get("latest_attempt_at"))
        if at is None or checked is None or at >= checked:
            reasons.append("latest_fetch_failed")             # 最新の取得が失敗・不明。過去の在庫ありを復活させない
    ok, why = identity_check(row, target)
    if not ok:
        reasons.append(why)
    cond, basis = pc.resolve_buy_condition(row, registry, now, product)
    if cond not in NEW_CONDITIONS:
        reasons.append("buy_condition_unknown" if cond == pc.COND_UNKNOWN else f"buy_condition_not_new:{cond}")
    member = row.get("membership_required")
    if member is True:
        reasons.append("membership_required")
    elif member is not False and not _registry_no_membership(row, registry, now, product):
        reasons.append("purchase_condition_unconfirmed")       # 会員限定・購入条件が不明なら確認済みと扱わない
    if anomaly(price, all_prices):
        reasons.append("price_anomaly")
    return {"eligible": not reasons, "reasons": reasons, "condition": cond, "condition_basis": basis,
            "landed_cost": landed_cost(row)}


def _registry_no_membership(row, registry, now: datetime | None = None, product: dict | None = None) -> bool:
    """登録が「会員登録なしで買える」の根拠になるか。membership_required=False と書いてあるだけでは足りず、
    承認状態・確認日（期限内・未来でない）・確認方法・対象商品／カテゴリ・URLパス・公式ドメイン・除外パスをすべて検証した登録だけ。
    未承認・期限切れ・別商品向け・対象範囲外の登録は、会員条件の根拠にしない。"""
    e = (registry or {}).get(_pc().channel_id(row))
    if not isinstance(e, dict) or e.get("membership_required") is not False:
        return False
    ok, _why = _pc().validate_registry_entry(e, row, now, product)
    return ok


def choose(rows: list, **kw) -> tuple[dict | None, list[dict]]:
    """適格な行から送料込みの総額が最小の行を選ぶ。(行, 全行の判定の一覧)。不適格な最安値を除いた次の適格な行を選べる。"""
    pc = _pc()
    all_prices = [pc._money(r.get("price")) for r in rows if isinstance(r, dict)]
    results = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        ev = evaluate(r, all_prices=all_prices, **kw)
        results.append({"row": r, **ev})
    elig = [x for x in results if x["eligible"]]
    if not elig:
        return None, results
    best = min(elig, key=lambda x: (x["landed_cost"] is None, x["landed_cost"] if x["landed_cost"] is not None else pc._money(x["row"]["price"]),
                                    pc._money(x["row"]["price"]), str(x["row"].get("key") or "")))
    return best["row"], results
