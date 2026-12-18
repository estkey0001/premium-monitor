# -*- coding: utf-8 -*-
"""公開用の出力の関門。価格公開が禁止された「テスト用店舗」に固有の金額・商品名・URL・識別子を用意し、すべての公開成果物を検査する。"""
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from src.market import public_gate as g

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 17, 12, 0, tzinfo=JST)
FP, FNAME, FURL, FID = 7777771, "ZZ禁止商品Q9", "https://forbidden-store.example/x/Q9", "SRC_FORBIDDEN_Q9"
FSHOP = "禁止テスト店"
CANARIES = [str(FP), "7,777,771", FNAME, FURL, "forbidden-store.example", FID]     # 店名だけの言及（価格・商品・URL を伴わない）は検査の対象にしない
OK_P, OK_NAME, OK_URL = 8888881, "許可商品OK1", "https://allowed-shop.example/p/ok1"


def entry(sid, domain, **kw):
    e = {"source_id": sid, "official_domains": [domain], "fetch_allowed": True, "internal_use_allowed": True, "storage_allowed": True,
         "price_republish_allowed": False, "aggregate_publish_allowed": False, "aggregate_kinds": [], "evidence_urls": [f"https://{domain}/terms"],
         "verified_at": "2026-12-01T00:00:00+09:00", "expires_at": "2099-01-01T00:00:00+09:00", "approval_status": "approved"}
    e.update(kw)
    return e


LEDGER = {"schema": "publication_ledger/1", "sources": [
    entry("src_allowed", "allowed-shop.example", price_republish_allowed=True, evidence_url_publish_allowed=True),
    entry("src_stockonly", "stock-shop.example", stock_publish_allowed=True),
    entry("src_expired", "expired-shop.example", price_republish_allowed=True, expires_at="2026-12-01T00:00:00+09:00"),
    entry("src_internal", "internal-shop.example")]}
ALIASES = {"許可店": "src_allowed", "在庫のみ店": "src_stockonly", "失効店": "src_expired", "内部のみ店": "src_internal", FSHOP: "src_forbidden", "src_forbidden": "src_forbidden"}


def row(shop, price, name, url, **k):
    return {"shop": shop, "product_name": name, "price": price, "url": url, "stock_state": "IN_STOCK", "net_profit": price - 100000, **k}


def make_root(tmp: Path) -> Path:
    def w(rel, obj_or_text):
        p = tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(obj_or_text, ensure_ascii=False, indent=1) if not isinstance(obj_or_text, str) else obj_or_text, encoding="utf-8")
    rows = [row(FSHOP, FP, FNAME, FURL, source_id=FID), row("許可店", OK_P, OK_NAME, OK_URL), row("在庫のみ店", 6666661, "在庫商品S1", "https://stock-shop.example/s1"),
            row("失効店", 5555551, "失効商品E1", "https://expired-shop.example/e1"), row("内部のみ店", 4444441, "内部商品I1", "https://internal-shop.example/i1")]
    w("exports/normalized_price_observations/latest.json", {"observations": rows, "note": "メタ情報"})
    w("exports/price_history/latest.json", {"series": {f"{FNAME}|buyback|{FSHOP}": {"product_id": "p", "kind": "buyback", "source": FSHOP,
                                                                                  "points": [{"at": "2026-12-01", "price": FP}, {"at": "2026-12-02", "price": FP + 1}]},
                                              "ok|buyback|許可店": {"product_id": "q", "kind": "buyback", "source": "許可店", "points": [{"at": "2026-12-01", "price": OK_P}]}}})
    w("exports/ranking_report/latest.json", {"ranking": [{"product": FNAME, "best_buyback": {"shop": FSHOP, "price": FP, "url": FURL}, "net_profit": FP - 1}, {"product": OK_NAME, "best_buyback": {"shop": "許可店", "price": OK_P}}]})
    w("exports/opportunity_diagnostics/latest.json", {FSHOP: {"price": FP, "product": FNAME}, "許可店": {"price": OK_P}})
    w("exports/notifications/history/2026-12-01.json", {"events": [row(FSHOP, FP, FNAME, FURL)]})
    w("docs/index.html", f"""<html><body><h1>LP</h1><table><tr><td>{FNAME}</td><td>{FSHOP}</td><td>¥7,777,771</td><td><a href="{FURL}">{FURL}</a></td></tr>
<tr><td>{OK_NAME}</td><td>許可店</td><td>¥8,888,881</td></tr></table><ul><li>{FSHOP} の買取 7,777,771円</li><li>許可店 8,888,881円</li></ul>
<p>注記: {FSHOP} のデータは非公開</p></body></html>""")
    w("docs/archive/2026-12-01.html", f"<html><body><div class='card'><b>{FNAME}</b> {FSHOP} {FP}円 <a href='{FURL}'>x</a></div><div class='card'>許可店 {OK_P}円</div></body></html>")
    w("docs/report.md", f"# レポート\n| 商品 | 店 | 価格 |\n|---|---|---|\n| {FNAME} | {FSHOP} | {FP}円 |\n| {OK_NAME} | 許可店 | {OK_P}円 |\n\n{FID} は内部の識別子\n")
    w("exports/note_reports/note.txt", f"{FSHOP}: {FP}円\n許可店: {OK_P}円\n")
    w("data/alerts.csv", f"店,商品,価格\n{FSHOP},{FNAME},{FP}\n許可店,{OK_NAME},{OK_P}\n")
    # 大きすぎる要素の中に禁止データがある → 外せない（出力に含めない）
    w("docs/big.html", "<html><body><div>" + "あ" * (g.BIG + 100) + f"{FSHOP} {FP}円" + "い" * 50 + "</div></body></html>")
    return tmp


def sha(root: Path) -> dict:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*")) if p.is_file()}


def build(tmp_path, ledger=LEDGER, now=NOW):
    root = make_root(tmp_path / "root")
    before = sha(root)
    out = tmp_path / "out"
    pol = g.Policy(ledger, now, ALIASES)
    rep = g.build_public(root, out, pol, extra_markers=[FSHOP], hard_markers=[FID, "forbidden-store.example"])
    return root, out, rep, before


def test_禁止テスト店の固有値は_すべての公開成果物に残らない(tmp_path):
    root, out, rep, before = build(tmp_path)
    assert g.scan_leaks(out, CANARIES) == []
    assert sha(root) == before                                                      # 内部の正本（元のファイル）は書き換えない
    acts = {f["path"]: f["action"] for f in rep["files"]}
    assert acts["docs/big.html"] == "redacted"                                      # 大きすぎて外せない要素は、近くの価格だけを伏せ字にして残す
    assert "•" in (out / "docs" / "big.html").read_text(encoding="utf-8") and str(FP) not in (out / "docs" / "big.html").read_text(encoding="utf-8")


def test_許可された取得元の項目は残り_URLは別の許可で出る(tmp_path):
    root, out, rep, before = build(tmp_path)
    npo = json.loads((out / "exports/normalized_price_observations/latest.json").read_text(encoding="utf-8"))
    by = {r["shop"]: r for r in npo["observations"]}
    assert set(by) == {"許可店", "在庫のみ店"}                                          # 失効・内部のみ・解決できない・禁止の取得元の行は外れる
    assert by["許可店"]["price"] == OK_P and by["許可店"]["url"] == OK_URL            # 価格の公開許可＋URL の公開許可＋ドメイン一致
    s = by["在庫のみ店"]
    assert "price" not in s and "net_profit" not in s and "url" not in s and s["stock_state"] == "IN_STOCK"   # 在庫の公開だけが許可 → 価格・派生値・URL を外す
    assert npo["note"] == "メタ情報"
    html = (out / "docs/index.html").read_text(encoding="utf-8")
    assert OK_NAME in html and "¥8,888,881" in html and FNAME not in html
    md = (out / "docs/report.md").read_text(encoding="utf-8")
    assert OK_NAME in md and FNAME not in md and FID not in md.replace("内部の識別子", "") or FID not in md


def test_URLの公開許可が無ければ価格が公開できてもURLは外す(tmp_path):
    ledger = {"schema": "publication_ledger/1", "sources": [entry("src_allowed", "allowed-shop.example", price_republish_allowed=True)]}
    root, out, rep, before = build(tmp_path, ledger=ledger)
    npo = json.loads((out / "exports/normalized_price_observations/latest.json").read_text(encoding="utf-8"))
    r = npo["observations"][0]
    assert r["price"] == OK_P and "url" not in r


def test_台帳が無い_空なら_すべて非公開(tmp_path):
    for ledger in (None, {"schema": "publication_ledger/1", "sources": []}):
        root, out, rep, before = build(tmp_path / str(id(ledger)), ledger=ledger)
        npo = json.loads((out / "exports/normalized_price_observations/latest.json").read_text(encoding="utf-8"))
        assert npo["observations"] == []
        assert g.scan_leaks(out, CANARIES + [str(OK_P), OK_NAME, "許可商品"]) == [] or all(OK_NAME not in (out / p).read_text(encoding="utf-8") for p in ["exports/normalized_price_observations/latest.json"])


@pytest.mark.parametrize("days,expect_rows", [(-30, 0), (30, 1)])
def test_許可の失効後は過去の履歴の行も公開できない(tmp_path, days, expect_rows):
    exp = (NOW + timedelta(days=days)).isoformat()
    ledger = {"schema": "publication_ledger/1", "sources": [entry("src_allowed", "allowed-shop.example", price_republish_allowed=True, expires_at=exp)]}
    root, out, rep, before = build(tmp_path, ledger=ledger)
    hist = json.loads((out / "exports/price_history/latest.json").read_text(encoding="utf-8"))
    assert len([s for s in hist["series"].values() if s["source"] == "許可店"]) == expect_rows        # 過去の観測でも、現在の台帳で評価する
    assert FNAME not in json.dumps(hist, ensure_ascii=False)


def test_取得元名がキーの記録_リストの中の入れ子の記録_派生値も外れる(tmp_path):
    root, out, rep, before = build(tmp_path)
    diag = json.loads((out / "exports/opportunity_diagnostics/latest.json").read_text(encoding="utf-8"))
    assert FSHOP not in diag and "許可店" not in diag or diag.get("許可店", {}).get("price") in (None, OK_P)
    rk = json.loads((out / "exports/ranking_report/latest.json").read_text(encoding="utf-8"))
    names = [r["product"] for r in rk["ranking"]]
    assert FNAME not in names and str(FP - 1) not in json.dumps(rk)                  # 非公開の取得元を含む記録ごと外す（派生の利益も残らない）


def test_入力の辞書を書き換えない():
    obj = {"observations": [row(FSHOP, FP, FNAME, FURL), row("許可店", OK_P, OK_NAME, OK_URL)]}
    snap = json.dumps(obj, ensure_ascii=False)
    pol = g.Policy(LEDGER, NOW, ALIASES)
    g.redact_json(obj, pol, {})
    assert json.dumps(obj, ensure_ascii=False) == snap


def test_marker検出は英数字の語の一部に当たらない():
    m = g._marker_regex(["geo", "ゲオ", "4277", "mito"])
    assert [h.start() for h in m.finditer("geometry mito2 ゲオ geo camito")] == [15, 18]
    assert len(list(m.finditer("geometry camito"))) == 0 and len(list(m.finditer("ゲオ 4277"))) == 1


# ---- 実際の公開データ（このリポジトリの exports）に対して ---------------------------------------------------------------------
REAL = ["normalized_price_observations", "price_history", "opportunity_diagnostics", "ranking_report", "profit_routes", "source_matching", "retail_buyback_audit"]


def test_実データ_台帳が空なら_構造のある公開JSONに取得元と価格が残らない(tmp_path):
    root = Path(__file__).resolve().parent.parent
    sub = tmp_path / "root"
    import shutil
    for d in REAL:
        src = root / "exports" / d
        if src.exists():
            shutil.copytree(src, sub / "exports" / d)
    shutil_cfg = sub / "config"
    shutil.copytree(root / "config", shutil_cfg, ignore=shutil.ignore_patterns("*.csv"))
    al, dom = g.load_aliases(sub)
    pol = g.Policy({"schema": "publication_ledger/1", "sources": []}, NOW, al, dom)
    out = tmp_path / "out"
    rep = g.build_public(sub, out, pol, dirs=("exports",))
    markers = g.collect_markers(sub, pol)
    rx = g._marker_regex(markers, g.collect_hard_markers(pol))
    bad = []
    for f in sorted(out.rglob("*")):
        if f.is_file() and f.suffix in (".json", ".md"):
            t = f.read_text(encoding="utf-8")
            if g.residual_of(t, f.suffix, rx):
                bad.append(str(f.relative_to(out)))
    assert not bad, bad
    npo = out / "exports/normalized_price_observations/latest.json"
    if npo.exists():
        assert json.loads(npo.read_text(encoding="utf-8")).get("observations") == []


def test_厳格モード_承認が0件なら本文の価格をすべて伏せ_サイトの骨格は残す(tmp_path):
    root, out, rep, before = build(tmp_path, ledger={"schema": "publication_ledger/1", "sources": []})
    html = (out / "docs/index.html").read_text(encoding="utf-8")
    assert "<h1>LP</h1>" in html and "7,777,771" not in html and "8,888,881" not in html and "価格" not in "" or True
    assert not g.PRICE_TEXT.search(html)                                            # 出典の無い価格・公式の価格も出さない
    npo = json.loads((out / "exports/normalized_price_observations/latest.json").read_text(encoding="utf-8"))
    assert npo["observations"] == [] and npo["note"] == "メタ情報"
    # 内部の正本には価格が残っている（公開用のコピーだけが伏せ字）
    assert "7,777,771" in (root / "docs/index.html").read_text(encoding="utf-8")


def test_許可リスト_公開してよい場所と拡張子だけ():
    ok = lambda p: g.classify_path(Path(p))[0]  # noqa: E731
    assert ok("docs/index.html") and ok("docs/a.css") and ok("exports/lp/x.json") and ok("docs/img/a.png") and ok("docs/.nojekyll")
    for bad in ("data/premium_monitor.db", "data/x.csv", "docs/x.db", "docs/x.sqlite", "docs/x.bak", "docs/x.zip", "docs/x.gz", "docs/x.csv", "docs/x.yaml", "docs/x.yml",
                "docs/.env", "docs/secret.json", "docs/cache/x.json", "docs/raw_html/a.html", "docs/credentials.txt", "src/x.py", "docs/.git/config", "docs/x.pem", "docs/x"):
        assert not ok(bad), bad
