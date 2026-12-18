#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""価格・在庫だけを確認する軽量な処理（Daily LP Update とは別。ローカルで手動実行。cron・通知には接続しない）。

流れ: 前回の状態を読む（schema・バージョン付き。壊れていれば初期化して理由を出す）→ 台帳で保存・利用できなくなった取得元の行を外す →
店舗ごとの最短間隔・次回取得可能日時（失敗が続くと指数的に延びる）・商品ごとの再取得間隔を守って、許可された取得元だけ polite 経由で取得
（連続失敗・403・429 で停止）→ 非公開の履歴へ反映 → 前回との差（価格変化・在庫復活・売り切れ）→ 購入側の状態を5つに分ける
（最新の試行が失敗した行は unknown。過去の在庫ありを現在購入可能のまま残さない）→ （--profit のとき）在庫確認の直後に利益判定 →
通知候補を「生成」する（重複を除く。配信しない。生成した記録は配信した記録ではない）。
在庫の有効期間（3時間）は延ばさない。出力は .private/ だけ（公開リポジトリに入れない）。

引数: --profit / --state-dir DIR（状態・履歴。既定 .private/）/ --out-dir DIR（出力。既定は --state-dir か .private/）/
--product-interval 商品ID=分（商品ごとの再取得間隔。複数可）/ --min-interval-min 分。
オフライン再生（実取得は変えない）: --fixture-dir DIR（DIR/responses.json の URL ごとの保存済みレスポンスを返す。ネットワークに出ない）。
次の引数は --fixture-dir のときだけ使える（実取得で時刻・台帳・カタログを差し替えさせない）: --now / --catalog / --ledger-file / --data-root。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

PRIVATE = ROOT / ".private"
STATE = PRIVATE / "stock_probe_state.json"
OUT = PRIVATE / "stock_probe.json"
HISTORY = PRIVATE / "stock_history_probe.json"
STATE_NAME, OUT_NAME, HISTORY_NAME = STATE.name, OUT.name, HISTORY.name


def _load(p: Path) -> dict:
    """（互換）JSON を読む。状態の読み込みは stock_probe_state.load を使う。"""
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _source_of(url: str) -> str:
    """取得元の識別（sources.yaml に無いホストは、ホスト名で区別する。未登録のホスト同士を同じ取得元として止めない）。"""
    from urllib.parse import urlparse
    from src.collectors import polite
    return polite.source_id_for_url(url) or (urlparse(url).hostname or "")


def run(catalog: dict, fetch, now: datetime, ledger, state: dict, history: dict, *, min_interval_min: float = 30.0,
        profit_fn=None, clock=None, product_intervals: dict | None = None, sleep=None, monotonic=None, cache_get=None, load_info: dict | None = None) -> dict:
    """1回の確認。state は前回の状態（空・旧形式・壊れたものは初期化される）。history は書き換えて返す。
    product_intervals は {商品ID または 在庫履歴のキー: 分}（呼び出し側が渡す、商品ごとの再取得間隔）。
    sleep / monotonic は店舗の間隔を空けるための待ちと時計（テストでは注入。実際には待たない）。"""
    import time
    from src.market import availability_classifier as ac
    from src.market import retail_observations as ro
    from src.market import stock_history as sh
    from src.market import stock_probe as sp
    from src.market import stock_probe_state as spst
    from src.market import publication_guard as pg
    import collect_retail_stock as crs
    st, normalized_info = spst.normalize(state)
    load_info = load_info or normalized_info
    pruned = spst.prune(st, history, ledger, now)         # 保存許可の失効した取得元の行は、判定にも出力にも次の保存にも使わない
    product_intervals = product_intervals or {}
    attempts = {sid: s.get("last_attempt_at") for sid, s in st["stores"].items()}
    entries = catalog.get("entries") or []
    due_entries, skipped_stores, backoff, skipped_products = [], set(), set(), []
    for e in entries:
        sid = e["store_id"]
        nxt = spst.next_allowed(st, sid)
        if not sp.due(attempts, sid, now, min_interval_min):
            skipped_stores.add(sid)
            continue
        if nxt is not None and now < nxt:
            backoff.add(sid)                              # 失敗が続いた取得元は、次回取得可能日時まで取りに行かない
            continue
        key = ro.history_key(e)
        listed = key in product_intervals or e["product_id"] in product_intervals
        iv = product_intervals.get(key, product_intervals.get(e["product_id"]))
        if listed and iv is None:
            continue                                      # 休止（取得しない商品。赤字・転売不可）
        last = sp._dt((st["products"].get(key) or {}).get("last_attempt_at"))
        if iv and last is not None and now - last < timedelta(minutes=float(iv)):
            if key not in skipped_products:
                skipped_products.append(key)              # 商品ごとの再取得間隔が未達
            continue
        due_entries.append(e)
    pacer = sp.Pacer(fetch, _source_of, sleep or time.sleep, monotonic or time.monotonic)
    guarded = sp.StopOnFailures(pacer, _source_of)
    rows, status = crs.collect({**catalog, "entries": due_entries}, guarded, now, ledger, clock=clock,
                               cache_get=cache_get)
    storable = [r for r in rows if pg.can_store(ledger, r["store_id"], now)]
    # 取得の結果（成功・失敗）を、店舗と店舗×商品ごとに残す。失敗を成功・在庫切れ・価格0にしない
    by_store: dict = {}
    for o in storable:
        ok = bool(o.get("attempt_ok")) and o.get("stock_state") != ac.UNKNOWN
        reason = "" if ok else str(o.get("stock_evidence") or "unknown_failure")
        spst.record_product_attempt(st, ro.history_key(o), o["store_id"], o["product_id"], ok, reason, now)
        by_store.setdefault(o["store_id"], []).append((ok, reason))
    for sid, res in by_store.items():
        bad = [r for ok, r in res if not ok]
        spst.record_store_attempt(st, sid, not bad, bad[0] if bad else "", now, min_interval_min)
    prev = dict(st["snapshot"])
    sh.apply(history, [h for h in (ro.to_history_observation(r) for r in storable) if h], now=now)
    cur = sp.snapshot(history["entries"].values())
    events = sp.diff(prev, cur)
    spst.record_events(st, events, cur)
    st["snapshot"] = cur
    groups = {k: [] for k in sp.KINDS}
    view = {}
    for k, e in history["entries"].items():
        p = st["products"].get(k) or {}
        failed = p.get("last_attempt_ok") is False and (sp._dt(p.get("last_attempt_at")) or now) >= (sp._dt(e.get("last_checked_at")) or now)
        view[k] = dict(e, latest_attempt_at=p.get("last_attempt_at"), latest_attempt_ok=p.get("last_attempt_ok")) if p else dict(e)
        if failed:     # 最新の試行が失敗: 過去の在庫あり（・在庫なし）を現在の状態として出さない。価格も出さない
            groups["unknown"].append({"key": k, "product_id": e.get("product_id"), "store_id": e.get("store_id"), "price": None,
                                      "checked_at": None, "valid_until": None, "failure_reason": p.get("last_failure_reason"),
                                      "last_known_state": e.get("state"), "last_known_price": e.get("price"),
                                      "last_attempt_at": p.get("last_attempt_at"), "last_fetched_at": p.get("last_fetched_at")})
            continue
        s = sp.buy_state(e, now)
        groups[s["kind"]].append({"key": e["key"], "product_id": e.get("product_id"), "store_id": e.get("store_id"),
                                  "price": e.get("price"), **{x: s[x] for x in ("checked_at", "valid_until")}})
        if s.get("also_buy_now"):
            groups["buy_now"].append(groups["restocked"][-1])
    cands = list(profit_fn(now, {**history, "entries": view}) if profit_fn else [])     # 最新の試行の結果を付けた履歴で利益を判定する
    fresh, st["candidates_generated"] = sp.dedupe(st["candidates_generated"], cands, now)
    st["candidates_delivered"] = {}                                                      # 配信はしない。配信した記録は作らない
    st["updated_at"] = now.isoformat(timespec="seconds")
    return {"generated_at": now.isoformat(timespec="seconds"), "status": status, "skipped_by_interval": sorted(skipped_stores),
            "skipped_by_backoff": sorted(backoff - skipped_stores), "skipped_products": skipped_products,
            "stopped_sources": sorted(guarded.cut.cut), "waits": pacer.waits, "groups": groups, "events": events,
            "current_candidates": [{**c, "notify": False, "delivered": False} for c in cands],
            "candidates": fresh, "candidates_delivered": False,
            "state": {"load": load_info, "pruned_unpermitted": pruned,
                      "stores": {sid: {k: s.get(k) for k in ("last_attempt_at", "consecutive_failures", "next_allowed_at")}
                                 for sid, s in st["stores"].items()}},
            "_state": st}


def fixture_fetch(fixture_dir: Path):
    """オフライン再生: DIR/responses.json の {URL: {body_file | error}} から返す（ネットワークに出ない）。"""
    d = Path(fixture_dir)
    idx = json.loads((d / "responses.json").read_text(encoding="utf-8"))

    def fetch(url: str):
        r = idx.get(url)
        if r is None:
            return None, "fixture_missing"
        if r.get("error"):
            return None, str(r["error"])
        return (d / r["body_file"]).read_text(encoding="utf-8"), ""
    return fetch


def main(fetch=None, now: datetime | None = None, ledger="load", catalog_path: Path | None = None, state_path: Path = STATE,
         out_path: Path = OUT, history_path: Path = HISTORY, profit: bool = False, product_intervals: dict | None = None,
         min_interval_min: float = 30.0, sleep=None, monotonic=None, offline: bool = False) -> int:
    import yaml
    from src.market import publication_guard as pg
    from src.market import stock_history as sh
    from src.market import stock_probe_state as spst
    from src.tcg.models import now_jst
    real = fetch is None
    if real:
        from recheck_official import _fetch as fetch
    now = now or now_jst()
    ledger = pg.load_ledger() if ledger == "load" else ledger
    catalog = yaml.safe_load((catalog_path or ROOT / "config" / "retail_store_catalog.yaml").read_text(encoding="utf-8")) or {}
    history = sh.load(history_path)
    state, load_info = spst.load(state_path)

    def profit_fn(n, h):
        import product_acquisition_status as pas
        # 今回の履歴（最新の試行の結果つき）を使う。取得元の許可は、この処理の台帳で確かめる
        return [c for c in pas.build(n, extra_stock=list(h["entries"].values()), ledger=ledger).get("purchase_candidates") or []]

    res = run(catalog, fetch, now, ledger, state, history, min_interval_min=min_interval_min,
              profit_fn=profit_fn if profit else None, clock=now_jst if real else None, product_intervals=product_intervals,
              sleep=sleep, monotonic=monotonic, cache_get=(lambda u: None) if offline else None, load_info=load_info)
    new_state = res.pop("_state")
    for p in (state_path, out_path, history_path):
        Path(p).parent.mkdir(parents=True, exist_ok=True)
    spst.save(state_path, new_state)
    tmp = Path(out_path).with_name(Path(out_path).name + f".tmp{os.getpid()}")
    tmp.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, out_path)
    sh.save(history_path, history)
    load = res["state"]["load"]
    print(f"[stock_probe] 状態: {load['status']}{('（' + load['reason'] + '）') if load['reason'] else ''} / "
          f"{({k: len(v) for k, v in res['groups'].items() if v})} / 差 {len(res['events'])} 件 / 間隔で見送り {res['skipped_by_interval']} / "
          f"停止中で見送り {res['skipped_by_backoff']} / 保存許可の失効で外した行 {res['state']['pruned_unpermitted'] or 0}")
    return 0


def cli(argv=None) -> int:
    ap = argparse.ArgumentParser(description="価格・在庫の軽量監視（配信しない）")
    ap.add_argument("--profit", action="store_true")
    ap.add_argument("--state-dir", help="状態・履歴のディレクトリ（既定 .private/）")
    ap.add_argument("--out-dir", help="出力のディレクトリ（既定は --state-dir、無ければ .private/）")
    ap.add_argument("--product-interval", action="append", default=[], metavar="商品ID=分", help="商品ごとの再取得間隔（複数可）")
    ap.add_argument("--min-interval-min", type=float, default=30.0, help="店舗ごとの最短間隔（分）")
    ap.add_argument("--fixture-dir", help="オフライン再生（responses.json）。ネットワークに出ない")
    ap.add_argument("--now", help="現在時刻（ISO・時刻つき）。--fixture-dir のときだけ")
    ap.add_argument("--catalog", help="販売店カタログ。--fixture-dir のときだけ")
    ap.add_argument("--ledger-file", help="公開許可台帳。--fixture-dir のときだけ")
    ap.add_argument("--data-root", help="利益判定が読むデータ置き場。--fixture-dir のときだけ")
    a = ap.parse_args(argv)
    if not a.fixture_dir and (a.now or a.catalog or a.ledger_file or a.data_root):
        ap.error("--now / --catalog / --ledger-file / --data-root は --fixture-dir のときだけ使える（実取得では差し替えない）")
    iv = {}
    for s in a.product_interval:
        k, _, m = s.partition("=")
        try:
            iv[k] = float(m)
        except ValueError:
            ap.error(f"--product-interval は 商品ID=分 の形: {s}")
    sd = Path(a.state_dir) if a.state_dir else PRIVATE
    od = Path(a.out_dir) if a.out_dir else sd
    kw: dict = {}
    if a.fixture_dir:
        kw["fetch"] = fixture_fetch(Path(a.fixture_dir))
        kw["offline"] = True
        kw["sleep"] = lambda s: None                      # オフライン再生では待たない
        if a.now:
            now = datetime.fromisoformat(a.now)
            if now.tzinfo is None:
                ap.error("--now は時刻つき（タイムゾーンつき）で指定する")
            kw["now"] = now
        if a.catalog:
            kw["catalog_path"] = Path(a.catalog)
        if a.ledger_file:
            from src.market import publication_guard as pg
            kw["ledger"] = pg.load_ledger(Path(a.ledger_file))
        if a.data_root:
            import product_acquisition_status as pas
            pas.ROOT = Path(a.data_root)
    return main(state_path=sd / STATE_NAME, history_path=sd / HISTORY_NAME, out_path=od / OUT_NAME, profit=a.profit,
                product_intervals=iv, min_interval_min=a.min_interval_min, **kw)


if __name__ == "__main__":
    sys.exit(cli())
