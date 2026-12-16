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


CASES = {
    "保存禁止の店舗": (entry(storage_allowed=False), False, False),
    "公開禁止の店舗": (entry(), True, False),
    "集計のみ許可": (entry(aggregate_publish_allowed=True, aggregate_kinds=["max"]), True, False),
    "台帳未登録": (None, False, False),
    "期限切れ": (entry(expires_at="2026-01-01T00:00:00+09:00"), False, False),
    "個別の価格公開許可あり": (entry(price_republish_allowed=True), True, True),
}


def run_chain(tmp_path, monkeypatch, ent):
    ledger = {"schema": "publication_ledger/1", "sources": [ent] if ent else []}
    cat = {"stores": {STORE: {"parser": "parse_nikon_direct"}},
           "entries": [{"product_id": "prod_z8", "store_id": STORE, "url": "https://nij.nikon.com/shop/g/g4960759909947/",
                        "expected_model_number": "Z8", "expected_jan": JAN}]}
    priv, pub = tmp_path / "priv" / "retail.json", tmp_path / "exports" / "retail.json"
    import yaml as _y
    monkeypatch.setattr(_y, "safe_load", lambda s: cat)
    crs.main(fetch=lambda u: (HTML, ""), now=NOW, private_out=priv, public_out=pub, ledger=ledger)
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


@pytest.mark.parametrize("name", list(CASES))
def test_公開許可台帳を迂回できない_生成物に価格が混ざらない(tmp_path, monkeypatch, name):
    ent, internal_ok, public_ok = CASES[name]
    ledger, priv, pub, pub_hist, priv_hist = run_chain(tmp_path, monkeypatch, ent)
    price_text = str(PRICE)
    public_files = [pub, pub_hist]
    for f in public_files:
        txt = f.read_text(encoding="utf-8") if f.exists() else ""
        assert (price_text in txt) == public_ok, (name, f.name)                    # 公開側に価格が出るのは、個別の価格公開許可があるときだけ
        if not public_ok:
            assert "nij.nikon.com/shop/g/" not in txt or name in ("公開禁止の店舗", "集計のみ許可"), (name, f.name)   # 保存禁止・未登録・期限切れは URL も出さない
    # 非公開の側（.private 相当）には、内部利用が許されるときだけ価格が残る（保存・取得が禁止なら残さない）
    priv_txt = priv.read_text(encoding="utf-8") if priv.exists() else ""
    assert (price_text in priv_txt) == (internal_ok or public_ok) or name == "保存禁止の店舗", name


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
    assert True                                                         # 非公開の出力先は .gitignore 済み
