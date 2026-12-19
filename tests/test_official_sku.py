# -*- coding: utf-8 -*-
"""公式 URL の SKU・部品番号・項目名の正規化・商品 ID の照合・共通商品ページの確定ルール・履歴の根拠（basis）。

意味の違う項目は統合しない: 型番(model_number)・モデル名(model_name)・SKU/部品番号(sku)・販売店の商品コード(code)。
同じ意味の別名（capacity と storage、sku と part_number）が矛盾したら採用しない。
登録された正規 SKU（variant_skus。色違い）は、対象商品の範囲内として扱う。容量違い・別世代・別モデル・別地域・別セットは採用しない。
"""
import json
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
P17 = "prod_iphone17_256"
U17 = "https://www.apple.com/jp/shop/buy-iphone/iphone-17"
APPLE = {pid: reg.VERIFIED_URLS[pid]["url"] for pid in ("prod_iphone17_256", "prod_iphoneair_256", "prod_iphoneduo_256", "prod_airpods_pro3")}


def a(pid, url, obs=None, product=None):
    return oe.official_url_assess(pid, url, product, obs)


# ── Codex 指摘 1: 正しい登録済み SKU ──
def test_正しい登録済みSKUは_sku_でも_part_number_でも採用する():
    for key in ("sku", "part_number"):
        r = a(P17, U17, {key: "MG674J/A"})
        assert r["ok"] and r["status"] == "confirmed", (key, r)
    assert a(P17, U17, {"sku": "mg674j/a"})["ok"]                      # 大文字小文字・区切りの違いは吸収


def test_登録された色違いのSKUも対象商品の範囲内():
    for sku in ("MG684J/A", "MG694J/A", "MG6A4J/A", "MG6C4J/A"):
        assert a(P17, U17, {"sku": sku, "color": reg.IDENTITY_EVIDENCE[P17]["variant_skus"][sku][1]})["ok"], sku


def test_色違いのSKUでも_観測の色がSKUの色と違えば採用しない():
    assert a(P17, U17, {"sku": "MG674J/A", "color": "White"})["reason"] == "sku_color_mismatch"


def test_誤った_未登録_別商品のSKUは採用しない():
    assert a(P17, U17, {"sku": "MG274J/A"})["reason"] == "sku_mismatch"          # iPhone Air の SKU
    assert a(P17, U17, {"part_number": "ZZ999J/A"})["reason"] == "sku_mismatch"  # 未登録
    assert a("prod_iphoneair_256", APPLE["prod_iphoneair_256"], {"sku": "MG674J/A"})["reason"] == "sku_mismatch"


def test_容量違いはSKUがあっても採用しない(monkeypatch):
    assert a(P17, U17, {"sku": "MG674J/A", "capacity": "512GB"})["reason"] in ("capacity_mismatch", "sku_capacity_mismatch")
    ev = {**reg.IDENTITY_EVIDENCE[P17], "variant_skus": {**reg.IDENTITY_EVIDENCE[P17]["variant_skus"], "MGXX4J/A": ("512GB", "Black", 1)}}
    monkeypatch.setitem(reg.IDENTITY_EVIDENCE, P17, ev)                           # 登録の SKU が 512GB でも、256GB の商品の範囲外
    assert a(P17, U17, {"sku": "MGXX4J/A"})["reason"] == "sku_capacity_mismatch"


# ── Codex 指摘 2: 項目名による判定の不一致 ──
@pytest.mark.parametrize("key", ["capacity", "storage", "storage_capacity"])
def test_容量の別名は同じ意味として照合する_512GBは全部拒否(key):
    assert a(P17, U17, {key: "512GB"})["reason"] == "capacity_mismatch"
    assert a(P17, U17, {key: "256GB"})["ok"]


def test_storageとcapacityが矛盾したら採用しない():
    r = a(P17, U17, {"storage": "512GB", "capacity": "256GB"})
    assert (r["ok"], r["reason"]) == (False, "capacity_conflict")
    assert a(P17, U17 + "?storage=512GB&capacity=256GB")["reason"] in ("identity_query_conflict", "identity_query_mismatch")
    assert a(P17, U17 + "?storage=512GB")["reason"] == "identity_query_mismatch"
    assert a(P17, U17 + "?storage=256GB", {"capacity": "256GB"})["ok"]


def test_skuとpart_numberが矛盾したら採用しない():
    assert a(P17, U17, {"sku": "MG674J/A", "part_number": "MG684J/A"})["reason"] == "sku_conflict"


def test_型番とSKUの矛盾():
    ap = APPLE["prod_airpods_pro3"]
    assert a("prod_airpods_pro3", ap, {"model_number": "MFHP4J/A", "sku": "MFHP4J/A"})["ok"]                     # AirPods は部品番号が型番欄
    r = a("prod_airpods_pro3", ap, {"model_number": "MFHP4J/A", "sku": "MFHP4J/B"})
    assert not r["ok"] and r["reason"] in ("sku_conflict", "sku_mismatch", "model_sku_conflict")


def test_意味の違う項目は統合しない_モデル名は型番ではなく_型番はSKUではない():
    assert a(P17, U17, {"model": "iPhone 17", "capacity": "256GB"})["ok"]                              # model = モデル名（型番ではない）
    assert a(P17, U17, {"model": "iPhone 17 Pro", "capacity": "256GB"})["reason"] == "model_name_mismatch"
    assert a(P17, U17, {"model_number": "MG674J/A"})["reason"] == "model_number_unverifiable"   # SKU を型番欄に入れても型番として照合しない
    assert a("prod_gr4_hdf", "https://ricohimagingstore.com/Form/Product/ProductList.aspx?shop=0&cat=002010", {"sku": "S0001566"})["status"] != "confirmed"   # 販売店の商品コード(code)を SKU 欄に入れても行の確定にはならない（統合しない）


# ── Codex 指摘 3: 商品 ID の不一致 ──
def test_商品マスターのidが違えば拒否する():
    assert a(P17, U17, {"capacity": "256GB"}, {"id": "another_product", "name": "iPhone 17 256GB", "brand": "Apple"})["reason"] == "product_id_mismatch"
    assert a(P17, U17, {"capacity": "256GB"}, {"id": P17, "name": "iPhone 17 256GB", "brand": "Apple"})["ok"]


def test_観測の商品IDが違えば拒否_IDが無い既存データは他の根拠で判定する():
    assert a(P17, U17, {"capacity": "256GB", "product_id": "prod_iphoneair_256"})["reason"] == "product_id_mismatch"
    assert a(P17, U17, {"capacity": "256GB", "product_id": P17})["ok"]
    # id の無い商品マスターは、名前・ブランド・容量などの他の根拠が一致するときだけ
    assert a(P17, U17, {"capacity": "256GB"}, {"name": "iPhone 17 256GB SIMフリー", "brand": "Apple"})["ok"]
    assert a(P17, U17, {"capacity": "256GB"}, {"name": "iPhone 17 Pro 256GB", "brand": "Apple"})["reason"] == "model_name_mismatch"
    assert a(P17, U17, {"capacity": "256GB"}, {"name": "iPhone 17 Pro Max 256GB", "brand": "Apple"})["reason"] == "model_name_mismatch"


# ── 別モデル・別地域・本体とセット ──
def test_別モデル_別地域_セット_型番違い():
    assert not a(P17, APPLE["prod_iphoneair_256"], {"capacity": "256GB"})["ok"]                    # 別モデルの URL
    assert a(P17, U17, {"capacity": "256GB", "region": "US"})["reason"] == "region_mismatch"
    assert a(P17, U17, {"capacity": "256GB", "region": "日本"})["ok"]
    sw = "https://store-jp.nintendo.com/item/hardware-accessory/VM_BEE_S_KB6CA"
    assert a("prod_switch2", sw, {"bundle": "マリオカート ワールド セット"})["reason"] == "bundle_mismatch"
    assert a("prod_switch2", sw, {"bundle": "本体のみ"})["ok"]
    assert a("prod_switch2", sw, {"jan_code": "4902370553025"})["reason"] == "jan_code_mismatch"


# ── Codex 指摘 4: 同一 URL で複数 SKU を売る共通ページ ──
def test_対象SKUが選択されていない共通ページは_公式URLが一致しても確定しない():
    r = a(P17, U17)
    assert (r["ok"], r["status"], r["reason"]) == (False, "reference", "sku_unselected")
    assert oe.multi_sku_page(P17) and not oe.multi_sku_page("prod_z8")
    assert a("prod_z8", "https://nij.nikon.com/shop/g/g4960759909947/")["ok"]                      # 1 商品 1 ページなら URL で確定できる


def test_同一ページの複数SKUは_対象行を決められないので_確定しない():
    r = a(P17, U17, {"sku": ["MG674J/A", "MG684J/A"]})
    assert (r["ok"], r["status"], r["reason"]) == (False, "reference", "sku_ambiguous")


@pytest.mark.parametrize("pid", ["prod_iphone17_256", "prod_iphoneair_256", "prod_iphoneduo_256"])
def test_Apple登録商品の全SKUが採用され_容量は対象のものだけ(pid):
    for sku, (cap, color, _p) in reg.IDENTITY_EVIDENCE[pid]["variant_skus"].items():
        assert a(pid, APPLE[pid], {"sku": sku, "capacity": cap, "color": color})["ok"], sku
        assert a(pid, APPLE[pid], {"sku": sku, "capacity": "512GB"})["reason"] in ("capacity_mismatch", "sku_capacity_mismatch")


def test_AirPods_Pro3_は部品番号で確定_誤りは拒否():
    assert a("prod_airpods_pro3", APPLE["prod_airpods_pro3"])["ok"]
    assert a("prod_airpods_pro3", APPLE["prod_airpods_pro3"], {"sku": "MFHP4J/A"})["ok"]
    assert a("prod_airpods_pro3", APPLE["prod_airpods_pro3"], {"sku": "MFHQ4J/A"})["reason"] == "sku_mismatch"


# ── Codex 指摘 5: 履歴（保存→再読込→変動→逆引き→LP）──
def obs(price, at, url=None, **extra):
    o = {"product_id": P17, "price_role": "official", "canonical_price_type": "RETAIL", "freshness_basis": "verified", "source_name": "メーカー公式/定価",
         "price": price, "observed_at": at, "rejection_reason": ""}
    if url:
        o["item_url"] = url
    return {**o, **extra}


def roundtrip(h):
    return json.loads(json.dumps(h, ensure_ascii=False))


def pts(h):
    return [p for s in h["series"].values() for p in s["points"]]


def test_URLなしの価格点は_レジストリと同じ価格のときだけregistry_それ以外はreference():
    h = ph.merge(None, [obs(159800, "2026-12-01"), obs(150000, "2026-12-02")], now=NOW)
    assert [p["basis"] for p in pts(h)] == ["registry", "reference"]
    assert all("url" not in p for p in pts(h))


def test_公式URLの検証に失敗した観測は保存しない_選択されていない共通ページは参考として保存():
    assert not ph.merge(None, [obs(1, "2026-12-01", "https://example.invalid/x")], now=NOW)["series"]
    h = ph.merge(None, [obs(159800, "2026-12-01", U17)], now=NOW)                        # URL は公式だが SKU が未選択
    assert [(p["basis"], "url" in p) for p in pts(h)] == [("reference", False)]
    h = ph.merge(None, [obs(159800, "2026-12-01", U17, sku="MG674J/A")], now=NOW)
    assert [(p["basis"], p["url"]) for p in pts(h)] == [("verified", U17)]


def test_価格変動は確定済みの点どうしだけ_参考の点は通常の価格として扱わない():
    # 確定（URL + SKU）2 点の変動は出る
    h = ph.merge(None, [obs(159800, "2026-12-01", U17, sku="MG674J/A"), obs(169800, "2026-12-05", U17, sku="MG674J/A")], now=NOW)
    ch = ph.changes(roundtrip(h), P17)
    assert len(ch) == 1 and (ch[0]["before"], ch[0]["after"]) == (159800, 169800) and "basis" not in ch[0]
    # 根拠の無い点（参考）が間に入った変動は、通常の変動に含めない
    h = ph.merge(None, [obs(159800, "2026-12-01", U17, sku="MG674J/A"), obs(99999, "2026-12-05")], now=NOW)
    assert ph.changes(roundtrip(h), P17) == []
    weak = ph.changes(roundtrip(h), P17, include_reference=True)
    assert len(weak) == 1 and weak[0]["basis"] == "reference"


def test_旧形式の履歴点_basisなし_は読むときに判定し直す_ファイルは書き換えない():
    old = {"series": {f"{P17}|retail|メーカー公式/定価": {"product_id": P17, "kind": "retail", "source": "メーカー公式/定価",
           "points": [{"at": "2026-12-01", "price": 159800}, {"at": "2026-12-05", "price": 88888}]}}}
    before = json.dumps(old, sort_keys=True)
    assert ph.basis_of(P17, "retail", old["series"][next(iter(old["series"]))]["points"][0]) == "registry"
    assert ph.basis_of(P17, "retail", old["series"][next(iter(old["series"]))]["points"][1]) == "reference"
    assert ph.changes(old, P17) == [] and json.dumps(old, sort_keys=True) == before
    assert ph.basis_of(P17, "buyback", {"price": 1}) == ""                                # 買取などは対象外


def test_通常経路_観測_履歴保存_再読込_変動_LPの変化_逆引き(tmp_path):
    import yaml  # noqa: F401
    from src.content.ui import product_detail as pd
    h = ph.merge(None, [obs(159800, "2026-12-01", U17, sku="MG674J/A"), obs(169800, "2026-12-10", U17, sku="MG674J/A"), obs(77777, "2026-12-12")], now=NOW)
    f = tmp_path / "price_history.json"
    f.write_text(json.dumps(h, ensure_ascii=False), encoding="utf-8")
    h2 = json.loads(f.read_text(encoding="utf-8"))                                       # 保存→再読込
    lp = pd._changes(P17, h2, None, [], NOW)                                              # LP の「最近の変化」
    assert [(c["before"], c["after"]) for c in lp if c["type"] == "OFFICIAL_PRICE_CHANGE"] == [("¥159,800", "¥169,800")]
    assert all("77,777" not in json.dumps(c) for c in lp)                                  # 根拠の無い価格は LP の変化に出ない
    # 逆引き: 検証できる URL を持つ点だけが公式価格の履歴として採用される
    assert [oe.point_ok({**p, "sku": "MG674J/A"}, P17, None, NOW)[0] for p in pts(h2)] == [True, True, False]


def test_保存許可が必要な種類は_根拠不足の参考としても保存できない_公式以外の価格は公式の系列に入らない():
    third = {**obs(159800, "2026-12-01", "https://third-party-shop.example/iphone17"), "source_name": "第三者店"}
    assert not ph.merge(None, [third], now=NOW)["series"]                                # 第三者の URL を公式定価として保存しない（参考にもしない）
    nonofficial = {**obs(159800, "2026-12-01"), "price_role": "buy", "canonical_price_type": "RETAIL"}
    assert not any(s["kind"] == "retail" for s in ph.merge(None, [nonofficial], now=NOW)["series"].values())
