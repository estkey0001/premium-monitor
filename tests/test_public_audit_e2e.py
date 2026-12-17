# -*- coding: utf-8 -*-
"""実際の収集コマンド（collect_retail_stock.main → update_stock_history.main）を通した生成物で、公開許可台帳を迂回できないことと、
収集 → 在庫履歴 → 利益判定 → 通知候補までが1本で繋がることを確かめる。ページは合成データ（保存済みの構造の抜粋）。通知は配信しない。"""
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import collect_retail_stock as crs  # noqa: E402
import update_stock_history as ush  # noqa: E402
from src.market import profit_classes as pc  # noqa: E402
from src.market import publication_guard as pg  # noqa: E402
from src.market import purchase_pipeline as pp  # noqa: E402
from src.market import stock_history as sh  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime.now(tz=JST)
JAN = "4960759909947"
PRICE = 123457                                    # 他の文字列に現れにくい価格（混入の検査用）
HTML = (f'<p class="block-goods-price--price-text">ニコンダイレクト販売価格</p> {PRICE:,}円 </div>'
        f'<div class="block-goods-price--net-price net-price">{round(PRICE / 1.1):,}円</div>'
        f'<span id="spec_goods">{JAN}</span><dd id="spec_stock_msg">在庫あり</dd>')
STORE = "src_nikon_direct"


def entry(**kw):
    e = {"source_id": STORE, "official_domains": ["nij.nikon.com"], "fetch_allowed": True, "internal_use_allowed": True,
         "storage_allowed": True, "price_republish_allowed": False, "aggregate_publish_allowed": False, "aggregate_kinds": [],
         "evidence_urls": ["https://nij.nikon.com/terms"], "verified_at": "2026-12-01T00:00:00+09:00",
         "expires_at": "2099-01-01T00:00:00+09:00", "approval_status": "approved"}
    e.update(kw)
    return e


# (台帳の登録, 非公開側に価格が残ってよいか, 公開側に価格が出てよいか, 公開側に行（商品・店舗・状態）が出てよいか, 公開側に URL が出てよいか)
CASES = {
    "保存禁止": (entry(storage_allowed=False), False, False, False, False),
    "取得禁止": (entry(fetch_allowed=False), False, False, False, False),
    "内部利用禁止": (entry(internal_use_allowed=False), False, False, False, False),
    "台帳未登録": (None, False, False, False, False),
    "期限切れ": (entry(expires_at="2026-01-01T00:00:00+09:00"), False, False, False, False),
    "未承認": (entry(approval_status="pending"), False, False, False, False),
    "内部保存のみ": (entry(), True, False, False, False),                                   # 公開側に行そのものを出さない
    "集計のみ許可": (entry(aggregate_publish_allowed=True, aggregate_kinds=["max"]), True, False, False, False),
    "在庫と商品情報だけ公開許可": (entry(stock_publish_allowed=True), True, False, True, False),
    "個別の価格公開許可あり_URL公開許可なし": (entry(price_republish_allowed=True), True, True, True, False),
    "価格とURLの公開許可あり": (entry(price_republish_allowed=True, evidence_url_publish_allowed=True), True, True, True, True),
    "価格・在庫・URLすべて公開許可": (entry(price_republish_allowed=True, stock_publish_allowed=True, evidence_url_publish_allowed=True), True, True, True, True),
    "URLの公開許可だけ": (entry(evidence_url_publish_allowed=True), True, False, False, False),    # 行が出ないのでURLも出ない
}
URL_PART = "nij.nikon.com/shop/g/"
fetched: list = []                                # 取得関数が呼ばれた URL（取得の許可が無いのに取りに行っていないことの検査）
FETCH_OK = ("価格・在庫・URLすべて公開許可", "保存禁止", "内部保存のみ", "集計のみ許可", "在庫と商品情報だけ公開許可", "個別の価格公開許可あり_URL公開許可なし",
            "価格とURLの公開許可あり", "URLの公開許可だけ")     # 取得・内部利用が許可されている


def run_chain(tmp_path, monkeypatch, ent):
    ledger = {"schema": "publication_ledger/1", "sources": [ent] if ent else []}
    cat = {"stores": {STORE: {"parser": "parse_nikon_direct"}},
           "entries": [{"product_id": "prod_z8", "store_id": STORE, "url": "https://nij.nikon.com/shop/g/g4960759909947/",
                        "expected_model_number": "Z8", "expected_jan": JAN}]}
    priv, pub = tmp_path / "priv" / "retail.json", tmp_path / "exports" / "retail.json"
    import yaml as _y
    monkeypatch.setattr(_y, "safe_load", lambda s: cat)
    fetched.clear()
    crs.main(fetch=lambda u: fetched.append(u) or (HTML, ""), now=NOW, private_out=priv, public_out=pub, ledger=ledger)
    # 在庫履歴（公開 / 非公開）
    pub_hist, priv_hist = tmp_path / "exports" / "stock_history.json", tmp_path / "priv" / "history_retail.json"
    monkeypatch.setattr(ush, "RETAIL_PRIVATE_PATH", priv)
    monkeypatch.setattr(ush, "OUT_PATH", pub_hist)
    monkeypatch.setattr(ush, "RETAIL_PRIVATE_HISTORY", priv_hist)
    monkeypatch.setattr(ush, "DB_PATH", tmp_path / "none.db")
    monkeypatch.setattr(ush, "TCG_PATH", tmp_path / "none.json")
    monkeypatch.setattr(pg, "load_ledger", lambda *a, **k: ledger)
    monkeypatch.setattr(ush, "datetime", type("D", (datetime,), {"now": classmethod(lambda cls, tz=None: NOW)}))
    ush.main()
    return ledger, priv, pub, pub_hist, priv_hist


def _text(f: Path) -> str:
    return f.read_text(encoding="utf-8") if f.exists() else ""


def _all_files(root: Path):
    return [f for f in root.rglob("*") if f.is_file()]


@pytest.mark.parametrize("name", list(CASES))
def test_公開許可台帳を迂回できない_生成物に価格が混ざらない(tmp_path, monkeypatch, capsys, name):
    ent, private_ok, public_ok, row_ok, url_ok = CASES[name]
    ledger, priv, pub, pub_hist, priv_hist = run_chain(tmp_path, monkeypatch, ent)
    price_text = str(PRICE)
    assert bool(fetched) == (name in FETCH_OK), (name, fetched)            # 取得の許可が無い取得元には、取りに行かない
    # 公開側（価格の観測・在庫の履歴）: 価格が出てよいのは、個別の価格公開許可があるときだけ
    # 公開の在庫履歴には、在庫の公開許可がある取得元の行だけが入る（価格だけの許可では在庫の状態を出さない）
    hist_ok = bool(ent and ent.get("stock_publish_allowed")) and row_ok
    assert (price_text in _text(pub)) == public_ok, (name, pub.name)
    assert (price_text in _text(pub_hist)) == (public_ok and hist_ok), (name, pub_hist.name)
    # 非公開側（観測・履歴）: 取得・内部利用・保存がすべて許可されているときだけ価格が残る。保存禁止の行は価格が1文字も残らない
    assert (price_text in _text(priv)) == private_ok, name
    assert (price_text in _text(priv_hist)) == private_ok, name       # 保存が許可されていれば、内部の履歴（非公開）に残る
    # 保存した全ファイル（JSON・履歴・キャッシュ・生成物）と、実行のログに、許可の無い価格・URL が出ない
    logs = capsys.readouterr()
    for f in _all_files(tmp_path):
        t = _text(f)
        if not private_ok:
            assert price_text not in t and URL_PART not in t, (name, f.name)          # 保存禁止・取得禁止・内部利用禁止・未登録・期限切れ・未承認
        elif f not in (priv, priv_hist):
            assert (price_text in t) == (public_ok and (hist_ok or f != pub_hist)), (name, f.name)
        if f not in (priv, priv_hist) and not url_ok:
            assert URL_PART not in t, (name, f.name)                              # URL の公開許可が無ければ、公開側に URL を出さない（根拠URLの登録だけでは出さない）
        if f in (pub, pub_hist):
            want = row_ok if f == pub else hist_ok
            assert ("prod_z8" in t) == want, (name, f.name)                      # 公開許可が無ければ、商品名・識別子・店舗・状態の行そのものを出さない
            assert (STORE in t) == want, (name, f.name)
            assert (URL_PART in t) == (url_ok and want), (name, f.name)
    assert price_text not in logs.out + logs.err and URL_PART not in logs.out + logs.err, name
    # 保存した全ファイルに、生 HTML（取得した本文）は残らない
    assert not any("block-goods-price" in _text(f) for f in _all_files(tmp_path)), name
    # 公開用ファイルは、公開してよい項目だけ（価格の公開が許可されていなければ、価格・時刻・送料の項目名も出さない）
    if not public_ok:
        for f in (pub, pub_hist):
            for banned in ("price_tax_included", "shipping_jpy", "attempted_at") + (() if row_ok else ("stock_checked_at", "price_observed_at")):
                assert banned not in _text(f), (name, f.name, banned)


@pytest.mark.parametrize("name", [n for n in CASES if n not in FETCH_OK])
def test_取得の許可が無い取得元は_キャッシュの本文も再利用しない(name):
    ent = CASES[name][0]
    ledger = {"schema": "publication_ledger/1", "sources": [ent] if ent else []}
    cat = {"stores": {STORE: {"parser": "parse_nikon_direct"}},
           "entries": [{"product_id": "prod_z8", "store_id": STORE, "url": "https://nij.nikon.com/shop/g/g4960759909947/",
                        "expected_model_number": "Z8", "expected_jan": JAN}]}
    cache_calls = []
    rows, status = crs.collect(cat, lambda u: pytest.fail("取得してはいけない"), NOW, ledger, cache_get=lambda u: cache_calls.append(u) or (HTML, NOW.timestamp() - 60))
    assert rows == [] and not cache_calls and list(status.values()) == ["fetch_not_permitted"], name


def test_保存禁止の行は件数と匿名の理由だけが残る(tmp_path, monkeypatch):
    ledger, priv, pub, pub_hist, priv_hist = run_chain(tmp_path, monkeypatch, entry(storage_allowed=False))
    d = json.loads(priv.read_text(encoding="utf-8"))
    assert d["observations"] == [] and d["suppressed_counts"] == {"not_storable": 1}
    assert "prod_z8" not in _text(priv) and STORE not in _text(priv)                     # 商品・取得元の情報も残さない


def test_許可が失効した後の観測は新しい履歴にも利益判定にも使わない(tmp_path, monkeypatch):
    # 許可があるうちに保存 → 失効後に履歴の更新を実行 → 非公開の履歴は作られず、既存の非公開の観測ファイルは消さない
    ledger, priv, pub, pub_hist, priv_hist = run_chain(tmp_path, monkeypatch, entry())
    assert str(PRICE) in _text(priv)
    priv_hist.unlink()
    expired = {"schema": "publication_ledger/1", "sources": [entry(expires_at="2026-01-01T00:00:00+09:00")]}
    monkeypatch.setattr(pg, "load_ledger", lambda *a, **k: expired)
    ush.main()
    assert not priv_hist.exists() and str(PRICE) not in _text(pub_hist)
    assert str(PRICE) in _text(priv)                                                    # 既存のファイルは無断で消さない（使わないだけ）


def test_既存の非公開の履歴は許可が失効したら利益判定の集計に使わない(tmp_path, monkeypatch):
    import product_acquisition_status as pas
    entries = {f"retail:prod_z8:{STORE}": {"key": f"retail:prod_z8:{STORE}", "product_id": "prod_z8", "store_id": STORE,
                                           "source_type": "retail_store", "price": PRICE, "state": "IN_STOCK"},
               "official:x": {"key": "official:x", "product_id": "prod_z8", "source_type": "official_store"}}
    kept = lambda led: [e for e in entries.values()            # noqa: E731
                        if e.get("source_type") != "retail_store" or pg.can_store(led, str(e.get("store_id") or ""), NOW)]
    ok = {"schema": "publication_ledger/1", "sources": [entry()]}
    gone = {"schema": "publication_ledger/1", "sources": [entry(approval_status="revoked")]}
    assert len(kept(ok)) == 2 and len(kept(gone)) == 1
    src = Path(pas.__file__).read_text(encoding="utf-8")
    assert "pg.can_store(ledger" in src and 'source_type") != "retail_store"' in src      # 集計の読み出しが、この判定を実際に使う


def test_収集_履歴_利益判定_通知候補が1本で繋がる(tmp_path, monkeypatch):
    ledger, priv, pub, pub_hist, priv_hist = run_chain(tmp_path, monkeypatch, entry())
    hist = sh.load(priv_hist)                                                       # 公開できない価格は非公開の履歴にだけある
    assert f"retail:prod_z8:{STORE}" in hist["entries"] and not (pub_hist.exists() and str(PRICE) in pub_hist.read_text(encoding="utf-8"))
    rows = [dict(e) for e in hist["entries"].values()]
    reg = {STORE: {"channel_id": STORE, "condition": "new", "evidence_url": "https://nij.nikon.com/shop/", "verified_at": "2026-12-10",
                   "status": "approved", "valid_days": 90, "confirmation": {"method": "human", "human_confirmed": True},
                   "domains": ["nij.nikon.com"], "scope": {"product_ids": ["prod_z8"]}, "new_only": True, "membership_required": False,
                   "unopened_basis": {"evidence_url": "https://nij.nikon.com/shop/sealed"}}}
    sell = {"product_id": "prod_z8", "price": PRICE + 40000, "source_name": "買取A", "observed_at": (NOW - timedelta(hours=1)).isoformat(),
            "condition": "new_unopened", "item_url": "https://a.example/i", "source_url": "https://a.example/i"}
    res = pp.evaluate_product(product_id="prod_z8", target={"jan": JAN}, stock_rows=rows, sell_row=sell, sell_fresh=True, availability="",
                              retail_ended=False, closed_domains=set(), registry=reg, now=NOW, hours=24,
                              ship_fn=lambda *a: {"fee": 0, "source": "test"},
                              defaults={"shipping_jpy": 1000, "transfer_fee_jpy": 300, "transport_jpy": 500, "insurance_jpy": 0})
    assert res["class"] == "C", res["reasons"]
    cand = pp.candidate(res, "prod_z8")
    assert cand and cand["net_profit"] == 40000 - 1800 and cand["notify"] is False          # 候補は作るが配信しない


def test_公開側の出力経路と_gitのステージ対象に非公開の場所が入らない():
    wf = (ROOT / ".github" / "workflows" / "daily_lp.yml").read_text(encoding="utf-8")
    adds = [ln for ln in wf.splitlines() if "git add" in ln]
    assert adds and not any(".private" in ln for ln in adds)
    for rel in (".private/retail_observations/latest.json", ".private/stock_history_retail.json", ".private/run_cache/x"):
        assert subprocess.run(["git", "check-ignore", "-q", rel], cwd=ROOT).returncode == 0, rel
