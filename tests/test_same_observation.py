# -*- coding: utf-8 -*-
"""同一観測の保証（観測キー）・カテゴリごとの識別条件・価格と在庫の確認時刻の独立（合成データ）。"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.market import observation_id as oid  # noqa: E402
from src.market import reverse_history as rh  # noqa: E402
from tests.test_reverse_audit import NOW, P, TOTAL, ago, cs  # noqa: E402


def acq_with(obs, **k):
    a = {"product_id": "p1", "buy_now": True, "class": "C", "cost_status": "all_verified", "net_profit": 28200, "diagnostics": {},
         "buy": {"price": 100000, "store": "販売店X", "source_url": "https://x.example/p", "stock_checked_at": ago(1), "price_observed_at": ago(1), "channel": "official", "condition": "new_unopened"},
         "sell": {"store": obs["source_name"], "price": obs["price"], "obs_key": oid.observation_key(obs)}}
    a.update(k)
    return a


def analyze(cur, a, product=P):
    return rh.analyze_product(product, {"店A": [{"at": ago(1), "price": cur["price"]}]}, [], cur, a, TOTAL, NOW, resale_registry={}, permit=lambda o: True)


def test_観測キーは_同額でも_商品_取得日時_状態_取得元が違えば別になる():
    base = cs()
    k = oid.observation_key(base)
    assert k and k == oid.observation_key(dict(base))
    assert oid.observation_key(cs(product_id="p2")) != k                                  # 同額・同一店舗・別商品
    assert oid.observation_key(cs(observed_at=ago(2))) != k                               # 同額・別日時
    assert oid.observation_key(cs(condition="used_a")) != k                               # 同額・状態違い
    assert oid.observation_key(cs(source_id="src_b", source_name="店B")) != k
    assert oid.observation_key(cs(price=130001)) != k


def test_観測キーは_識別に必要な値が欠けると空_同一性を保証しない():
    for miss in ("product_id", "price", "condition", "observed_at", "canonical_price_type"):
        assert oid.observation_key({**cs(), miss: None}) == "", miss
    assert oid.observation_key({**cs(), "source_id": None, "source_name": None}) == ""


def test_購入側が別商品の同額の買取を使っているときは同一観測にしない():
    cur = cs()
    other = cs(product_id="p2")                                                           # 店舗名・価格は同じで商品が違う
    r = analyze(cur, acq_with(other))
    assert r["same_observation"] is False and r["estimated_profit"] is None and not r["status"].startswith("実行可能")


def test_購入側が別日時_状態違いの同額の買取を使っているときも同一観測にしない():
    cur = cs()
    for other in (cs(observed_at=ago(5)), cs(condition="used_a")):
        r = analyze(cur, acq_with(other))
        assert r["same_observation"] is False and r["estimated_profit"] is None


def test_同一の観測なら同一観測_観測キーが無い旧形式の売値は参考にとどめる():
    cur = cs()
    assert analyze(cur, acq_with(cur))["same_observation"] is True
    legacy = acq_with(cur)
    legacy["sell"] = {"store": "店A", "price": 130000}                                    # 店舗名と価格だけ（観測キー無し）
    r = analyze(cur, legacy)
    assert r["same_observation"] is False and r["estimated_profit"] is None and r["reference_profit"] is not None


def test_スマホは容量が観測に無ければ参考_容量違いも参考_カメラは型番かJANがあればよい():
    phone = {**P, "genre": "smartphone", "name": "iPhone 17 Pro 256GB"}
    cur = cs(model_number="A1")
    r = analyze(cur, acq_with(cur), phone)
    assert r["identity_complete"] is False and "capacity" in r["identity_gaps"] and not r["status"].startswith("実行可能") and r["estimated_profit"] is None
    ok = cs(model_number="A1", product_name="iPhone 17 Pro 256GB")
    assert analyze(ok, acq_with(ok), phone)["identity_complete"] is True
    bad = cs(model_number="A1", product_name="iPhone 17 Pro 512GB")
    assert "capacity_mismatch" in analyze(bad, acq_with(bad), phone)["identity_gaps"]
    cam = cs(model_number="GR4")
    assert analyze(cam, acq_with(cam))["identity_complete"] is True


def test_価格の確認時刻が無ければ_在庫の確認時刻で代用せず_価格は確認済みにしない():
    cur = cs()
    a = acq_with(cur)
    a["buy"] = {**a["buy"], "price_observed_at": ""}                                      # 在庫は直近に確認したが、価格の確認時刻が無い
    r = analyze(cur, a)
    assert r["buy_price_confirmed"] is False and r["purchasable_now"] is True
    a2 = acq_with(cur)
    a2["buy"] = {**a2["buy"], "price_observed_at": ago(60), "stock_checked_at": ago(1)}   # 在庫は新しいが価格は古い
    assert analyze(cur, a2)["buy_price_confirmed"] is False


def test_在庫だけ再確認しても価格の確認時刻は延びない_履歴(tmp_path):
    from src.market import stock_history as sh
    h = {}
    k = "retail:p1:s1"
    t0, t1 = NOW - timedelta(hours=30), NOW
    sh.apply(h, [{"key": k, "product_id": "p1", "store_id": "s1", "state": "IN_STOCK", "observed_at": t0.isoformat(), "price": 100000, "price_observed_at": t0.isoformat()}], now=t0)
    sh.apply(h, [{"key": k, "product_id": "p1", "store_id": "s1", "state": "IN_STOCK", "observed_at": t1.isoformat()}], now=t1)      # 在庫だけ（価格なし）
    e = h["entries"][k]
    assert e["last_checked_at"] == t1.isoformat() and e["price_observed_at"] == "" and e["price"] == ""      # 古い価格を新しい確認に見せかけない
