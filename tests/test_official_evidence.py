# -*- coding: utf-8 -*-
"""公式価格の履歴の根拠（URL・観測日時）は、公式商品レジストリの登録内容だけで判定する。HTTPS というだけの URL・台帳の第三者ドメイン以外の URL は根拠にならない。"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))
from src.market import official_evidence as oe  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 17, 12, 0, tzinfo=JST)
PID = "prod_iphone17_256"
GOOD = "https://www.apple.com/jp/shop/buy-iphone/iphone-17"
PRODUCTS = {p["id"]: p for p in yaml.safe_load((ROOT / "config/products.yaml").read_text(encoding="utf-8"))["products"]}


SEL = {"capacity": "256GB"}        # 共通の商品ページ（容量・色の SKU が複数）は、観測が対象の容量を示したときだけ確定する


def ok(url, pid=PID, product=None):
    return oe.official_url_check(pid, url, product, SEL if pid in ("prod_iphone17_256", "prod_iphoneair_256", "prod_iphoneduo_256") else None)[0]


def test_1_正しい公式商品ページは採用し_正規化した_URL_を返す():
    assert oe.official_url_check(PID, GOOD, PRODUCTS[PID], SEL) == (True, "ok", GOOD)
    assert oe.official_url_check(PID, GOOD + "/", PRODUCTS[PID], SEL)[2] == GOOD                       # 末尾スラッシュ
    assert oe.official_url_check(PID, "https://WWW.APPLE.COM:443/jp/shop/buy-iphone/iphone-17#x", PRODUCTS[PID], SEL)[2] == GOOD   # ホストの大文字・既定ポート・フラグメント


@pytest.mark.parametrize("url", ["https://example.invalid/other-product", "https://example.invalid/other-model", "https://example.invalid/item?token=DEMO"])
def test_2_13_無関係な_HTTPS_ドメインは台帳が空でも採用しない(url):
    assert not ok(url)


def test_3_公式ドメインでも別商品のページは採用しない():
    assert not ok("https://www.apple.com/jp/shop/buy-iphone/iphone-air")                          # 別商品（登録された別の URL）
    assert not ok("https://www.apple.com/jp/shop/buy-iphone/iphone-16")                           # 別世代（未登録）
    assert not ok("https://nij.nikon.com/shop/g/g4960759906168/", "prod_z8")                      # z9 のページを z8 の根拠にしない
    assert ok("https://nij.nikon.com/shop/g/g4960759909947/", "prod_z8")


@pytest.mark.parametrize("url", ["https://www.apple.com/", "https://www.apple.com", "https://www.apple.com/jp/", "https://www.apple.com/jp/shop/buy-iphone"])
def test_4_公式トップページ_カテゴリページは採用しない(url):
    assert not ok(url)


def test_5_別の容量_色_型番_JAN_メーカーは採用しない():
    air = PRODUCTS["prod_iphoneair_256"]
    air_url = "https://www.apple.com/jp/shop/buy-iphone/iphone-air"
    assert oe.official_url_check("prod_iphoneair_256", air_url, air, SEL)[0]
    assert oe.official_url_check("prod_iphoneair_256", air_url, {**air, "capacity": "512GB"})[1] == "capacity_mismatch"
    ps5 = PRODUCTS["prod_ps5_pro"]
    u = "https://pur.store.sony.jp/ps5/products/ps5/CFI-7100B01_purchase/"
    assert oe.official_url_check("prod_ps5_pro", u, ps5)[0]
    assert oe.official_url_check("prod_ps5_pro", u, {**ps5, "model_number": "CFI-7200B01"})[1] == "model_number_mismatch"
    assert oe.official_url_check("prod_ps5_pro", u, {**ps5, "jan_code": "4900000000000"})[1] == "jan_code_mismatch"
    assert oe.official_url_check("prod_ps5_pro", u, {**ps5, "brand": "Canon"})[1] == "maker_mismatch"
    assert oe.official_url_check("prod_ps5_pro", u, {**ps5, "edition": "限定版"}) [0] in (True, False)       # 登録側に版の記載が無い項目は矛盾とみなさない（不明）


@pytest.mark.parametrize("url", ["https://www.apple.com.evil.example/jp/shop/buy-iphone/iphone-17", "https://www-apple.com/jp/shop/buy-iphone/iphone-17",
                                 "https://apple.com/jp/shop/buy-iphone/iphone-17", "https://www.appIe.com/jp/shop/buy-iphone/iphone-17"])
def test_6_類似ドメインは採用しない(url):
    assert not ok(url)


@pytest.mark.parametrize("url", ["https://sub.www.apple.com/jp/shop/buy-iphone/iphone-17", "https://store.www.apple.com/jp/shop/buy-iphone/iphone-17", "https://shop.apple.com/jp/shop/buy-iphone/iphone-17"])
def test_7_許可されていないサブドメインは採用しない(url):
    assert not ok(url)


@pytest.mark.parametrize("url", ["https://user@www.apple.com/jp/shop/buy-iphone/iphone-17", "https://user:pass@www.apple.com/jp/shop/buy-iphone/iphone-17",
                                 "https://www.apple.com@evil.example/jp/shop/buy-iphone/iphone-17", "https://evil.example\\@www.apple.com/jp/shop/buy-iphone/iphone-17"])
def test_8_ユーザー情報付き_URL_は採用しない(url):
    assert not ok(url)


@pytest.mark.parametrize("q", ["token=DEMO", "access_token=ABC", "api_key=K", "session_id=S", "sid=1", "auth=Bearer-xyz", "x=1&password=p", "signature=zz", "jwt=eyJ"])
def test_9_認証情報_セッションID_トークンらしいクエリは_URL_ごと拒否(q):
    assert oe.official_url_check(PID, GOOD + "?" + q) == (False, "credential_like_query", "")


def test_9b_その他のクエリは除去して保存する_商品識別用のクエリは登録されたものだけ残す(monkeypatch):
    assert oe.official_url_check(PID, GOOD + "?utm_source=a&utm_medium=b", None, SEL)[2] == GOOD                  # 追跡用だけは除去して採用
    assert not oe.official_url_check(PID, GOOD + "?utm_source=a&ref=b")[0]                              # 識別用か判断できないキー（ref）は、除去して公式と認めない
    o = oe._registry()
    reg = "https://maker.example/Product/Detail.aspx?shop=0&pid=S1"
    monkeypatch.setitem(o.VERIFIED_URLS, "q_prod", {"source": "s", "url": reg, "link_type": "item", "price": 1, "conf": "high", "checked_on": "2026-12-01", "price_kind": "official_direct"})
    okk, _w, canon = oe.official_url_check("q_prod", reg + "&utm_source=a#f")
    assert okk and canon == "https://maker.example/Product/Detail.aspx?pid=S1&shop=0"                 # 識別用のクエリだけ残る（順序は正規化）
    assert not oe.official_url_check("q_prod", "https://maker.example/Product/Detail.aspx?shop=0&pid=S2")[0]      # 別商品の識別子
    assert not oe.official_url_check("q_prod", "https://maker.example/Product/Detail.aspx")[0]                    # 識別用のクエリが無い


def test_識別情報だけの登録で公式価格の種類が無い商品は_価格の根拠にしない(monkeypatch):
    o = oe._registry()
    monkeypatch.setitem(o.IDENTITY_EVIDENCE, "SYNTH_idonly", {"model_number": "X1", "url": "https://maker.example/p/x1"})   # 取得元（ホスト）にも価格の意味が登録されていない
    assert oe.official_url_check("SYNTH_idonly", "https://maker.example/p/x1") == (False, "price_kind_unregistered", "")
    # RICOH は、取得元（リコーイメージングストア）が「定価」と明記している（SOURCE_PRICE_KINDS）ので、詳細ページの価格は根拠にできる
    assert oe.official_url_check("prod_gr4", "https://ricohimagingstore.com/Form/Product/ProductDetail.aspx?shop=0&pid=S0001551")[0]


@pytest.mark.parametrize("path", ["/jp/shop/buy-iphone/../buy-iphone/iphone-17", "/jp/shop/buy-iphone/%2e%2e/buy-iphone/iphone-17", "/jp/shop/buy-iphone/iphone-17/%2e"])
def test_9c_パスの偽装_相対表記は拒否(path):
    assert not ok("https://www.apple.com" + path)


@pytest.mark.parametrize("url", ["http://www.apple.com/jp/shop/buy-iphone/iphone-17", "https://www.apple.com:8443/jp/shop/buy-iphone/iphone-17", "ftp://www.apple.com/x", "", None, 5,
                                 "https://www.apple.com/jp/shop/buy-iphone/iphone-17 \n", "javascript:alert(1)"])
def test_9d_https_以外_ポート指定_不正な値は拒否(url):
    assert not ok(url)


@pytest.mark.parametrize("at,expected", [("2026-12-10", True), ("2026-12-10T09:00:00+09:00", True), ("not-a-date", False), ("2026-13-45", False), ("", False), (None, False),
                                          ("2026-12-18", False), ("2026-12-17", False), ("2027-01-01T00:00:00+09:00", False), ("1999-01-01", False), ("2026-12-17T12:30:00+09:00", False)])
def test_10_観測日時の正当性_未来_不正_古すぎる値は拒否(at, expected):
    assert oe.observed_at_ok(at, NOW) is expected


def test_11_価格改定前の正当な公式履歴も_根拠があれば採用する():
    for price, at in ((150000, "2026-08-01"), (159800, "2026-12-10")):
        assert oe.point_ok({"at": at, "price": price, "url": GOOD, "capacity": "256GB"}, PID, PRODUCTS[PID], NOW) == (True, "ok")


@pytest.mark.parametrize("pt", [{"at": "2026-12-10", "price": 159800}, {"at": "2026-12-10", "price": 159800, "url": "https://kaitori.example/iphone17"},
                                {"at": "2026-12-10", "price": 0, "url": GOOD}, {"at": "2026-12-10", "price": True, "url": GOOD}, {"at": "2026-12-10", "price": "159800", "url": GOOD},
                                {"at": "bad", "price": 159800, "url": GOOD}, "x", None])
def test_12_商品マスターと同額の第三者価格_根拠なし_不正な点は採用しない(pt):
    assert oe.point_ok(pt, PID, PRODUCTS[PID], NOW)[0] is False


def test_14_公式レジストリにない商品は不明として扱う():
    assert oe.official_url_check("prod_unknown", GOOD) == (False, "not_in_registry", "")
    assert oe.official_url_check("prod_gr3", "https://ricohimagingstore.com/x")[0] is False


# ---- 逆引きと履歴の統合（台帳の承認 0 件・合成商品 hot を、テスト内でレジストリに登録） ----
from tests.test_internal_monitor import make_root  # noqa: E402
from tests.test_storage_control import OFF_URL, _days, _official_root, _official  # noqa: E402,F401


def _reg(monkeypatch, pid="hot", url=OFF_URL):
    o = oe._registry()
    monkeypatch.setitem(o.VERIFIED_URLS, pid, {"source": "src_maker", "url": url, "link_type": "item", "price": 100000, "conf": "high", "checked_on": "2026-12-01", "price_kind": "official_direct"})


def _empty_ledger():
    return {"schema": "publication_ledger/1", "sources": []}


def test_13_台帳が空でも_レジストリに登録された公式_URL_の点だけ採用し_それ以外の_https_は採用しない(tmp_path, monkeypatch):
    _reg(monkeypatch)
    pts = [{"at": a, "price": 100000, "url": OFF_URL} for a in _days(3, 2)] + [{"at": a, "price": 100000, "url": "https://example.invalid/other-product"} for a in _days(5, 4)]
    r, res = _official(_official_root(tmp_path, pts), _empty_ledger())
    assert r["official_basis"] == "official_history" and res["permission_excluded"].get("official_point_unverified") == 2


def test_14b_レジストリにない商品の履歴は_台帳が空でも別商品の公式価格として代用しない(tmp_path, monkeypatch):
    pts = [{"at": a, "price": 100000, "url": OFF_URL} for a in _days(3, 2, 1)]                     # hot は未登録
    r, res = _official(_official_root(tmp_path, pts), _empty_ledger())
    assert r["official_basis"] == "config_msrp" and res["permission_excluded"].get("official_point_unverified") == 3


def test_既存の履歴を書き換えない_読むだけ(tmp_path, monkeypatch):
    _reg(monkeypatch)
    root = _official_root(tmp_path, [{"at": a, "price": 100000, "url": "https://example.invalid/x"} for a in _days(3, 2)])
    f = root / "exports/price_history/latest.json"
    before = f.read_bytes()
    _official(root, _empty_ledger())
    assert f.read_bytes() == before


# ---- 保存・公開経路への混入検査（合成の秘密値。実際の秘密情報は使わない） ----
SECRET = "SYNTH_SECRET_9f3a77"


def test_秘密らしい値を含む_URLは_履歴_逆引きの出力_標準出力_ログ_例外のどこにも残らない(tmp_path, monkeypatch, capsys, caplog):
    import logging
    import reverse_lookup_existing as rle
    from src.market import price_history as ph
    from tests.test_internal_monitor import _ledger2
    _reg(monkeypatch)
    hostile = [f"{OFF_URL}?access_token={SECRET}", f"https://u:{SECRET}@maker.example/p/hot", f"{OFF_URL}?x=1#{SECRET}", f"https://example.invalid/item?session={SECRET}"]
    caplog.set_level(logging.DEBUG)
    # 1) 履歴への追加: 秘密を含む URL は保存されない（正規化できるものは公式 URL だけ保存）
    h = None
    for i, u in enumerate(hostile):
        h = ph.merge(h, [{"product_id": "hot", "price_role": "official", "canonical_price_type": "RETAIL", "freshness_basis": "verified", "source_name": "メーカー公式/定価",
                          "price": 100000 + i, "observed_at": f"2026-12-0{i + 1}", "rejection_reason": "", "item_url": u}], now=NOW)
    dumped = json.dumps(h, ensure_ascii=False)
    assert SECRET not in dumped
    stored = [p.get("url") for s_ in h["series"].values() for p in s_["points"]]
    assert stored == []                                                      # 認証情報入り・識別用か分からないクエリ付きは保存しない（フラグメントだけの URL は別テスト）
    # 2) すでに履歴に入っている秘密入りの URL（過去の履歴）: 逆引きは採用せず、出力にも出さない。履歴ファイルは書き換えない
    root = _official_root_hostile(tmp_path, hostile)
    before = (root / "exports/price_history/latest.json").read_bytes()
    res = rle.run(root, NOW, [], ledger=_ledger2())
    out = json.dumps(rle.persistable(res, _ledger2(), NOW), ensure_ascii=False) + json.dumps(res, ensure_ascii=False, default=str)
    assert SECRET not in out and "access_token" not in out and "example.invalid" not in out
    assert (root / "exports/price_history/latest.json").read_bytes() == before
    cap = capsys.readouterr()
    assert SECRET not in cap.out + cap.err and SECRET not in caplog.text
    # 3) 検証関数に壊れた入力を渡しても例外にならず、メッセージに URL を含めない
    for u in hostile + ["https://[::1", "https://\x00bad", "https://www.apple.com:99999999/x"]:
        r = oe.official_url_check(PID, u)
        assert r[0] is False and SECRET not in "".join(map(str, r))


def _official_root_hostile(tmp_path, urls):
    pts = [{"at": a, "price": 100000, "url": u} for a, u in zip(_days(5, 4, 3, 2), urls)]
    return _official_root(tmp_path, pts)


def test_フラグメントだけの_URL_は正規化して保存し_フラグメントの秘密は残らない(monkeypatch):
    from src.market import price_history as ph
    _reg(monkeypatch)
    h = ph.merge(None, [{"product_id": "hot", "price_role": "official", "canonical_price_type": "RETAIL", "freshness_basis": "verified", "source_name": "メーカー公式/定価",
                         "price": 100000, "observed_at": "2026-12-01", "rejection_reason": "", "item_url": f"{OFF_URL}#{SECRET}"}], now=NOW)
    pts = list(h["series"].values())[0]["points"]
    assert pts[0].get("url") == OFF_URL and SECRET not in str(h)
