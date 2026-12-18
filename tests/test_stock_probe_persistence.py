# -*- coding: utf-8 -*-
"""価格・在庫の軽量監視（scripts/stock_probe.py）の状態の永続化・保存許可の失効・間隔・取得失敗の反映・複数プロセスの回帰テスト。
ネットワークに出ない（合成のページ・--fixture-dir のオフライン再生）。実際に sleep しない。"""
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))

import product_acquisition_status as pas  # noqa: E402
import stock_probe as probe  # noqa: E402
from src.market import stock_history as sh  # noqa: E402
from src.market import stock_probe as sp  # noqa: E402
from tests.test_purchase_pipeline import JAN, ledger, page, registry  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=JST)
SCRIPT = ROOT / "scripts" / "stock_probe.py"


def mins(m):
    return NOW + timedelta(minutes=m)


def catalog(*stores, products=("p",)):
    return {"stores": {s: {"name": s, "parser": "parse_nikon_direct"} for s in stores},
            "entries": [{"product_id": p, "store_id": s, "url": f"https://{s}.example/{p}", "expected_model_number": "Z8",
                         "expected_jan": JAN} for s in stores for p in products]}


def make_data_root(tmp_path, stores=("s1",), sell_price=130000, member=False, approved=True, pid="p"):
    """利益判定（product_acquisition_status.build）が読む合成のデータ置き場。"""
    root = tmp_path / "dataroot"
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "exports" / "normalized_price_observations").mkdir(parents=True, exist_ok=True)
    (root / "data").mkdir(parents=True, exist_ok=True)
    (root / "config" / "products.yaml").write_text(yaml.safe_dump({"products": [
        {"id": pid, "name": "テストカメラ", "model_number": "", "jan_code": JAN, "genre": "camera", "category": "camera",
         "retail_price": 100000}]}, allow_unicode=True), encoding="utf-8")
    sell = {"product_id": pid, "price_role": "sell", "canonical_price_type": "BUYBACK_CASH", "price_type": "BUYBACK_CASH",
            "price": sell_price, "is_exact_product_match": True, "is_fresh": True, "condition": "new_unopened",
            "source_name": "買取A", "item_url": "https://a.example/i", "source_url": "https://a.example/i",
            "observed_at": (NOW - timedelta(hours=1)).isoformat()}
    (root / "exports" / "normalized_price_observations" / "latest.json").write_text(
        json.dumps({"generated_at": NOW.isoformat(), "observations": [sell]}), encoding="utf-8")
    reg = registry(*stores)
    for e in reg.values():
        e["membership_required"] = member
        e["status"] = "approved" if approved else "revoked"
        e["scope"] = {"product_ids": [pid]}
    (root / "data" / "purchase_channel_conditions.json").write_text(json.dumps({"channels": list(reg.values())}), encoding="utf-8")
    return root


class Env:
    """1つの監視環境（状態・履歴・出力のディレクトリ）。main を何度も呼ぶ（呼ぶたびに状態をファイルから読み直す = 別プロセスと同じ）。"""

    def __init__(self, tmp_path, monkeypatch, stores=("s1",), products=("p",), **root_kw):
        self.dir = tmp_path / "state"
        self.stores, self.products = stores, products
        self.root = make_data_root(tmp_path, stores, **root_kw)
        self.cat = tmp_path / "catalog.yaml"
        self.cat.write_text(yaml.safe_dump(catalog(*stores, products=products)), encoding="utf-8")
        monkeypatch.setattr(pas, "ROOT", self.root)
        monkeypatch.setattr("src.market.official_shipping.purchase_shipping", lambda *a, **k: {"fee": 0, "source": "test_free"})

    def go(self, now, pages, led=None, profit=True, **kw):
        """pages: {store: html | (None, 理由)}。戻り値は出力 JSON。"""
        def fetch(u):
            v = pages[u.split("//")[1].split(".")[0]]
            return v if isinstance(v, tuple) else (v, "")
        kw.setdefault("sleep", lambda s: None)                                          # 実際には待たない
        rc = probe.main(fetch=fetch, now=now, ledger=led or ledger(*self.stores), catalog_path=self.cat,
                        state_path=self.dir / "stock_probe_state.json", out_path=self.dir / "stock_probe.json",
                        history_path=self.dir / "stock_history_probe.json", profit=profit, **kw)
        assert rc == 0
        return json.loads((self.dir / "stock_probe.json").read_text(encoding="utf-8"))

    def state(self):
        return json.loads((self.dir / "stock_probe_state.json").read_text(encoding="utf-8"))

    def history(self):
        return json.loads((self.dir / "stock_history_probe.json").read_text(encoding="utf-8"))


@pytest.fixture
def env(tmp_path, monkeypatch):
    return Env(tmp_path, monkeypatch)


def keys(group):
    return sorted(r["key"] for r in group)


# ---------------------------------------------------------------- 状態ファイル
def test_状態にschemaとバージョンを持ち_配信履歴は常に空_生成履歴と区別する(env):
    out = env.go(NOW, {"s1": page()})
    st = env.state()
    assert st["schema"] == "stock_probe_state" and st["version"] == 2
    for k in ("stores", "products", "snapshot", "price_history", "stock_history", "restock_history", "candidates_generated",
              "candidates_delivered"):
        assert k in st
    assert st["candidates_delivered"] == {} and len(st["candidates_generated"]) == 1          # 生成した記録だけ。配信した記録ではない
    assert "notified" not in st and out["candidates_delivered"] is False
    assert all(c["delivered"] is False and c["notify"] is False and c["generated"] is True for c in out["candidates"])
    s = st["stores"]["s1"]
    assert s["last_attempt_at"] and s["consecutive_failures"] == 0 and s["next_allowed_at"] == ""
    p = st["products"]["retail:p:s1"]
    assert p["last_fetched_at"] and p["last_attempt_ok"] is True


@pytest.mark.parametrize("content,reason", [("{not json", "unreadable_or_corrupt_json"),
                                            (json.dumps({"schema": "stock_probe_state", "version": 99}), "unsupported_version:99"),
                                            (json.dumps({"attempts": {"s1": "2026-12-16T11:59:00+09:00"}, "notified": {}}), "unknown_or_legacy_schema"),
                                            (json.dumps({"schema": "stock_probe_state", "version": 2, "stores": []}), "malformed_field:stores")])
def test_壊れた_未知バージョンの状態は安全に初期化し_理由を出力に出す(env, content, reason):
    env.dir.mkdir(parents=True)
    (env.dir / "stock_probe_state.json").write_text(content, encoding="utf-8")
    out = env.go(NOW, {"s1": page()}, profit=False)
    assert out["state"]["load"] == {"status": "reset", "reason": reason}
    assert out["groups"]["buy_now"]                                      # 初期化されて通常どおり動く（前回の状態は使わない）
    assert env.state()["version"] == 2


def test_状態がまだ無いときは新規として出力に出す(env):
    out = env.go(NOW, {"s1": page()}, profit=False)
    assert out["state"]["load"]["status"] == "new"
    assert env.go(mins(40), {"s1": page()}, profit=False)["state"]["load"]["status"] == "loaded"


# ---------------------------------------------------------------- 間隔（店舗×商品。時計を注入。実際に sleep しない）
def test_同一店舗の複数商品は店舗の最短間隔を空け_別店舗は待たない(monkeypatch):
    import time
    monkeypatch.setattr(time, "sleep", lambda s: (_ for _ in ()).throw(AssertionError("実際に sleep した")))
    t = [1000.0]
    slept = []

    def sleep(s):
        slept.append(s)
        t[0] += s
    cat = catalog("s1", "s2", products=("p1", "p2"))
    r = probe.run(cat, lambda u: (page(), ""), NOW, ledger("s1", "s2"), {}, sh.empty(), clock=lambda: NOW,
                  sleep=sleep, monotonic=lambda: t[0])
    from src.collectors import polite
    assert len(slept) == 2 and all(s >= polite.MIN_INTERVAL_SEC - 1e-6 for s in slept)      # s1 の2件目・s2 の2件目だけ。店舗をまたぐ待ちは無い
    assert sorted(w[0] for w in r["waits"]) == ["s1.example", "s2.example"]


def test_店舗間隔と商品間隔の両方を守る(monkeypatch):
    t = [0.0]
    fetched = []
    cat = catalog("s1", products=("p1", "p2"))

    def fetch(u):
        fetched.append(u)
        return page(), ""
    r1 = probe.run(cat, fetch, NOW, ledger("s1"), {}, sh.empty(), clock=lambda: NOW, sleep=lambda s: None, monotonic=lambda: t[0],
                   product_intervals={"p1": 120})
    assert len(fetched) == 2
    h = sh.empty()
    # 20分後: 店舗の最短間隔（30分）内なので、どちらも取らない
    r2 = probe.run(cat, fetch, mins(20), ledger("s1"), r1["_state"], h, product_intervals={"p1": 120}, sleep=lambda s: None,
                   monotonic=lambda: t[0])
    assert len(fetched) == 2 and r2["skipped_by_interval"] == ["s1"]
    # 45分後: 店舗の間隔は満たす。p1 は商品間隔（120分）が未達なので見送り、p2 だけ取る
    r3 = probe.run(cat, fetch, mins(45), ledger("s1"), r2["_state"], h, product_intervals={"p1": 120}, clock=lambda: mins(45),
                   sleep=lambda s: None, monotonic=lambda: t[0])
    assert fetched[2:] == ["https://s1.example/p2"] and r3["skipped_products"] == ["retail:p1:s1"]
    # 125分後: 両方満たす
    r4 = probe.run(cat, fetch, mins(125), ledger("s1"), r3["_state"], h, product_intervals={"p1": 120}, clock=lambda: mins(125),
                   sleep=lambda s: None, monotonic=lambda: t[0])
    assert sorted(fetched[3:]) == ["https://s1.example/p1", "https://s1.example/p2"] and r4["skipped_products"] == []


# ---------------------------------------------------------------- 取得失敗の反映
@pytest.mark.parametrize("reason", ["http_403", "rate_limited_429", "service_unavailable", "timeout", "robots_disallowed"])
def test_取得失敗は前回のIN_STOCKを現在購入可能のまま残さず_unknownで理由を持ち_在庫切れ_価格0にしない(env, reason):
    r1 = env.go(NOW, {"s1": page(price=100000)})
    assert keys(r1["groups"]["buy_now"]) == ["retail:p:s1"] and len(r1["current_candidates"]) == 1
    r2 = env.go(mins(40), {"s1": (None, reason)})
    assert r2["groups"]["buy_now"] == [] and r2["groups"]["out_of_stock"] == []
    (u,) = r2["groups"]["unknown"]
    assert u["key"] == "retail:p:s1" and u["failure_reason"] == reason and u["price"] is None and u["last_known_state"] == "IN_STOCK"
    assert r2["current_candidates"] == [] and r2["candidates"] == []                    # 過去の利益候補が実行可能として残らない
    assert [e for e in r2["events"] if e["kind"] in ("sold_out", "price_change")] == []   # 失敗は在庫切れ・価格変化ではない
    assert env.state()["products"]["retail:p:s1"]["last_attempt_ok"] is False


def test_解析失敗_商品の食い違い_も失敗として扱い_購入可能にしない(env):
    env.go(NOW, {"s1": page()})
    r = env.go(mins(40), {"s1": page(jan="4900000000000")})                              # 別商品のページ（識別できない）
    assert r["groups"]["buy_now"] == [] and r["current_candidates"] == []
    assert r["groups"]["unknown"] and env.state()["products"]["retail:p:s1"]["last_attempt_ok"] is False


def test_失敗の後に成功すれば復帰し_失敗の連続は戻る(env):
    env.go(NOW, {"s1": page()})
    env.go(mins(40), {"s1": (None, "service_unavailable")})
    assert env.state()["stores"]["s1"]["consecutive_failures"] == 1
    nxt = datetime.fromisoformat(env.state()["stores"]["s1"]["next_allowed_at"])
    r = env.go(nxt + timedelta(minutes=1), {"s1": page()})
    assert keys(r["groups"]["buy_now"]) == ["retail:p:s1"] and env.state()["stores"]["s1"]["consecutive_failures"] == 0
    assert env.state()["stores"]["s1"]["next_allowed_at"] == ""


def test_失敗が連続すると次回取得可能日時が延び_上限があり_停止中は取りに行かない(env):
    from src.market import stock_probe_state as spst
    env.go(NOW, {"s1": page()})
    t, waits = mins(40), []
    for _ in range(3):
        env.go(t, {"s1": (None, "service_unavailable")}, profit=False)
        nxt = datetime.fromisoformat(env.state()["stores"]["s1"]["next_allowed_at"])
        waits.append((nxt - t).total_seconds())
        t = nxt + timedelta(seconds=1)
    assert waits[0] < waits[1] < waits[2]                                                 # 指数的に延びる
    assert env.state()["stores"]["s1"]["consecutive_failures"] == 3
    for _ in range(20):                                                                   # 失敗が続いても待ちには上限がある
        env.go(t, {"s1": (None, "service_unavailable")}, profit=False)
        t = datetime.fromisoformat(env.state()["stores"]["s1"]["next_allowed_at"]) + timedelta(seconds=1)
    s = env.state()["stores"]["s1"]
    last = datetime.fromisoformat(s["last_attempt_at"])
    assert (datetime.fromisoformat(s["next_allowed_at"]) - last).total_seconds() <= spst.BACKOFF_CAP_MIN * 60
    # 停止中（next_allowed_at より前）は、店舗の最短間隔を過ぎていても取りに行かない
    fetched = []
    probe.main(fetch=lambda u: fetched.append(u) or (page(), ""), now=last + timedelta(minutes=45), ledger=ledger("s1"),
               catalog_path=env.cat, state_path=env.dir / "stock_probe_state.json", out_path=env.dir / "o.json",
               history_path=env.dir / "stock_history_probe.json")
    assert fetched == []
    assert json.loads((env.dir / "o.json").read_text(encoding="utf-8"))["skipped_by_backoff"] == ["s1"]


# ---------------------------------------------------------------- 通常の入口（main）のシナリオ
def test_シナリオ_前回在庫あり_今回在庫切れ(env):
    env.go(NOW, {"s1": page(price=100000)})
    r = env.go(mins(40), {"s1": page(price=100000, stock="在庫なし")})
    assert [e["kind"] for e in r["events"]] == ["sold_out"]
    assert r["groups"]["buy_now"] == [] and keys(r["groups"]["out_of_stock"]) == ["retail:p:s1"]
    assert r["current_candidates"] == [] and r["candidates"] == []


def test_シナリオ_前回利益あり_今回購入価格上昇で利益が消える(env):
    r1 = env.go(NOW, {"s1": page(price=100000)})
    assert r1["current_candidates"][0]["net_profit"] > 0
    r2 = env.go(mins(40), {"s1": page(price=135000)})                                  # 売値 130000 を超えた
    ev = [e for e in r2["events"] if e["kind"] == "price_change"]
    assert ev and ev[0]["from"] == 100000 and ev[0]["to"] == 135000 and ev[0]["delta"] == 35000
    assert keys(r2["groups"]["buy_now"]) == ["retail:p:s1"] and r2["groups"]["buy_now"][0]["price"] == 135000
    assert r2["current_candidates"] == [] and r2["candidates"] == []                   # 古い利益候補（100000円）を使わない
    assert env.state()["price_history"][-1]["to"] == 135000


def test_シナリオ_前回在庫切れ_今回在庫復活(env):
    r1 = env.go(NOW, {"s1": page(price=100000, stock="在庫なし")})
    assert r1["groups"]["out_of_stock"] and r1["current_candidates"] == []
    r2 = env.go(mins(40), {"s1": page(price=100000)})
    kinds = [e["kind"] for e in r2["events"]]
    assert kinds == ["restock"]
    assert r2["groups"]["restocked"] and r2["groups"]["buy_now"] and len(r2["candidates"]) == 1
    assert env.state()["restock_history"][-1]["key"] == "retail:p:s1"


def test_シナリオ_取得元の許可の失効_保存許可のない行は判定にも出力にも書き戻しにも使わない(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch, stores=("s1", "s2"))
    env.go(NOW, {"s1": page(price=100000), "s2": page(price=101000)}, led=ledger("s1", "s2"))
    assert len(env.history()["entries"]) == 2
    # s1 の許可が失効（台帳に無い）。s2 だけ残す
    r = env.go(mins(40), {"s1": page(), "s2": page(price=101000)}, led=ledger("s2"))
    assert "retail:p:s1" not in json.dumps(r["groups"]) and "retail:p:s2" in json.dumps(r["groups"])
    assert [c["buy"]["channel"] for c in r["current_candidates"]] == ["s2"]            # 失効した取得元の履歴で候補を作らない
    assert r["state"]["pruned_unpermitted"]
    assert set(env.history()["entries"]) == {"retail:p:s2"}                            # 書き戻さない
    st = env.state()
    assert "s1" not in st["stores"] and "retail:p:s1" not in st["products"] and "retail:p:s1" not in st["snapshot"]
    assert all(x["store_id"] != "s1" for x in st["price_history"] + st["stock_history"])
    assert all(v["store_id"] != "s1" for v in st["candidates_generated"].values())
    assert (env.dir / "stock_history_probe.json").exists()           # ファイル自体は消さない


def test_シナリオ_台帳そのものが無い_空のとき_履歴は使わない(env):
    env.go(NOW, {"s1": page()})
    r = env.go(mins(40), {"s1": page()}, led={"schema": "publication_ledger/1", "sources": []})
    assert all(v == [] for v in r["groups"].values()) and r["current_candidates"] == []
    assert r["status"] == {"p@s1": "fetch_not_permitted"}


def test_シナリオ_在庫の有効期限切れ_3時間を延ばさない(env):
    env.go(NOW, {"s1": page()})
    r = env.go(mins(4 * 60), {"s1": page()}, product_intervals={"p": 24 * 60})         # 商品間隔で再取得を見送る
    assert r["skipped_products"] == ["retail:p:s1"]
    assert r["groups"]["buy_now"] == [] and keys(r["groups"]["seen_in_stock_24h"]) == ["retail:p:s1"]
    assert r["current_candidates"] == []


def test_シナリオ_価格の有効期限切れ(env):
    env.go(NOW, {"s1": page()})
    h = env.history()
    e = h["entries"]["retail:p:s1"]
    e["price_observed_at"] = (mins(10) - timedelta(hours=25)).isoformat()                # 在庫は直近だが、価格の観測は25時間前
    e["last_checked_at"] = mins(10).isoformat()
    (env.dir / "stock_history_probe.json").write_text(json.dumps(h), encoding="utf-8")
    r = env.go(mins(40), {"s1": page()}, product_intervals={"p": 24 * 60})
    assert r["skipped_products"] == ["retail:p:s1"] and keys(r["groups"]["buy_now"]) == ["retail:p:s1"]   # 在庫は有効期間内
    assert r["current_candidates"] == []                                                # 価格の期限切れの行は候補にしない


def test_シナリオ_購入条件の変更は最新のものだけが使われる(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch)
    assert env.go(NOW, {"s1": page()})["current_candidates"]
    make_data_root(tmp_path, member=True)                                              # 購入経路が会員限定に変更された
    assert env.go(mins(40), {"s1": page()})["current_candidates"] == []
    make_data_root(tmp_path, member=False)
    assert env.go(mins(80), {"s1": page()})["current_candidates"]
    make_data_root(tmp_path, approved=False)                                           # 登録が承認でなくなった
    assert env.go(mins(120), {"s1": page()})["current_candidates"] == []


def test_シナリオ_異なる店舗の価格と在庫は混ざらない(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch, stores=("s1", "s2"))
    r = env.go(NOW, {"s1": page(price=100000, stock="在庫なし"), "s2": page(price=104000)})
    by = {g: {x["key"]: x for x in rows} for g, rows in r["groups"].items()}
    assert by["out_of_stock"]["retail:p:s1"]["price"] == 100000 and by["buy_now"]["retail:p:s2"]["price"] == 104000
    assert [(c["buy"]["channel"], c["buy"]["price"]) for c in r["current_candidates"]] == [("s2", 104000)]   # s1 の安い価格に s2 の在庫を付けない
    # s2 の取得が失敗しても、s1 の在庫切れ・s2 の価格が互いに移らない
    r2 = env.go(mins(40), {"s1": page(price=100000, stock="在庫なし"), "s2": (None, "http_403")})
    by2 = {g: {x["key"]: x for x in rows} for g, rows in r2["groups"].items()}
    assert "retail:p:s2" in by2["unknown"] and "retail:p:s1" in by2["out_of_stock"] and r2["current_candidates"] == []
    st = env.state()
    assert st["stores"]["s1"]["consecutive_failures"] == 0 and st["stores"]["s2"]["consecutive_failures"] == 1   # 店舗ごと
    # 403 は取得元ごとに止める（別の店舗を止めない）
    assert r2["stopped_sources"] == ["s2.example"]


def test_シナリオ_同じ商品の重複した通知候補は1回だけ生成する(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch)
    cat = catalog("s1")
    cat["entries"] = cat["entries"] * 2                                                # 同じ店×商品が2行
    env.cat.write_text(yaml.safe_dump(cat), encoding="utf-8")
    r1 = env.go(NOW, {"s1": page()})
    assert len(r1["candidates"]) == 1 and len(r1["current_candidates"]) == 1
    r2 = env.go(mins(40), {"s1": page()})
    assert r2["candidates"] == [] and len(r2["current_candidates"]) == 1               # 内容が同じなら生成しない。現在の候補としては有効
    assert len(env.state()["candidates_generated"]) == 1 and env.state()["candidates_delivered"] == {}
    r3 = env.go(mins(13 * 60), {"s1": page()})
    assert len(r3["candidates"]) == 1                                                  # 冷却期間（12時間）を過ぎれば再び生成できる


# ---------------------------------------------------------------- product_acquisition_status との整合
def test_集計は軽量確認の最新の試行の失敗を使い_過去のIN_STOCKを復活させない(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch)
    env.go(NOW, {"s1": page()}, profit=False)
    rows = list(env.history()["entries"].values())
    ok = pas.build(mins(10), extra_stock=rows, ledger=ledger("s1"))
    assert ok["purchase_candidates"]
    failed = [dict(r, latest_attempt_ok=False, latest_attempt_at=mins(9).isoformat()) for r in rows]
    bad = pas.build(mins(10), extra_stock=failed, ledger=ledger("s1"))
    assert bad["purchase_candidates"] == []
    assert not any(r["buy_now"] for r in bad["rows"])


def test_集計は保存許可の失効した取得元の行を使わない(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch)
    env.go(NOW, {"s1": page()}, profit=False)
    rows = list(env.history()["entries"].values())
    d = pas.build(mins(10), extra_stock=rows, ledger={"schema": "publication_ledger/1", "sources": []})
    assert d["purchase_candidates"] == []


# ---------------------------------------------------------------- 別プロセス（CLI）の回帰
def cli_env(tmp_path, stores=("s1",), products=("p",)):
    fx = tmp_path / "fx"
    fx.mkdir(exist_ok=True)
    cat = tmp_path / "catalog.yaml"
    cat.write_text(yaml.safe_dump(catalog(*stores, products=products)), encoding="utf-8")
    led = tmp_path / "ledger.json"
    led.write_text(json.dumps(ledger(*stores)), encoding="utf-8")
    return fx, cat, led


def set_fixture(fx, pages):
    """pages: {url: html | 'error:理由'}"""
    idx = {}
    for i, (u, v) in enumerate(pages.items()):
        if isinstance(v, str) and v.startswith("error:"):
            idx[u] = {"error": v[6:]}
        else:
            (fx / f"r{i}.html").write_text(v, encoding="utf-8")
            idx[u] = {"body_file": f"r{i}.html"}
    (fx / "responses.json").write_text(json.dumps(idx), encoding="utf-8")


def cli(tmp_path, now, *extra, stores=("s1",), products=("p",)):
    fx, cat, led = cli_env(tmp_path, stores, products)
    cmd = [sys.executable, str(SCRIPT), "--fixture-dir", str(fx), "--state-dir", str(tmp_path / "st"), "--catalog", str(cat),
           "--ledger-file", str(led), "--now", now.isoformat(), *extra]
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stdout + p.stderr
    return json.loads((tmp_path / "st" / "stock_probe.json").read_text(encoding="utf-8")), p.stdout


def test_CLI_3回の別プロセスで_新規_在庫復活と価格変化_間隔内の見送り(tmp_path):
    fx, _c, _l = cli_env(tmp_path)
    u = "https://s1.example/p"
    set_fixture(fx, {u: page(price=100000, stock="在庫なし")})
    o1, out1 = cli(tmp_path, NOW)
    assert o1["state"]["load"]["status"] == "new" and [e["kind"] for e in o1["events"]] == ["new"] and o1["groups"]["out_of_stock"]
    assert "新規" in out1 or "new" in out1
    set_fixture(fx, {u: page(price=98000)})
    o2, _ = cli(tmp_path, mins(40))
    assert o2["state"]["load"]["status"] == "loaded"                                    # 状態がプロセスをまたいで引き継がれた
    assert sorted(e["kind"] for e in o2["events"]) == ["price_change", "restock"]
    assert [e for e in o2["events"] if e["kind"] == "price_change"][0]["delta"] == -2000 and o2["groups"]["buy_now"]
    st = json.loads((tmp_path / "st" / "stock_probe_state.json").read_text(encoding="utf-8"))
    assert st["restock_history"] and st["price_history"][-1]["to"] == 98000 and st["stores"]["s1"]["last_attempt_at"]
    # 3回目: 間隔内（5分後）。取りに行かない（取得先が全部エラーでも結果は変わらない）
    set_fixture(fx, {u: "error:http_403"})
    o3, _ = cli(tmp_path, mins(45))
    assert o3["skipped_by_interval"] == ["s1"] and o3["status"] == {} and o3["events"] == [] and o3["groups"]["buy_now"]


def test_CLI_失敗が連続すると次回取得可能日時が延び_停止中は見送る(tmp_path):
    fx, _c, _l = cli_env(tmp_path)
    u = "https://s1.example/p"
    set_fixture(fx, {u: page()})
    cli(tmp_path, NOW)
    set_fixture(fx, {u: "error:service_unavailable"})
    t, waits = mins(40), []
    for n in (1, 2, 3):
        o, _ = cli(tmp_path, t)
        st = json.loads((tmp_path / "st" / "stock_probe_state.json").read_text(encoding="utf-8"))["stores"]["s1"]
        assert st["consecutive_failures"] == n and o["groups"]["buy_now"] == [] and o["groups"]["unknown"]
        nxt = datetime.fromisoformat(st["next_allowed_at"])
        waits.append((nxt - t).total_seconds())
        t = nxt + timedelta(seconds=1)
    assert waits[0] < waits[1] < waits[2]
    o, _ = cli(tmp_path, t - timedelta(minutes=5))                                      # 次回取得可能日時の前
    assert o["skipped_by_backoff"] == ["s1"] and o["status"] == {}


def test_CLI_通知候補の生成履歴は別プロセスでも重複せず_配信履歴は空(tmp_path):
    fx, _c, _l = cli_env(tmp_path)
    pid = "prod_ps5_pro"                                                                  # 送料の根拠が登録されている商品
    root = make_data_root(tmp_path, pid=pid)
    u = f"https://s1.example/{pid}"
    set_fixture(fx, {u: page(price=100000)})
    o1, _ = cli(tmp_path, NOW, "--profit", "--data-root", str(root), products=(pid,))
    assert len(o1["candidates"]) == 1 and o1["candidates"][0]["generated"] is True and o1["candidates"][0]["delivered"] is False
    o2, _ = cli(tmp_path, mins(40), "--profit", "--data-root", str(root), products=(pid,))
    assert o2["candidates"] == [] and len(o2["current_candidates"]) == 1
    o3, _ = cli(tmp_path, mins(80), "--profit", "--data-root", str(root), products=(pid,))
    assert o3["candidates"] == []
    st = json.loads((tmp_path / "st" / "stock_probe_state.json").read_text(encoding="utf-8"))
    assert len(st["candidates_generated"]) == 1 and st["candidates_delivered"] == {}
    # 在庫切れ → 現在の候補は消える（過去の生成記録は残るが、実行可能とは言わない）
    set_fixture(fx, {u: page(price=100000, stock="在庫なし")})
    o4, _ = cli(tmp_path, mins(120), "--profit", "--data-root", str(root), products=(pid,))
    assert o4["current_candidates"] == [] and o4["candidates"] == []


def test_CLI_オフライン用の引数は実取得では使えない(tmp_path):
    p = subprocess.run([sys.executable, str(SCRIPT), "--now", NOW.isoformat(), "--state-dir", str(tmp_path / "x")], cwd=ROOT,
                       capture_output=True, text=True, timeout=60)
    assert p.returncode != 0 and not (tmp_path / "x").exists()                          # 時刻の偽装は --fixture-dir のときだけ
