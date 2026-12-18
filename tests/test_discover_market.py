# -*- coding: utf-8 -*-
"""許可サンプルを置いた入力ディレクトリから、発見 → 逆引き → 優先監視が 1 回で動く（合成データ。本番の商品数に加えない）。"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import discover_market as dm  # noqa: E402
from src.market import synthetic_permissions as sp  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 18, 12, 0, tzinfo=JST)

RSS = """<?xml version="1.0"?><rss version="2.0"><channel><item><title>ZZテスト新型カメラ ZX-100 発売 価格 150,000円</title><link>https://sample.example/n/1</link><pubDate>Thu, 17 Dec 2026 09:00:00 +0900</pubDate></item></channel></rss>"""
JSONLD = """<html><head><script type="application/ld+json">{"@context":"https://schema.org","@type":"Product","name":"ZZテストレンズ 50mm F1.8","gtin13":"4901234567894","mpn":"ZL-50","offers":{"@type":"Offer","price":"80000","priceCurrency":"JPY"}}</script></head></html>"""
CSV = "name,jan,price,url\nZZテストゲーム機 本体 512GB,4900000000001,60000,https://sample.example/g/1\n"
MANUAL = ('product_name,model_number,jan,purchase_price,retail_store,purchase_url,stock_state,item_condition,purchase_conditions,buyback_price,buyback_store,buyback_url,buyback_conditions,checked_at,expires_at,confirmed_by,confirmation_note\n'
          f'"ZZテスト新型カメラ ZX-100","","","","","","","新品未開封","","190000","テスト買取","https://buy.example/zx","","{(NOW - timedelta(hours=1)).isoformat()}","","",""\n')


def test_サンプルから候補まで1回で動く_未登録は昇格しない_配信しない(tmp_path):
    s = tmp_path / "s"
    s.mkdir()
    (s / "a.rss.xml").write_text(RSS, encoding="utf-8")
    (s / "b.jsonld.html").write_text(JSONLD, encoding="utf-8")
    (s / "c.csv").write_text(CSV, encoding="utf-8")
    m = tmp_path / "manual.csv"
    m.write_text(MANUAL, encoding="utf-8")
    res = dm.run(NOW, samples=s, manual_csv=m, permissions=sp.synthetic())
    assert res["data_origin"] == "sample" and res["input"]["signals"] >= 3 and res["delivered"] is False
    names = " ".join(c.get("name") or "" for c in res["candidates"])
    assert "ZZテストレンズ" in names and "ZZテストゲーム機" in names
    assert "ZX-100" in json.dumps(res["announcements"], ensure_ascii=False)             # 識別子（JAN・型番）の無い告知は候補にせず、告知として別に持つ（商品名の類似だけで同一と確定しない）
    assert all(c.get("approval_state") == "unapproved" and c.get("human_confirmed") is False for c in res["candidates"] if "approval_state" in c)
    assert all(n["notify"] is False for n in res["notification_candidates"])
    assert not any(c["executable"] for c in res["candidates"])                          # 購入側の在庫確認が無いので実行可能にしない
    assert res["input"]["manual"]["rows"] == 1 and res["input"]["manual"]["rejected"] == []


def test_入力が無ければ何も作らない(tmp_path):
    res = dm.run(NOW, samples=None, permissions=sp.synthetic())
    assert res["candidates"] == [] and res["data_origin"] == "none"


def test_CLIは非公開の出力先に書く(tmp_path, capsys):
    s = tmp_path / "s"
    s.mkdir()
    (s / "a.rss.xml").write_text(RSS, encoding="utf-8")
    out = tmp_path / ".private" / "o.json"
    assert dm.main(["--samples", str(s), "--out", str(out)]) == 0
    got = json.loads(out.read_text(encoding="utf-8"))
    assert got["data_origin"] == "sample"
    assert got["candidates"] == [] and got["dropped"]["not_allowed"] >= 1        # 本番の入口は台帳だけで許可を決める。台帳に無い取得元（sample:…）の信号は使わない
