# -*- coding: utf-8 -*-
"""承認 0 件（厳格モード）の出力に、合成の識別用価格が、どの構造にも残らないことの確認。
ブラウザで価格が表示されないだけでは足りない: 属性・meta・JSON-LD・インライン JS・初期状態・文字列形式・カンマ・円記号・全角・実体参照・派生値も調べる。"""
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.market import public_gate as g
from src.market import strict_sanitize as ss

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 18, 12, 0, tzinfo=JST)
P, PROFIT = 987654, 31337            # 識別用の価格と、そこから計算した利益（派生値）
FORMS = ["987654", "987,654", "９８７６５４", "９８７，６５４", "¥987,654", "￥987,654", "987654円", "987,654円", "&yen;987,654", "&#165;987,654", "&#xa5;987,654",
         "31337", "31,337", "３１３３７"]

HTML = f"""<!DOCTYPE html><html lang="ja"><head><meta charset="utf-8"><title>商品 ¥{P:,} の速報</title>
<meta name="description" content="最高買取 {P:,}円 利益 {PROFIT:,}円"><meta property="og:title" content="買取{P}円">
<script type="application/ld+json">{{"@type":"Product","name":"X","offers":{{"@type":"Offer","price":"{P}","priceCurrency":"JPY"}},"description":"{P:,}円で買取"}}</script>
<script type="application/json" id="state">{{"items":[{{"name":"X","sell_price":{P},"profit":{PROFIT},"rank":1,"note":"￥{P:,}"}}]}}</script>
<script>window.__INITIAL_STATE__ = {{"items":[{{"price":{P},"profit":{PROFIT}}}]}};</script>
<script>var cfg = {{buybackYen: {P}, label: "ok"}};</script>
<script>document.addEventListener("DOMContentLoaded", function(){{ document.body.classList.add("ready"); }});</script>
<style>.x::after{{content:"¥{P:,}"}} .y{{color:red}}</style></head>
<body><nav aria-label="サイト内"><a href="./">HOME</a><a href="./tcg.html">TCG</a></nav>
<main><h1>今日の判断</h1><p class="ok">抽選・予約の情報は公式サイトで確認してください。</p>
<ul><li data-price="{P}" data-yen="{P:,}" data-rank="1" title="買取 {P:,}円" aria-label="利益 {PROFIT}円">1位 &yen;{P:,} / 利益 {PROFIT:,} 円</li>
<li data-note="{P}">全角 ９８７，６５４円 と &#165;987,654 と &#xa5;987,654</li><li class="rank">ランキング: 1位 {P}円</li></ul>
<img alt="価格 {P:,}円" src="a.png"><a class="official" href="https://official.example/news/1">公式のお知らせ</a><!-- memo: {P:,}円 --></main></body></html>"""

JSON_DOC = {"updated": "2026-12-18", "items": [{"name": "X", "price": P, "sell_price": f"{P:,}円", "profit": PROFIT, "net_profit": str(PROFIT), "rank": 1,
                                               "note": f"最高 ¥{P:,}", "buyback": {"median": P, "status": "ok"}, "tags": ["a", "b"]}],
            "summary": {"max_buyback": f"{P}", "profit_margin": PROFIT}}


def make_root(tmp: Path) -> Path:
    (tmp / "docs").mkdir()
    (tmp / "exports").mkdir()
    (tmp / "docs" / "index.html").write_text(HTML, encoding="utf-8")
    (tmp / "docs" / "ranking.md").write_text(f"# 順位\n1位 ¥{P:,}\n利益 {PROFIT:,}円\n", encoding="utf-8")
    (tmp / "docs" / "app.js").write_text("document.title = 'ok';", encoding="utf-8")
    (tmp / "docs" / "state.js").write_text(f"window.__S = {{price: {P}, profit: {PROFIT}}};", encoding="utf-8")
    (tmp / "exports" / "ranking.json").write_text(json.dumps(JSON_DOC, ensure_ascii=False), encoding="utf-8")
    return tmp


def build(tmp_path):
    root = make_root(tmp_path / "repo") if (tmp_path / "repo").exists() else None
    return root


def _build(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    root = make_root(repo)
    out = tmp_path / "out"
    pol = g.Policy({"schema": "publication_ledger/1", "sources": []}, NOW, {}, {})                  # 承認 0 件
    rep = g.build_public(root, out, pol, dirs=("docs", "exports"))
    return root, out, pol, rep


def test_合成の識別用価格が_どの構造にも残らず_検査にも合格する(tmp_path):
    root, out, pol, rep = _build(tmp_path)
    assert g.verify_output(out, root, pol) == []
    texts = {str(f.relative_to(out)): f.read_text(encoding="utf-8") for f in out.rglob("*") if f.is_file()}
    for name, t in texts.items():
        for form in FORMS:
            assert form not in t, (name, form)
        assert not re.search(r"987\D?654|31\D?337", ss._norm(t)), name
    assert "state.js" not in " ".join(texts)                                                          # 価格を含む外部 JS は出力しない
    assert any(f["path"].endswith("state.js") and f["action"] == "excluded" for f in rep["files"])


def test_価格がなくてもサイトとして成立する(tmp_path):
    root, out, pol, rep = _build(tmp_path)
    t = (out / "docs" / "index.html").read_text(encoding="utf-8")
    assert "<h1>今日の判断</h1>" in t and 'href="./tcg.html"' in t and "抽選・予約の情報は公式サイトで確認" in t and 'href="https://official.example/news/1"' in t
    assert "DOMContentLoaded" in t                                                                     # 価格を含まない通常のスクリプトは残す
    assert "__INITIAL_STATE__" not in t.replace("/* removed: price data */", "") or "removed" in t   # 価格を含む初期状態は中身を空にする
    j = json.loads((out / "exports" / "ranking.json").read_text(encoding="utf-8"))
    assert j["updated"] == "2026-12-18" and j["items"][0]["name"] == "X" and j["items"][0]["tags"] == ["a", "b"] and "price" not in j["items"][0]


def test_検査は再構成とは別の経路で_残った価格を検出する(tmp_path):
    root, out, pol, rep = _build(tmp_path)
    bad = out / "docs" / "leak.html"
    bad.write_text(f'<html><body data-price="{P}"><p>{PROFIT:,}円</p></body></html>', encoding="utf-8")
    problems = g.verify_output(out, root, pol)
    assert any(p[0].endswith("leak.html") for p in problems)
    (out / "docs" / "leak.html").unlink()
    (out / "exports" / "leak.json").write_text(json.dumps({"x": {"sell_price": P}}), encoding="utf-8")
    assert any(p[0].endswith("leak.json") for p in g.verify_output(out, root, pol))


def test_価格のない通常のHTMLは変えない(tmp_path):
    s = '<html><body><h1>タイトル</h1><p a="b">2026年12月 抽選 3 件</p><script>var a = 1;</script></body></html>'
    st: dict = {}
    assert ss.sanitize_html(s, st) == s.replace('a="b"', 'a="b"') and not st
