# -*- coding: utf-8 -*-
"""購入側の選択 → 経費 → 利益区分を1か所で行う（product_acquisition_status と統合テストが同じ関数を通る）。

  購入側の行（公式・販売店別）→ 適格性（purchase_eligibility）→ 送料込みの最安値 → 経費（送料は行の根拠 or 公式）
  → 買取価格との照合・利益区分（profit_classes.classify）→ LP・通知の候補（candidate。配信はしない）
不採用になった行は pick_buy_row_detail の理由に残り、別の処理が採用しない（採用は choose の1か所）。
"""
from __future__ import annotations

from datetime import datetime

from src.market import profit_classes as pc


def evaluate_product(*, product_id: str, target: dict, stock_rows: list, sell_row, sell_fresh: bool, availability: str,
                     retail_ended: bool, closed_domains, registry: dict, now: datetime, hours: float,
                     ship_fn, defaults: dict, category: str | None = None) -> dict:
    """classify の結果（reasons には購入側の不適格理由 buy_ineligible:* を含む）。ship_fn(product_id, url, price)->{"fee","source"}。"""
    prod = {"product_id": product_id, "category": category}
    buy_row, buy_now, buy_why = pc.pick_buy_row_detail(stock_rows, now, hours, closed_domains, target=target,
                                                      registry=registry, product=prod)
    url = (buy_row or {}).get("source_url") or (buy_row or {}).get("url") or ""
    ship = ship_fn(product_id, url, pc._money((buy_row or {}).get("price")))
    fee, basis = ship["fee"], f"official:{ship.get('source')}"
    row_ship = (buy_row or {}).get("shipping_jpy")
    if isinstance(row_ship, int) and not isinstance(row_ship, bool) and row_ship >= 0 \
            and (buy_row.get("shipping_basis") or "unknown") != "unknown":
        fee, basis = row_ship, f"official:{buy_row['shipping_basis']}"           # 販売店が示した送料（根拠つき）
    costs = pc.build_costs(buy_shipping=fee, buy_shipping_basis=basis, defaults=defaults)
    res = pc.classify(buy_row=buy_row, buy_now=buy_now, sell_row=sell_row, sell_fresh=sell_fresh, availability=availability,
                      retail_ended=retail_ended, costs=costs, now=now, hours=hours, theory=None, condition_registry=registry,
                      closed_domains=closed_domains, product=prod)
    res["reasons"] = list(dict.fromkeys(res["reasons"] + [f"buy_ineligible:{x}" for x in buy_why]))
    res["buy_row"] = buy_row
    res["buy_now"] = buy_now
    return res


def candidate(res: dict, product_id: str) -> dict | None:
    """LP・通知の候補（配信はしない）。現在購入可能（C）で純利益がプラスのものだけ。根拠（URL・時刻）を持つ。"""
    if res.get("class") != "C" or not res.get("net_profit") or res["net_profit"] <= 0:
        return None
    return {"product_id": product_id, "net_profit": res["net_profit"], "net_profit_verified": res.get("net_profit_verified"),
            "cost_status": res.get("cost_status"), "buy": res["buy"], "sell": res["sell"], "notify": False}
