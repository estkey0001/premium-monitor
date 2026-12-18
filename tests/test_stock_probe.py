# -*- coding: utf-8 -*-
from datetime import datetime, timedelta, timezone

from src.market import stock_probe as sp

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 16, 15, 0, tzinfo=JST)


def ent(state="IN_STOCK", ago_min=10, restocked_ago_min=None, price=100000):
    at = NOW - timedelta(minutes=ago_min)
    return {"key": "retail:p:s1", "state": state, "last_checked_at": at.isoformat(), "price": price,
            "restocked_at": (NOW - timedelta(minutes=restocked_ago_min)).isoformat() if restocked_ago_min is not None else ""}


def test_現在購入できる_有効期間内のIN_STOCKだけ():
    assert sp.buy_state(ent(ago_min=10), NOW)["kind"] == "buy_now"
    assert sp.buy_state(ent(ago_min=179), NOW)["kind"] == "buy_now"


def test_有効期間3時間を過ぎたら購入できるとは言わず_24時間以内は在庫確認済みとして区別する():
    s = sp.buy_state(ent(ago_min=181), NOW)
    assert s["kind"] == "seen_in_stock_24h" and s["valid_until"] < NOW.isoformat()          # 期限は過ぎている（延長しない）
    assert sp.buy_state(ent(ago_min=24 * 60 + 1), NOW)["kind"] == "unknown"


def test_在庫復活は_復活の確認が直近のときだけ():
    assert sp.buy_state(ent(ago_min=20, restocked_ago_min=20), NOW)["kind"] == "restocked"
    assert sp.buy_state(ent(ago_min=20, restocked_ago_min=600), NOW)["kind"] == "buy_now"      # 昔の復活は今回の復活ではない


def test_予約_抽選と在庫なしと不明を分ける():
    assert sp.buy_state(ent("RESERVATION", 60), NOW)["kind"] == "reservation"
    assert sp.buy_state(ent("OUT_OF_STOCK", 60), NOW)["kind"] == "out_of_stock"
    assert sp.buy_state(ent("UNKNOWN", 60), NOW)["kind"] == "unknown"


def test_未来_不正_日付だけの時刻は使わない():
    for bad in ((NOW + timedelta(hours=1)).isoformat(), "2026-12-16", "x", None):
        e = ent()
        e["last_checked_at"] = bad
        assert sp.buy_state(e, NOW)["kind"] == "unknown"


def test_前回との差_価格変化_復活_売り切れ_同じ確認は数えない():
    prev = {"k": {"state": "OUT_OF_STOCK", "price": 100000, "checked_at": "2026-12-16T10:00:00+09:00"}}
    cur = {"k": {"state": "IN_STOCK", "price": 98000, "checked_at": "2026-12-16T14:00:00+09:00"}}
    kinds = [e["kind"] for e in sp.diff(prev, cur)]
    assert kinds == ["restock", "price_change"]
    assert sp.diff(prev, prev) == [] and sp.diff({}, cur)[0]["kind"] == "new"
    same_time = {"k": {"state": "IN_STOCK", "price": 1, "checked_at": prev["k"]["checked_at"]}}
    assert sp.diff(prev, same_time) == []                                             # 新しい確認ではない
    gone = {"k": {"state": "OUT_OF_STOCK", "price": 98000, "checked_at": "2026-12-16T15:00:00+09:00"}}
    assert [e["kind"] for e in sp.diff(cur, gone)] == ["sold_out"]


def cand(price=100000, profit=28000):
    return {"product_id": "p", "net_profit": profit, "buy": {"source_url": "https://s1.example/p", "price": price, "channel": "s1"}}


def test_通知候補は重複させず_配信もしない():
    led = {}
    fresh, led = sp.dedupe(led, [cand()], NOW)
    assert len(fresh) == 1 and fresh[0]["notify"] is False and fresh[0]["delivered"] is False
    again, led = sp.dedupe(led, [cand()], NOW + timedelta(hours=1))
    assert again == []                                                                 # 同じ内容は出さない
    changed, led = sp.dedupe(led, [cand(price=95000)], NOW + timedelta(hours=1))
    assert len(changed) == 1                                                           # 価格が変われば別の候補
    later, _ = sp.dedupe(led, [cand()], NOW + timedelta(hours=13))
    assert len(later) == 1                                                             # 冷却期間を過ぎたら再び出せる


def test_最短間隔を実行をまたいで守る():
    att = {"s1": (NOW - timedelta(minutes=10)).isoformat()}
    assert sp.due(att, "s1", NOW) is False and sp.due(att, "s2", NOW) is True
    assert sp.due(att, "s1", NOW + timedelta(minutes=21)) is True


def test_連続失敗と遮断は取得をやめる_在庫なしや価格0にしない():
    calls = []

    def fetch(u):
        calls.append(u)
        return None, "http_403"
    g = sp.StopOnFailures(fetch, lambda u: "s1")
    assert g("https://s1.example/a") == (None, "http_403")
    assert g("https://s1.example/b") == (None, "stopped_after_failures") and len(calls) == 1     # 403 は即停止
    g2 = sp.StopOnFailures(lambda u: ("<html>", ""), lambda u: "s2")
    assert g2("https://s2.example/a")[0] == "<html>"


# ---- 軽量な確認の通し（ローカル。取得は合成ページ） ----
def test_軽量確認の通し_間隔_停止_復活_重複防止(tmp_path, monkeypatch):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    import stock_probe as probe
    from tests.test_purchase_pipeline import JAN, ledger, page
    from src.market import stock_history as sh
    cat = {"stores": {"s1": {"name": "s1", "parser": "parse_nikon_direct"}},
           "entries": [{"product_id": "p", "store_id": "s1", "url": "https://s1.example/p", "expected_model_number": "Z8", "expected_jan": JAN}]}
    st, hist = {}, sh.empty()
    calls = []
    r1 = probe.run(cat, lambda u: calls.append(u) or (page(stock="在庫なし"), ""), NOW, ledger("s1"), st, hist, clock=lambda: NOW)
    assert r1["groups"]["out_of_stock"] and len(calls) == 1
    # 5分後: 最短間隔内なので取りに行かない
    r2 = probe.run(cat, lambda u: calls.append(u) or (page(), ""), NOW + timedelta(minutes=5), ledger("s1"), r1["_state"], hist)
    assert len(calls) == 1 and r2["skipped_by_interval"] == ["s1"]
    # 40分後: 取得して在庫復活を検知。復活の確認は直近なので restocked かつ現在購入可
    t = NOW + timedelta(minutes=40)
    r3 = probe.run(cat, lambda u: calls.append(u) or (page(), ""), t, ledger("s1"), r2["_state"], hist, clock=lambda: t)
    assert [e["kind"] for e in r3["events"]] == ["restock"] and r3["groups"]["restocked"] and r3["groups"]["buy_now"]
    # 候補は重複させない（同じ内容は2回目に出ない）。配信はしない
    fn = lambda n, h: [cand()]       # noqa: E731
    r4 = probe.run(cat, lambda u: ("", ""), t + timedelta(minutes=40), ledger("s1"), r3["_state"], hist, profit_fn=fn)
    r5 = probe.run(cat, lambda u: ("", ""), t + timedelta(minutes=80), ledger("s1"), r4["_state"], hist, profit_fn=fn)
    assert len(r4["candidates"]) == 1 and r5["candidates"] == [] and r4["candidates_delivered"] is False


def test_許可の無い取得元は取らない_403なら停止して在庫なしにしない():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    import stock_probe as probe
    from tests.test_purchase_pipeline import JAN
    from src.market import stock_history as sh
    cat = {"stores": {"s1": {"name": "s1", "parser": "parse_nikon_direct"}},
           "entries": [{"product_id": "p", "store_id": "s1", "url": "https://s1.example/p", "expected_model_number": "Z8", "expected_jan": JAN}]}
    calls = []
    r = probe.run(cat, lambda u: calls.append(u) or ("", ""), NOW, {"schema": "publication_ledger/1", "sources": []}, {}, sh.empty())
    assert calls == [] and r["groups"]["out_of_stock"] == [] and r["status"] == {"p@s1": "fetch_not_permitted"}


def test_通し_販売価格_在庫_購入条件_買取照合_経費_利益_通知候補_重複防止(tmp_path):
    """取得 → 在庫履歴 → 購入側の適格性（在庫の有効期間・購入条件・識別）→ 買取価格との照合 → 経費 → 利益 → 候補 → 重複防止。
    取得時刻は実際の取得時刻（過去の在庫・価格を最新として扱わない）。候補は配信しない。"""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    import stock_probe as probe
    from tests.test_purchase_pipeline import DEFAULTS, JAN, ledger, page, registry
    from src.market import purchase_pipeline as pp
    from src.market import stock_history as sh
    cat = {"stores": {"s1": {"name": "s1", "parser": "parse_nikon_direct"}},
           "entries": [{"product_id": "p", "store_id": "s1", "url": "https://s1.example/p", "expected_model_number": "Z8", "expected_jan": JAN}]}
    sell_at = NOW - timedelta(hours=2)

    def profit_fn(n, h):
        from src.market import retail_observations as ro
        rows = list(h["entries"].values())
        sell = {"product_id": "p", "price": 130000, "source_name": "買取A", "observed_at": sell_at.isoformat(), "condition": "new_unopened",
                "item_url": "https://a.example/i", "source_url": "https://a.example/i"}
        res = pp.evaluate_product(product_id="p", target={"model_number": "", "jan": JAN}, stock_rows=rows, sell_row=sell, sell_fresh=True,
                                  availability="", retail_ended=False, closed_domains=set(), registry=registry("s1"), now=n, hours=24,
                                  ship_fn=lambda pid, url, price: {"fee": 0, "source": "test_free"}, defaults=DEFAULTS)
        c = pp.candidate(res, "p")
        return [c] if c else []

    st, hist = {}, sh.empty()
    r1 = probe.run(cat, lambda u: (page(price=100000), ""), NOW, ledger("s1"), st, hist, profit_fn=profit_fn, clock=lambda: NOW)
    assert len(r1["candidates"]) == 1 and r1["candidates"][0]["net_profit"] == 130000 - 100000 - 1800
    assert r1["candidates"][0]["notify"] is False and r1["candidates_delivered"] is False
    e = hist["entries"]["retail:p:s1"]
    assert e["last_checked_at"].startswith(NOW.isoformat()[:16]) and e["price"] == 100000     # 実際の取得時刻
    # 40分後に取りに行かず（間隔内の取得は30分）同じ候補は重複させない。3時間後は在庫の有効期間を過ぎ、購入候補は消える
    r2 = probe.run(cat, lambda u: (page(price=100000), ""), NOW + timedelta(minutes=40), ledger("s1"), r1["_state"], hist,
                   profit_fn=profit_fn, clock=lambda: NOW + timedelta(minutes=40))
    assert r2["candidates"] == []
    late = NOW + timedelta(hours=4)
    r3 = probe.run(cat, lambda u: (None, "site_blocked"), late, ledger("s1"), r2["_state"], hist, profit_fn=profit_fn)
    assert r3["candidates"] == [] and not r3["groups"]["buy_now"] and not r3["groups"]["seen_in_stock_24h"]   # 取得に失敗しても古い在庫を最新にしない
    assert r3["groups"]["unknown"][0]["failure_reason"] == "site_blocked" and r3["groups"]["unknown"][0]["last_known_state"] == "IN_STOCK"   # 最新の試行が失敗: 失敗の理由を持つ unknown




def test_取得の優先順位_利益候補は短い間隔_通常は長い間隔_休止は取らない_最短間隔を下回らない():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    import stock_probe as probe
    from tests.test_purchase_pipeline import JAN, ledger, page
    from src.market import stock_history as sh
    from src.market import watch_priority as wp
    cat = {"stores": {"s1": {"name": "s1", "parser": "parse_nikon_direct"}},
           "entries": [{"product_id": pid, "store_id": "s1", "url": f"https://s1.example/{pid}", "expected_model_number": "Z8", "expected_jan": JAN}
                       for pid in ("hot", "norm", "off")]}
    iv = {"hot": 90.0, "norm": 360.0, "off": None}
    calls = []
    r1 = probe.run(cat, lambda u: calls.append(u) or (page(), ""), NOW, ledger("s1"), {}, sh.empty(), product_intervals=iv, clock=lambda: NOW)
    assert sorted(u.rsplit("/", 1)[1] for u in calls) == ["hot", "norm"]            # 休止（None）は取らない
    calls.clear()
    probe.run(cat, lambda u: calls.append(u) or (page(), ""), NOW + timedelta(minutes=60), ledger("s1"), r1["_state"], sh.empty(), product_intervals=iv)
    assert calls == []                                                                # 60分後: どれも間隔内
    r3 = probe.run(cat, lambda u: calls.append(u) or (page(), ""), NOW + timedelta(minutes=100), ledger("s1"), r1["_state"], sh.empty(), product_intervals=iv, clock=lambda: NOW)
    assert [u.rsplit("/", 1)[1] for u in calls] == ["hot"]                            # 100分後: 90分間隔の利益候補だけ（norm は360分）
    assert all((v is None or v >= wp.MIN_INTERVAL_MIN) for v in wp.intervals([{"product_id": "x", "status": "参考", "net_estimated": 9000}]).values())


def test_優先区分():
    from src.market import watch_priority as wp
    R = lambda **k: {"product_id": "p", **k}  # noqa: E731
    assert wp.classify(R(status="実行可能A", net_estimated=12000, purchasable_now=True)) == wp.PROFIT
    assert wp.classify(R(status="監視", net_estimated=16200, availability="LOTTERY_OPEN")) == wp.LOTTERY
    assert wp.classify(R(status="監視", net_estimated=8000, purchasable_now=False)) == wp.RESTOCK
    assert wp.classify(R(status="除外", net_estimated=-3600)) == wp.PAUSED                      # 赤字は取らない
    assert wp.classify(R(status="除外", net_estimated=None)) == wp.NORMAL                        # 買取が古いだけなら通常の頻度
    assert wp.classify(R(status="除外", net_estimated=20000, resale_sourcing="NG")) == wp.PAUSED  # 転売仕入れ不可の経路
    assert wp.classify(R(status="参考", net_estimated=6000)) == wp.PROFIT
    assert wp.classify(R(status="参考", net_estimated=100)) == wp.NORMAL
    plan = wp.plan([R(product_id="a", status="参考", net_estimated=100), R(product_id="b", status="実行可能S", net_estimated=40000, purchasable_now=True)])
    assert [x["product_id"] for x in plan] == ["b", "a"]
