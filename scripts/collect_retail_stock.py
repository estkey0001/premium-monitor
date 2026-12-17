#!/usr/bin/env python3
"""販売店ごとの購入側の観測（税込価格・在庫・商品の識別）を取る。

守ること:
- 取得は、同じ実行で recheck_official が既に取った本文（非公開のキャッシュ .private/run_cache/）を再利用する（二重アクセスの防止）。
  キャッシュが無いときだけ polite 経由で取るが、それも公開許可台帳（data/publication_ledger.json）で fetch_allowed・
  internal_use_allowed が承認済みの取得元だけ。台帳に無い・未承認の取得元は、新しい取得をしない（fetch_not_permitted）
- 設定値（カタログの型番・JAN）と、ページに書かれていた値（observed）を分ける。一致が確認できなければ価格を採用しない
- 取得前に取得許可、内部利用前に内部利用許可、永続保存前に保存許可、公開前に個別価格の公開許可を確認する。許可の無い行は書かない（件数だけ記録する）
- 保存してよい行は非公開（.private/retail_observations/latest.json）にだけ書く。公開リポジトリに入る exports/retail_observations/latest.json は、
  台帳で個別価格の公開が承認された取得元だけ価格・URL・時刻を出し、承認のない取得元は出さない（保存の許可すら無ければ行ごと出さない）
- 取得に失敗した行は attempt_ok=False の観測として残す（在庫の確認時刻にしない。過去の在庫ありを復活させない根拠になる）
- 生 HTML・Cookie・認証情報は保存しない
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

CATALOG = ROOT / "config" / "retail_store_catalog.yaml"
PRIVATE_OUT = ROOT / ".private" / "retail_observations" / "latest.json"
PUBLIC_OUT = ROOT / "exports" / "retail_observations" / "latest.json"
IDENT = ("model_number", "jan", "capacity", "color")


def identity_status(expected: dict, observed: dict) -> str:
    """設定値と観測値の照合。match / mismatch:<項目> / unverified（観測が1つも無い・設定値と照合できた項目が無い）。"""
    matched = 0
    for k in IDENT:
        want, got = expected.get(k), observed.get(k)
        if not want or not got:
            continue
        if str(want).strip().upper() != str(got).strip().upper():
            return f"mismatch:{k}"
        matched += 1
    return "match" if matched else "unverified"


# 保存した時刻と今の時計のずれの許容（同じ Mac の時計でも秒単位でずれる）。これを超える未来は採らず、許容内でも「今」に丸める
CLOCK_SKEW = timedelta(seconds=300)    # run_cache.CLOCK_SKEW_SEC と同じ値（キャッシュ共通処理で先に検証される。ここは直接渡された cache_get 用）


def collect(catalog: dict, fetch, now: datetime, ledger=None, cache_get=None, clock=None) -> tuple[list, dict]:
    from src.collectors import run_cache
    from src.market import availability_classifier as ac
    from src.market import publication_guard as pg
    from src.market import retail_observations as ro
    from src.market import store_page_parsers as sp
    cache_get = cache_get or (lambda u: run_cache.get(u, ledger=ledger))
    clock = clock or (lambda: now)                # 直接取得した時刻（実行時は実時刻を渡す。テストでは now）
    from src.tcg.models import JST
    rows, status = [], {}
    stamp = now.isoformat(timespec="seconds")
    for e in catalog.get("entries") or []:
        key = f"{e['product_id']}@{e['store_id']}"
        store = (catalog.get("stores") or {}).get(e["store_id"]) or {}
        parser = getattr(sp, store.get("parser", ""), None)
        expected = {k: e.get(f"expected_{k}") for k in IDENT}
        base = dict(product_id=e["product_id"], store_id=e["store_id"], url=e["url"],
                    **{f"expected_{k}": v for k, v in expected.items()}, attempted_at=stamp)
        if parser is None:
            status[key] = "no_parser"
            continue
        if not pg.can_fetch(ledger, e["store_id"], now) or not pg.url_matches_source(ledger, e["store_id"], e["url"]):
            status[key] = "fetch_not_permitted"        # 取得・内部利用の許可が無い（未登録・未承認・期限切れ・URL が台帳の公式ドメインでない）取得元は、取得もキャッシュの再利用もしない
            continue
        got = cache_get(e["url"])
        html, why, from_cache = (got if isinstance(got, str) else (got or (None, None))[0]), "", False
        fetched_at = None
        if html is not None:
            at = got[1] if isinstance(got, tuple) else None
            from_cache = True
            fetched_at = datetime.fromtimestamp(at, JST) if run_cache.valid_epoch(at) else None     # NaN・無限大・不正値は取得時刻なし
            if fetched_at is None or fetched_at > now + CLOCK_SKEW:
                html, from_cache = None, False          # 取得時刻が分からない・時計のずれの許容（5分）を超える未来のキャッシュは採らない（現在時刻で補わない）
            else:
                fetched_at = min(fetched_at, now)       # 許容内のずれでも「いまより新しい取得時刻」にはしない（鮮度が実際より延びない）
        if html is None:
            html, why = fetch(e["url"])
            fetched_at = clock() if html is not None else None
        if html is None:
            status[key] = why or "fetch_failed"                      # 403・429・robots 禁止・失敗は観測にしない（失敗の記録だけ残す）
            rows.append(ro.make_observation(**base, attempt_ok=False, stock_state=ac.UNKNOWN, stock_evidence=status[key]))
            continue
        fetched_str = fetched_at.isoformat(timespec="seconds")      # 価格・在庫の確認日時は取得した時刻（解析・評価の時刻ではない）
        page = parser(html, e["url"])
        observed = {k: (page["observed"] or {}).get(k) for k in IDENT}
        ident = identity_status(expected, observed)
        problems = list(page.get("problems") or [])
        d = ac.classify_detail(schema_availability=page["schema_availability"], short_texts=page["short_texts"],
                               buttons=page["buttons"])
        state, reason = d["state"], d["reason"]
        price = page["price_tax_included"]
        if ident != "match":
            price, state, reason = None, ac.UNKNOWN, f"identity_{ident}"      # 別商品・確認できない商品の価格・在庫は採らない
        elif problems:
            price = None
        definite = state in (ac.IN_STOCK, ac.OUT_OF_STOCK, ac.PREORDER)
        rows.append(ro.make_observation(
            **base, **{f"observed_{k}": v for k, v in observed.items()}, identity_status=ident, condition=None,
            price_tax_included=price, price_tax_basis=page.get("price_tax_basis") if price else "none",
            shipping_jpy=None, shipping_basis="unknown", membership_required=None,
            stock_state=state, stock_evidence=reason, price_observed_at=fetched_str if price else None,
            stock_checked_at=fetched_str if definite else None, attempt_ok=True,
            fetched_at=fetched_str, parsed_at=stamp, from_cache=from_cache))
        status[key] = f"{state}:{reason}" + (f" problems={','.join(problems)}" if problems else "") + ("" if price else " price=withheld")
    return rows, status


def public_rows(rows: list, ledger, now: datetime) -> list:
    """公開用の行。承認のない取得元は価格・URL・時刻を出さない（保存の許可すら無ければ行ごと出さない）。"""
    from src.market import publication_guard as pg
    out = []
    for r in rows:
        pr = pg.public_row(r, ledger, r["store_id"], now)
        if pr is not None:
            out.append(pr)
    return out


def main(fetch=None, now: datetime | None = None, private_out: Path = PRIVATE_OUT, public_out: Path = PUBLIC_OUT, ledger="load") -> int:
    import yaml
    from src.market import publication_guard as pg
    from src.market import retail_observations as ro
    from src.tcg.models import now_jst
    clock_real = fetch is None                      # 実取得のときは、取得した実時刻を記録する
    if fetch is None:
        from recheck_official import _fetch as fetch
    now = now or now_jst()
    ledger = pg.load_ledger() if ledger == "load" else ledger
    rows, status = collect(yaml.safe_load(CATALOG.read_text(encoding="utf-8")) or {}, fetch, now, ledger, clock=(now_jst if clock_real else None))
    # 保存の許可（取得・内部利用・保存）がある取得元の行だけ永続保存する。許可の無い行は、価格・URL・商品情報をファイルに残さず、件数だけ記録する
    storable = [r for r in rows if pg.can_store(ledger, r["store_id"], now)]
    suppressed = {"not_storable": len(rows) - len(storable)} if len(rows) != len(storable) else None
    ro.save(private_out, storable, now, suppressed)
    ro.save(public_out, public_rows(storable, ledger, now), now)
    kinds: dict = {}
    for s in status.values():
        k = s.split(" ")[0]
        kinds[k] = kinds.get(k, 0) + 1
    print(f"[collect_retail_stock] 対象 {len(status)} 件 / 観測 {len(rows)} 件 / {kinds}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
