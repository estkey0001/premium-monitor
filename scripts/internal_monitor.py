#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""内部監視（非公開）: 逆引き（reverse_lookup_existing）→ 取得の優先順位（watch_priority）→ 軽量確認（stock_probe）→ 通知候補。

1. 既存データで商品ごとに買取と公式価格を日付ごとに照合し、見積利益・仕入れ上限・区分を出す
2. 区分から商品ごとの取得間隔を決める（利益候補は短く、通常は長く、赤字・転売不可は取らない。polite の最短間隔 30 分を下回らない）
3. 販売店の価格・在庫を確認する（承認済みの取得元だけ。台帳が空なら何も取得しない）
4. 非公開の通知候補を作る（配信しない。cron・常駐には接続しない）
出力は `.private/internal_monitor.json` と、状態・履歴（`.private/stock_probe_state.json` ほか。保存許可のある取得元の行だけ）。公開リポジトリに入れない。

処理の順序（毎回この順）:
  ① 監視優先順位（前回の状態と逆引きから商品ごとの間隔）→ ② 軽量取得 → ③ 最新の価格・在庫・購入条件 → ④ 最新の取得失敗の反映
  → ⑤ 買取の鮮度・条件 → ⑥ 最新の結果で利益を再計算 → ⑦ 実行可能を再評価（在庫切れ・取得失敗・期限切れは外す）
  → ⑧ 通知候補を再生成 → ⑨ 重複を除く → ⑩ 次回の状態を保存。
通知候補は「生成した」記録だけを残す（配信はしない。配信した記録は作らない）。前回の利益候補を、再確認なしに引き継がない。

  python scripts/internal_monitor.py            # 取得を伴う（台帳で許可された取得元だけ）
  python scripts/internal_monitor.py --plan     # 計画だけ（取得しない）
  python scripts/internal_monitor.py --fixture-dir DIR [--state-dir DIR] [--now ISO] [--catalog F] [--ledger-file F] [--data-root DIR]   # オフライン再生
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
PRIVATE = ROOT / ".private"
OUT = PRIVATE / "internal_monitor.json"


EXEC_KEYS = ("product_id", "name", "status", "current_buyback", "actual_buy_price", "net_estimated", "limits", "best_source", "independent_sources_fresh", "buy_channel", "buy_url")


def _norm(v) -> str:
    return "".join(str(v or "").lower().split())


def _sku_mismatch(e: dict) -> str:
    """確認した行の、期待した型番・JAN・容量・色と、観測した値の食い違い（両方あって違うときだけ）。食い違いの項目名（空なら食い違いなし）。"""
    for k in ("model_number", "jan", "capacity", "color"):
        x, o = _norm(e.get(f"expected_{k}")), _norm(e.get(f"observed_{k}"))
        if x and o and x != o:
            return k
    return ""


def _route_rows(r: dict, view: dict) -> tuple:
    """(この商品を確認した行の全部, 実行可能の購入経路（販売店 ID）と一致する行)。商品 ID だけの一致で、別の店の在庫を使わない。"""
    rows = [e for e in (view or {}).get("entries", {}).values() if e.get("product_id") == r["product_id"]]
    ch = _norm(r.get("buy_channel"))
    mine = [e for e in rows if ch and _norm(e.get("store_id")) == ch]
    return rows, mine


def _covered_ok(r: dict, view: dict, now: datetime):
    """その実行可能な購入経路について、今回の軽量確認の結果（最新の試行の結果つき）を照合する。(確認した行があるか, 今も購入できるか, 取り下げの理由)。
    照合: 商品 ID・販売店 ID（購入経路）・型番・JAN・容量・色・購入条件（会員限定）・最新の価格・最新の在庫観測。"""
    import src.market.stock_probe as sp
    rows, mine = _route_rows(r, view)
    if not rows:
        return False, True, ""                              # 軽量確認の対象外。購入側の集計（鮮度つき）をそのまま使う
    if not mine:
        return True, False, "route_not_verified_by_probe"    # 商品は確認したが、この購入経路（販売店）は確認していない: 別店の在庫で維持しない
    reasons = []
    for e in mine:
        if e.get("latest_attempt_ok") is False:
            reasons.append("latest_attempt_failed")        # 最新の取得が失敗（旧観測の在庫ありを使わない）
        elif _sku_mismatch(e):
            reasons.append("sku_mismatch:" + _sku_mismatch(e))
        elif e.get("membership_required") is True:
            reasons.append("membership_required")
        elif sp.buy_state(e, now)["kind"] not in ("buy_now", "restocked"):
            reasons.append("not_buyable_now")                # 売り切れ・不明・有効期間切れ
        elif isinstance(e.get("price"), int) and isinstance(r.get("actual_buy_price"), int) and e["price"] != r["actual_buy_price"]:
            reasons.append("price_changed")                  # 最新の価格が、利益の計算に使った価格と違う
        else:
            return True, True, ""
    return True, False, reasons[0] if reasons else "not_buyable_now"


def _executable(recs: list, view: dict | None, now: datetime) -> tuple[list, list]:
    """(実行可能, 取り下げた理由つきの記録)。軽量確認で確認した商品は、その購入経路（販売店）の最新の結果で今も購入できるときだけ残す。"""
    keep, dropped = [], []
    for r in recs:
        if not r["status"].startswith("実行可能"):
            continue
        covered, ok, why = _covered_ok(r, view or {}, now)
        if covered and not ok:
            dropped.append({"product_id": r["product_id"], "reason": why or "latest_probe_not_buyable"})
            continue
        keep.append({**{k: r[k] for k in EXEC_KEYS}, "uses_unstorable": bool(r.get("uses_unstorable"))})
    return keep, dropped


PRICE_FIELDS = ("current_buyback", "actual_buy_price", "net_estimated", "limits", "best_source", "buy_url", "net_profit", "buy")


def persistable(res: dict) -> dict:
    """保存する出力。内部利用だけ許可（保存は不許可）の取得元を使った商品は、実行可能かどうかに関係なく、価格・利益などの派生値を外す。
    計画と集計の旗は、保存を許可された入力だけから再生成した結果（res["storage_view"]）に置き換える（項目を消すだけでは、平均・最高値・件数・優先順位への影響が残るため）。"""
    import copy
    out = copy.deepcopy(res)
    view = out.pop("storage_view", None)
    bad = set(out.pop("unstorable_ids", []) or []) | {e["product_id"] for e in out.get("executable", []) if e.get("uses_unstorable")}
    redact = lambda e: ({k: v for k, v in e.items() if k not in PRICE_FIELDS} | {"redacted": "保存許可なし"}) if e.get("product_id") in bad else e      # noqa: E731
    for key in ("executable", "notification_candidates", "dropped_executable"):
        out[key] = [redact(e) for e in out.get(key, [])]
    if view is not None:
        out["plan"], out["flags"] = view["plan"], view["flags"]
    elif bad:                                                                   # 再生成できない呼び出し（旧形式）は、安全側に倒して派生値を保存しない
        out["plan"] = [{k: v for k, v in e.items() if k != "net_estimated"} for e in out.get("plan", [])]
        out.pop("flags", None)
    out["unstorable_redacted"] = sorted(bad)
    return out


def _as_candidate(e: dict) -> dict:
    return {"product_id": e["product_id"], "name": e["name"], "net_profit": e["net_estimated"], "uses_unstorable": bool(e.get("uses_unstorable")),
            "buy": {"price": e["actual_buy_price"], "source_url": e.get("buy_url") or "", "channel": e.get("buy_channel") or ""}, "kind": "executable"}


def run(now: datetime, *, acquisition_rows: list, fetch=None, catalog: dict | None = None, ledger="load", state: dict | None = None,
        history: dict | None = None, plan_only: bool = False, root: Path = ROOT, clock=None, market_candidates: dict | None = None,
        acquire=None, sleep=None, offline: bool = False, load_info: dict | None = None, storage_rows: list | None = None) -> dict:
    """acquire(now, entries, ledger) -> 購入側の行（最新の軽量確認の結果を反映した集計）。None のときは渡された acquisition_rows を使う。"""
    import reverse_lookup_existing as rle
    import stock_probe as probe
    from src.market import publication_guard as pg
    from src.market import stock_history as sh
    from src.market import stock_probe as sp
    from src.market import watch_priority as wp
    ledger = pg.load_ledger() if ledger == "load" else ledger
    analysis = rle.run(root, now, acquisition_rows, ledger=ledger, storage_rows=storage_rows)                       # ① 前回までの状態で優先順位を決める
    recs = analysis["products"]
    iv = wp.intervals(recs)
    sview = analysis["storage_view"]                                                         # 保存する出力の元: 保存を許可された入力（購入側の観測も）だけから作り直した結果
    out = {"generated_at": now.isoformat(timespec="seconds"), "data_kind": "real_existing_data", "flags": analysis["flags"],
           "plan": wp.plan(recs), "notification_candidates": [], "notify": False, "delivered": False, "dropped_executable": [],
           "storage_view": {"plan": wp.plan(sview["products"]), "flags": sview["flags"]},
           "unstorable_ids": sorted(r["product_id"] for r in recs if r.get("uses_unstorable"))}
    if market_candidates:                                       # 前回保存した候補は、今の許可で作り直してから使う（失効した取得元の価格・派生値を出力に残さない）
        from src.market import product_discovery as pdisc
        market_candidates, _info = pdisc.sanitize_saved(market_candidates, {}, None, storable=lambda sid: bool(pg.can_store(ledger, sid, now)),
                                                        allowed=lambda sid: bool(pg.can_use_internally(ledger, sid, now)))
    mc = (market_candidates or {}).get("candidates") or []
    out["market_candidates"] = [{k: c.get(k) for k in ("name", "status", "status_reason", "best_buyback", "net_estimated", "independent_sources")} for c in mc]
    # 新しく発見した商品（商品マスター未登録）の監視計画: 状態から取得の区分と間隔を決める。購入側の店舗はまだ無いので、価格・在庫の確認は
    # 人が商品を登録して販売店を足してから（それまでは逆引きの結果と通知候補だけ）。実行可能は、購入できる在庫の確認まで届いたものだけ。
    mkt_cls = {"実行可能S": wp.PROFIT, "実行可能A": wp.PROFIT, "実行可能B": wp.PROFIT, "監視候補": wp.RESTOCK, "調査候補": wp.NORMAL, "参考": wp.NORMAL}
    out["market_plan"] = [{"name": c.get("name"), "status": c.get("status"), "class": mkt_cls.get(c.get("status"), wp.PAUSED),
                           "interval_min": wp.INTERVAL_MIN[mkt_cls.get(c.get("status"), wp.PAUSED)], "registered_in_master": bool(c.get("registered_in_master")),
                           "stage": "plan_only_until_registered"} for c in mc]
    discovered = [{"kind": "new_candidate", "name": c["name"], "net_estimated": c.get("net_estimated"), "notify": False, "delivered": False,
                   "registration": "正式登録待ち（商品マスター未登録。人が確認して登録するまで、購入側の監視・実行可能にはならない）"}
                  for c in mc if c.get("status") == "監視候補"]
    sent = (state or {}).get("candidates_generated") or {}
    sigs = lambda e: f"market|{e['name']}|{e.get('net_estimated')}"          # noqa: E731
    if not plan_only and state is not None:                                    # 重複除外: 同じ内容は 12 時間は再び生成しない。生成した記録だけ残す（配信はしない）
        import src.market.stock_probe as _sp
        fresh_d = []
        for e in discovered:
            last = _sp._dt((sent.get(sigs(e)) or {}).get("generated_at") if isinstance(sent.get(sigs(e)), dict) else sent.get(sigs(e)))
            if last is None or now - last >= timedelta(hours=_sp.DEDUPE_COOLDOWN_H):
                fresh_d.append(e)
                sent[sigs(e)] = {"generated_at": now.isoformat(timespec="seconds"), "store_id": ""}
        discovered = fresh_d
        state["candidates_generated"] = sent
    if plan_only or fetch is None or not catalog:
        out["executable"], out["dropped_executable"] = _executable(recs, None, now)                  # 軽量確認なし: 購入側の集計の鮮度だけで判定
        out["probe"] = None
        out["notification_candidates"] = discovered
        return out

    def profit_fn(n, h):
        # ③〜⑦: 最新の取得結果（失敗を含む）で購入側の集計を作り直し、利益を再計算して、今も購入できる実行可能だけを候補にする
        rows = acquire(n, list(h["entries"].values()), ledger) if acquire else acquisition_rows
        fresh_recs = rle.run(root, n, rows, ledger=ledger)["products"]
        ex, dropped = _executable(fresh_recs, h, n)
        out["dropped_executable"] = dropped
        out["_recs_after"] = fresh_recs
        out["_exec_after"] = ex
        return [_as_candidate(e) for e in ex]

    hist = history if history is not None else sh.empty()
    res = probe.run(catalog, fetch, now, ledger, state or {}, hist, product_intervals=iv, clock=clock, profit_fn=profit_fn, sleep=sleep,
                    cache_get=(lambda u: None) if offline else None, load_info=load_info)              # ② 軽量取得 ④ 失敗の反映 ⑨ 重複除外
    out["probe"] = {k: res[k] for k in ("status", "skipped_by_interval", "skipped_by_backoff", "skipped_products", "stopped_sources", "groups", "events", "state")}
    out["executable"] = out.pop("_exec_after", [])
    out.pop("_recs_after", None)
    fresh_keys = {(c["product_id"], (c.get("buy") or {}).get("source_url") or "", (c.get("buy") or {}).get("price"), c["net_profit"]) for c in res["candidates"]}   # 商品・購入先・購入価格・利益                     # ⑧ 通知候補（⑨ で重複を除いた新規）
    out["executable_unchanged_suppressed"] = [e["product_id"] for e in out["executable"] if (e["product_id"], e.get("buy_url") or "", e.get("actual_buy_price"), e["net_estimated"]) not in fresh_keys]
    out["notification_candidates"] = discovered + [{"kind": "executable", **e, "notify": False, "delivered": False}
                                                   for e in out["executable"] if (e["product_id"], e.get("buy_url") or "", e.get("actual_buy_price"), e["net_estimated"]) in fresh_keys] + \
        [{"kind": "restock", **e, "notify": False, "delivered": False} for e in res["events"] if e.get("kind") == "restock"]
    out["_state"] = res["_state"]
    out["_history"] = hist
    return out


def _load_market_candidates(d: Path) -> dict | None:
    """新商品の候補の入力（2 つの出力を 1 つにまとめる）。market_pipeline.json（discover_market。許可・商品照合・状態・組み合わせの安全な判定）と、
    product_candidates_market.json（discover_products。承認された取得元の発見）。同じ名前は market_pipeline 側を優先する（古い経路の判定で迂回させない）。"""
    cands: dict = {}
    for fname in ("product_candidates_market.json", "market_pipeline.json"):          # 後から読む market_pipeline が上書きする
        try:
            data = json.loads((d / fname).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for c in data.get("candidates") or []:
            if isinstance(c, dict) and c.get("name"):
                cands[c["name"]] = {**c, "origin": fname}
    return {"candidates": list(cands.values())} if cands else None


def main(argv=None, *, fetch=None, now=None, ledger="load", root: Path = ROOT) -> int:
    import argparse
    import yaml
    from src.market import stock_history as sh
    from src.market import stock_probe_state as spst
    from src.tcg.models import now_jst
    import product_acquisition_status as pas
    import stock_probe as probe
    ap = argparse.ArgumentParser(description="内部監視（配信しない・購入しない）")
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--state-dir", help="状態・履歴・出力のディレクトリ（既定 .private/）")
    ap.add_argument("--fixture-dir", help="オフライン再生（responses.json）。ネットワークに出ない")
    ap.add_argument("--now"), ap.add_argument("--catalog"), ap.add_argument("--ledger-file"), ap.add_argument("--data-root")
    a = ap.parse_args(sys.argv[1:] if argv is None else list(argv))
    if not a.fixture_dir and (a.now or a.catalog or a.ledger_file or a.data_root):
        ap.error("--now / --catalog / --ledger-file / --data-root は --fixture-dir のときだけ使える（実取得では差し替えない）")
    from src.market import publication_guard as pg
    sd = Path(a.state_dir) if a.state_dir else PRIVATE
    now = now or now_jst()
    sleep = None
    offline = False
    if a.fixture_dir:
        fetch = probe.fixture_fetch(Path(a.fixture_dir))
        offline, sleep = True, (lambda s: None)
        if a.now:
            now = datetime.fromisoformat(a.now)
            if now.tzinfo is None:
                ap.error("--now は時刻つき（タイムゾーンつき）で指定する")
        if a.ledger_file:
            ledger = pg.load_ledger(Path(a.ledger_file))
        if a.data_root:
            root = Path(a.data_root)
            pas.ROOT = root
    elif fetch is None and not a.plan:
        from recheck_official import _fetch as fetch  # type: ignore
    if a.plan:
        fetch = None
    ledger = pg.load_ledger() if ledger == "load" else ledger
    cat_path = Path(a.catalog) if a.catalog else root / "config" / "retail_store_catalog.yaml"
    catalog = yaml.safe_load(cat_path.read_text(encoding="utf-8")) or {}
    mkt = _load_market_candidates(sd / "discovery")
    state_path, hist_path = sd / "stock_probe_state.json", sd / "stock_history.json"
    try:
        lock = spst.exclusive(sd / ".internal_monitor.lock")       # 読む→判定→保存の全体を 1 プロセスだけが行う（別プロセスの更新を上書きしない）
        lock.__enter__()
    except spst.LockBusy as e:
        print(f"[internal_monitor] 別のプロセスが実行中のため何もしない（{e}）。状態は変更していない")
        return 0
    try:
        state, load_info = spst.load(state_path)                      # 前回の状態（失効・破損は安全に初期化して理由を出す）
        history = sh.load(hist_path)

        def acquire(n, entries, led):
            return pas.build(n, extra_stock=entries, ledger=led)["rows"]

        res = run(now, acquisition_rows=pas.build(now, ledger=ledger)["rows"], storage_rows=pas.build(now, ledger=ledger, storage_only=True)["rows"], market_candidates=mkt, fetch=fetch, catalog=catalog, ledger=ledger,
                  state=state, history=history, plan_only=a.plan, root=root, clock=now_jst if (fetch and not a.fixture_dir) else None,
                  acquire=acquire, sleep=sleep, offline=offline, load_info=load_info)
        new_state, new_hist = res.pop("_state", None), res.pop("_history", None)
        if new_state is None and not a.plan:                          # 取得しなかった実行でも、通知候補を生成した記録（重複除外）は次回へ残す
            new_state, new_hist = state, history
        if new_state is not None:                                      # ⑩ 次回の状態を保存（取得しない --plan では前回の状態を書き換えない）
            spst.save(state_path, new_state)
            sh.save(hist_path, new_hist)
        out = sd / "internal_monitor.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        spst.atomic_write(out, json.dumps(persistable(res), ensure_ascii=False, indent=1))
    finally:
        lock.__exit__(None, None, None)
    pr = persistable(res)                                                                              # 標準出力も、保存する出力と同じ方針（価格・利益額は出さず、件数だけ）
    print(f"[internal_monitor] 計画 {len(pr['plan'])} 件 / 実行可能 {len(pr['executable'])} 件 / 通知候補 {len(pr['notification_candidates'])} 件（配信しない） / 取り下げ {len(pr['dropped_executable'])} 件")
    return 0


if __name__ == "__main__":
    sys.exit(main())
