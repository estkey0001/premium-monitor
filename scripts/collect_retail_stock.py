#!/usr/bin/env python3
"""販売店ごとの購入側の観測（税込価格・在庫・商品の識別）を取り、exports/retail_observations/latest.json に書く。

- 対象は config/retail_store_catalog.yaml の商品×店だけ。取得は scripts/recheck_official._fetch（polite）経由
- 在庫の確認時刻（stock_checked_at）は、在庫が確定した（in_stock / out_of_stock / preorder）ときだけ付ける。不明・失敗には付けない
- 価格の観測時刻は、価格が読めたときだけ付ける。取得失敗の時刻を観測として書かない
- 取得に失敗した行は前回の値を残さず、今回の行を作らない（古い在庫を新しく見せない）。理由は status に件数だけ出す
- 出力は公開リポジトリに入る。生 HTML・Cookie・認証情報は保存しない（価格・在庫・識別子・URL だけ）
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

CATALOG = ROOT / "config" / "retail_store_catalog.yaml"
OUT = ROOT / "exports" / "retail_observations" / "latest.json"


def collect(catalog: dict, fetch, now: datetime) -> tuple[list, dict]:
    from src.market import availability_classifier as ac
    from src.market import retail_observations as ro
    from src.market import store_page_parsers as sp
    rows, status = [], {}
    for e in catalog.get("entries") or []:
        store = (catalog.get("stores") or {}).get(e["store_id"]) or {}
        parser = getattr(sp, store.get("parser", ""), None)
        if parser is None:
            status[f"{e['product_id']}@{e['store_id']}"] = "no_parser"
            continue
        html, why = fetch(e["url"])
        key = f"{e['product_id']}@{e['store_id']}"
        if html is None:
            status[key] = why or "fetch_failed"                     # 403・429・robots 禁止・失敗は行を作らない
            continue
        page = parser(html, e["url"])
        target = e.get("target") or {}
        d = ac.classify_detail(schema_availability=page["schema_availability"], short_texts=page["short_texts"],
                               buttons=page["buttons"], target=target, observed=page["observed"])
        price = page["price_tax_included"]
        stamp = now.isoformat(timespec="seconds")
        definite = d["state"] in (ac.IN_STOCK, ac.OUT_OF_STOCK, ac.PREORDER)
        rows.append(ro.make_observation(
            product_id=e["product_id"], store_id=e["store_id"], model_number=e.get("model_number"), jan=e.get("jan"),
            capacity=e.get("capacity"), color=e.get("color"), condition=None,
            price_tax_included=price, shipping_jpy=None, shipping_basis="unknown",
            membership_required=None, stock_state=d["state"], stock_evidence=d["reason"],
            price_observed_at=stamp if price else None, stock_checked_at=stamp if definite else None, url=e["url"]))
        status[key] = f"{d['state']}:{d['reason']}" if price else f"no_price:{d['reason']}"
    return rows, status


def main(fetch=None, now: datetime | None = None, out: Path = OUT) -> int:
    import yaml
    from src.market import retail_observations as ro
    from src.tcg.models import now_jst
    if fetch is None:
        from recheck_official import _fetch as fetch
    now = now or now_jst()
    rows, status = collect(yaml.safe_load(CATALOG.read_text(encoding="utf-8")) or {}, fetch, now)
    ro.save(out, rows, now)
    kinds: dict = {}
    for s in status.values():
        kinds[s] = kinds.get(s, 0) + 1
    print(f"[collect_retail_stock] 対象 {len(status)} 件 / 観測 {len(rows)} 件 / {kinds}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
