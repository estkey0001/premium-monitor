# -*- coding: utf-8 -*-
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.market import manual_entry as me

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 18, 12, 0, tzinfo=JST)
H = ",".join(me.COLUMNS)


def csv_of(*rows, extra=""):
    head = H + extra
    return head + "\n" + "\n".join(rows) + "\n"


def row(**kw):
    d = {c: "" for c in me.COLUMNS}
    d.update(kw)
    return ",".join('"' + d[c] + '"' for c in me.COLUMNS)


OKAT = (NOW - timedelta(hours=2)).isoformat()


def test_テンプレートの列は検証の列と一致する():
    head = (Path(__file__).resolve().parent.parent / "config" / "manual_market_entry_template.csv").read_text(encoding="utf-8").strip()
    assert head.split(",") == me.COLUMNS


def test_購入と買取の両方_根拠つき():
    r = me.parse(csv_of(row(product_name="テスト機A 256GB", purchase_price="100,000", retail_store="店A", purchase_url="https://a.example/p", stock_state="在庫あり",
                            item_condition="新品未開封", buyback_price="120000", buyback_store="買取X", buyback_url="https://x.example/b", checked_at=OKAT)), NOW)
    assert not r["rejected"] and r["rows"][0]["purchase_price"] == 100000 and r["rows"][0]["stock_state"] == "IN_STOCK"
    o = me.to_observations(r["rows"], NOW)
    assert len(o["buyback"]) == 1 and len(o["retail"]) == 1 and o["buyback"][0]["observed_at"] == OKAT        # 観測日時は書き換えない


def test_確認者が空ならhuman_confirmedはFalse_CSVにtrueと書いてあってもFalse():
    base = dict(product_name="B", purchase_price="1000", retail_store="s", purchase_url="https://s.example", checked_at=OKAT)
    r = me.parse(csv_of(row(**base)), NOW)
    assert r["rows"][0]["human_confirmed"] is False
    r2 = me.parse(csv_of(row(**base) + ",\"true\"", extra=",human_confirmed"), NOW)
    assert r2["rows"][0]["human_confirmed"] is False and r2["rows"][0]["claimed_human_confirmed"] is True
    r3 = me.parse(csv_of(row(**{**base, "confirmed_by": "担当者1"})), NOW)
    assert r3["rows"][0]["human_confirmed"] is True


def test_確認日時なし_未来_期限切れ_価格が数値でない_根拠なしは観測にしない():
    rows = [row(product_name="C1", purchase_price="1000", retail_store="s", purchase_url="u"),
            row(product_name="C2", purchase_price="1000", retail_store="s", purchase_url="u", checked_at=(NOW + timedelta(days=1)).isoformat()),
            row(product_name="C3", purchase_price="1000", retail_store="s", purchase_url="u", checked_at=OKAT, expires_at=(NOW - timedelta(hours=1)).isoformat()),
            row(product_name="C4", purchase_price="要問合せ", retail_store="s", purchase_url="u", checked_at=OKAT),
            row(product_name="C5", purchase_price="1000~2000", retail_store="s", purchase_url="u", checked_at=OKAT),
            row(product_name="C6", purchase_price="1000", checked_at=OKAT),
            row(product_name="C7", checked_at=OKAT)]
    r = me.parse(csv_of(*rows), NOW)
    assert r["rows"] == [] and len(r["rejected"]) == 7


def test_古い確認日時は観測に含めない_状態が新品でない買取は使わない():
    old = (NOW - timedelta(days=3)).isoformat()
    r = me.parse(csv_of(row(product_name="D1", buyback_price="5000", buyback_store="x", buyback_url="https://x.example", checked_at=old),
                        row(product_name="D2", buyback_price="5000", buyback_store="x", buyback_url="https://x.example", item_condition="中古", checked_at=OKAT)), NOW)
    o = me.to_observations(r["rows"], NOW)
    assert o["buyback"] == [] and len(o["skipped"]) == 2


def test_必須の列が無いCSVは拒否する():
    assert me.parse("name,price\nx,1\n", NOW)["template_ok"] is False
