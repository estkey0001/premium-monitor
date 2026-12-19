# -*- coding: utf-8 -*-
"""公式 URL の商品識別（容量・色・世代・型番・コード・版・セット）の検証。

追跡用のクエリ（utm_* など）は除去してよいが、商品を決めるクエリ（容量・色・型番など）は除去して公式と認めない。
食い違い・重複・照合先なし・識別用か分からないキーは拒否する。一覧ページの価格は、観測が対象商品の行（商品コード）を示すまで「参考」。
注意: 実際の公式サイトが使うクエリ（登録 URL にある RICOH の shop・pid・cat）と、合成テスト用のキー（SYNTH_ を付けたもの・
capacity=512GB など）は区別している。合成のキーが実サイトで使われているとは主張しない。
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.market import official_evidence as oe  # noqa: E402
from src.market import official_registry as reg  # noqa: E402
from src.market import price_history as ph  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 17, 12, 0, tzinfo=JST)
A17 = "https://www.apple.com/jp/shop/buy-iphone/iphone-17"
RICOH_LIST = "https://ricohimagingstore.com/Form/Product/ProductList.aspx?shop=0&cat=002010"
RICOH_DETAIL = "https://ricohimagingstore.com/Form/Product/ProductDetail.aspx?shop=0&pid=S0001551"


MULTI = ("prod_iphone17_256", "prod_iphoneair_256", "prod_iphoneduo_256")


def assess(pid, url, product=None, obs=None, sel=True):
    """sel=True: 共通の商品ページ（複数 SKU）では、観測が対象の容量を示した状態で評価する（URL・商品側の検証を単独で試すため）。
    sel=False: 何も選択していない観測（共通ページの確定ルールを試す）。"""
    if sel and obs is None and pid in MULTI:
        obs = {"capacity": "256GB"}
    return oe.official_url_assess(pid, url, product, obs)


# 1. iPhone 256GB と 512GB
def test_1_容量クエリが512GBなら256GBの商品として採用しない():
    a = assess("prod_iphone17_256", A17 + "?capacity=512GB")                      # Codex が再現した合成 URL
    assert not a["ok"] and a["reason"] == "identity_query_mismatch" and a["url"] == ""
    assert not oe.official_url_check("prod_iphone17_256", A17 + "?capacity=512GB")[0]


def test_1_容量クエリが256GBなら採用し_正規化URLに容量を残す():
    a = assess("prod_iphone17_256", A17 + "?capacity=256gb")
    assert a["ok"] and a["url"] == A17 + "?capacity=256gb"
    assert assess("prod_iphone17_256", A17 + "?storage=256 GB".replace(" ", ""))["ok"]


def test_1_512GBの商品に256GBの登録ページを当てない(monkeypatch):
    monkeypatch.setitem(reg.VERIFIED_URLS, "SYNTH_p512", {"source": "src_apple_jp", "url": A17, "link_type": "item", "price": 1, "conf": "high", "checked_on": "2026-10-08", "price_kind": "official_direct"})
    monkeypatch.setitem(reg.OFFICIAL_DIRECT_OFFERS, "SYNTH_p512", {"url": A17, "capacity": "512GB"})
    p = {"id": "SYNTH_p512", "name": "iPhone 17 512GB", "brand": "Apple"}
    assert assess("SYNTH_p512", A17 + "?capacity=256GB", p, {"capacity": "512GB"})["reason"] == "identity_query_mismatch"
    assert assess("SYNTH_p512", A17 + "?capacity=512GB", p, {"capacity": "512GB"})["ok"]
    assert assess("prod_iphone17_256", A17, {"id": "prod_iphone17_256", "name": "iPhone 17 512GB", "brand": "Apple"})["reason"] == "capacity_mismatch"


# 2. Pro と Pro Max
@pytest.mark.parametrize("pid,url", [("prod_iphone17_256", "https://www.apple.com/jp/shop/buy-iphone/iphone-17-pro"),
                                     ("prod_iphone17_256", "https://www.apple.com/jp/shop/buy-iphone/iphone-17-pro-max"),
                                     ("prod_iphone17pro_256", A17), ("prod_iphone17pm_256", "https://www.apple.com/jp/shop/buy-iphone/iphone-17-pro")])
def test_2_ProとPro_Maxを取り違えない(pid, url):
    assert not assess(pid, url)["ok"]


# 3. 色違い
def test_3_色クエリは商品マスターの色と一致するときだけ(monkeypatch):
    assert assess("prod_iphone17_256", A17 + "?color=black")["ok"]                                          # 登録された色違いの SKU の色の範囲（Black）
    assert assess("prod_iphone17_256", A17 + "?color=red")["reason"] == "identity_query_mismatch"         # 登録された色の範囲外
    assert assess("prod_airpods_pro3", "https://www.apple.com/jp/shop/buy-airpods/airpods-pro-3?color=black")["reason"] == "identity_query_unverifiable"   # 色の照合先が無い → 公式と認めない
    monkeypatch.setitem(reg.IDENTITY_EVIDENCE, "prod_iphone17_256", {**reg.IDENTITY_EVIDENCE["prod_iphone17_256"], "color": "Black"})
    assert assess("prod_iphone17_256", A17 + "?color=white")["reason"] == "identity_query_mismatch"
    assert assess("prod_iphone17_256", A17 + "?color=black")["ok"]
    assert assess("prod_iphone17_256", A17, {"id": "prod_iphone17_256", "name": "iPhone 17 256GB", "brand": "Apple", "color": "Red"})["reason"] == "color_mismatch"


# 4. 国内版と海外版
def test_4_海外版や並行輸入の商品は国内向けの登録ページを根拠にしない():
    base = "https://pur.store.sony.jp/ps5/products/ps5/CFI-7100B01_purchase/"
    assert assess("prod_ps5_pro", base, {"id": "prod_ps5_pro", "name": "PlayStation 5 Pro 海外版", "brand": "Sony"})["reason"] == "region_mismatch"
    assert assess("prod_ps5_pro", base, {"id": "prod_ps5_pro", "name": "PlayStation 5 Pro", "brand": "Sony"})["ok"]
    assert assess("prod_ps5_pro", base, {"id": "prod_ps5_pro", "name": "PS5 Pro", "brand": "Sony", "model_number": "CFI-7100B00"})["reason"] == "model_number_mismatch"


# 5. Switch 2 本体とセット
def test_5_Switch2のセット商品を本体の登録ページで採用しない():
    base = "https://store-jp.nintendo.com/item/hardware-accessory/VM_BEE_S_KB6CA"
    assert assess("prod_switch2", base, {"id": "prod_switch2", "name": "Nintendo Switch 2 マリオカート ワールド セット", "brand": "Nintendo"})["reason"] == "bundle_mismatch"
    assert assess("prod_switch2_mk", base)["reason"] == "not_in_registry"
    assert assess("prod_switch2", base, {"id": "prod_switch2", "name": "Nintendo Switch 2 本体", "brand": "Nintendo"})["ok"]


# 6. GR IV 通常版と HDF 版（一覧ページ）
def test_6_GR_IV_と_HDF_は商品コードで区別し_一覧ページは行を示すまで参考():
    a = assess("prod_gr4_hdf", RICOH_LIST)
    assert (a["ok"], a["status"], a["reason"]) == (False, "reference", "row_unidentified")
    assert assess("prod_gr4_hdf", RICOH_LIST, None, {"product_code": "S0001566"})["ok"]
    assert assess("prod_gr4_hdf", RICOH_LIST, None, {"product_code": "S0001551"})["reason"] == "product_code_mismatch"     # 通常版の行
    assert assess("prod_gr4_mono", RICOH_LIST, None, {"product_code": "S0001566"})["reason"] == "product_code_mismatch"    # HDF の行
    assert assess("prod_gr4_mono", RICOH_LIST, None, {"product_code": "S0001580"})["ok"]
    assert assess("prod_gr4", RICOH_DETAIL)["ok"]                                                                          # 詳細ページ（pid が商品コード）
    assert assess("prod_gr4_hdf", RICOH_DETAIL)["reason"] in ("identity_query_mismatch", "not_registered_url")             # 通常版の詳細ページは HDF の根拠にならない


# 7. カメラ本体とレンズキット
def test_7_レンズキットの観測を本体のみの登録ページで採用しない():
    z8 = "https://nij.nikon.com/shop/g/g4960759909947/"
    assert assess("prod_z8", z8, {"id": "prod_z8", "name": "Nikon Z8 レンズキット", "brand": "Nikon"})["reason"] == "bundle_mismatch"
    assert assess("prod_z8", z8, None, {"bundle": "レンズキット"})["reason"] == "bundle_mismatch"
    assert assess("prod_z8", z8, None, {"bundle": "ボディーのみ"})["ok"]


# 8. 同一 URL 内の複数 SKU
def test_8_同じページに複数のSKUがあるときは曖昧として拒否する():
    assert assess("prod_z8", "https://nij.nikon.com/shop/g/g4960759909947/", None, {"sku": ["A1", "B2"]})["reason"] == "sku_ambiguous"
    assert assess("prod_ps5_pro", "https://pur.store.sony.jp/ps5/products/ps5/CFI-7100B01_purchase/", None, {"model_number": ["CFI-7100B01", "CFI-7100B02"]})["reason"] == "model_number_ambiguous"
    assert assess("prod_ps5_pro", "https://pur.store.sony.jp/ps5/products/ps5/CFI-7100B01_purchase/", None, {"jan_code": "4948872417075"})["ok"]
    assert assess("prod_ps5_pro", "https://pur.store.sony.jp/ps5/products/ps5/CFI-7100B01_purchase/", None, {"jan_code": "4948872417999"})["reason"] == "jan_code_mismatch"


# 9. 正常な追跡用クエリ
def test_9_追跡用クエリは除去して採用する():
    a = assess("prod_iphone17_256", A17 + "?utm_source=mail&utm_medium=x&gclid=1&fbclid=2&cid=aos-jp-1")
    assert a["ok"] and a["url"] == A17 and a["status"] == "confirmed"
    assert assess("prod_iphone17_256", A17 + "?utm_source=a&utm_source=b")["ok"]                                          # 追跡用の重複は識別に影響しない


# 10. 重複した識別クエリ
@pytest.mark.parametrize("q", ["?capacity=256GB&capacity=256GB", "?capacity=256GB&capacity=512GB", "?capacity=512GB&capacity=256GB"])
def test_10_重複した識別クエリは値が同じでも矛盾でも拒否する(q):
    assert assess("prod_iphone17_256", A17 + q)["reason"] == "duplicate_query_key"


def test_10_登録URLの識別キーの重複も拒否する():
    assert assess("prod_gr4", RICOH_DETAIL + "&pid=S0001551")["reason"] == "duplicate_query_key"
    assert assess("prod_gr4", RICOH_DETAIL + "&pid=S0001566")["reason"] == "duplicate_query_key"


# 11. 商品マスターとの不一致
@pytest.mark.parametrize("product,reason", [({"brand": "Sony", "name": "iPhone 17 256GB"}, "maker_mismatch"),
                                            ({"brand": "Apple", "name": "iPhone 17 256GB", "model_number": "XX"}, None),
                                            ({"brand": "Apple", "name": "iPhone 17 512GB"}, "capacity_mismatch"),
                                            ({"brand": "Apple", "name": "iPhone 17 1TB", "capacity": "1TB"}, "capacity_mismatch")])
def test_11_商品マスターと登録内容が食い違えば拒否する(product, reason):
    a = assess("prod_iphone17_256", A17, product)
    if reason is None:
        assert a["ok"]                                                    # 登録側に型番が無い項目は矛盾とみなさない
    else:
        assert a["reason"] == reason and not a["ok"]


def test_11_型番とJANがマスターと違えば拒否する():
    z8 = "https://nij.nikon.com/shop/g/g4960759909947/"
    assert assess("prod_z8", z8, {"brand": "Nikon", "name": "Z8", "model_number": "Z9"})["reason"] == "model_number_mismatch"
    assert assess("prod_z8", z8, {"brand": "Nikon", "name": "Z8", "jan_code": "4960759900000"})["reason"] == "jan_code_mismatch"


# 12. 不明な商品識別情報
@pytest.mark.parametrize("q", ["?foo=bar", "?SYNTH_variant=x", "?x=1&utm_source=a", "?sku=ZZZ", "?edition=limited", "?pid=S0001551"])
def test_12_識別用か判断できないクエリは除去して公式と認めない(q):
    a = assess("prod_iphone17_256", A17 + q)
    assert not a["ok"] and a["url"] == ""
    assert a["reason"] in ("unknown_query_key", "identity_query_unverifiable", "identity_query_mismatch")


def test_12_レジストリに無い商品_URLだけでは決められない():
    assert assess("SYNTH_unknown", A17)["reason"] == "not_in_registry"
    assert assess("", A17)["reason"] == "not_in_registry"


# ── 保存側（price_history）──
def _obs(url, **extra):
    extra = {"capacity": "256GB", **extra}
    return {"product_id": "prod_iphone17_256", "source_name": "公式", "price_role": "official", "canonical_price_type": "RETAIL", "freshness_basis": "verified",
            "price": 159800, "observed_at": "2026-12-07", "item_url": url, **extra}


def _point(url, **extra):
    h = ph.merge(None, [_obs(url, **extra)], now=NOW)
    pts = next(iter(h["series"].values()))["points"]
    return pts[0]


def _no_point(url, **extra):
    return not ph.merge(None, [_obs(url, **extra)], now=NOW)["series"]


def test_保存_512GBクエリのURLは価格点ごと保存しない_256GBと追跡用除去は正規化して保存する():
    assert _no_point(A17 + "?capacity=512GB")
    assert _point(A17 + "?capacity=256GB&utm_source=x")["url"] == A17 + "?capacity=256GB"
    assert _point(A17 + "?utm_campaign=y")["url"] == A17
    assert _no_point(A17 + "?foo=1")
    assert _no_point(A17 + "?capacity=256GB&capacity=256GB")


def test_保存_観測の識別情報が矛盾すれば保存しない():
    assert _no_point(A17, capacity="512GB")
    assert _point(A17, capacity="256GB")["url"] == A17
    assert "url" not in _point(A17, sku=["MG674J/A", "MG684J/A"])            # 複数 SKU が同時に含まれ、対象行を決められない: 参考（URL なし）
    assert _point(A17, sku=["MG674J/A", "MG684J/A"])["basis"] == "reference"


def test_保存_判定_採用側も同じ判定():
    pt = {"at": "2026-12-07", "price": 159800, "url": A17 + "?capacity=512GB"}
    assert oe.point_ok(pt, "prod_iphone17_256", None, NOW) == (False, "identity_query_mismatch")
    assert oe.point_ok({**pt, "url": A17, "capacity": "256GB"}, "prod_iphone17_256", None, NOW)[0]
