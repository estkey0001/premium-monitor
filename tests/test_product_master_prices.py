# -*- coding: utf-8 -*-
"""商品マスターの retail_price（現在の公式販売価格）が、公式で確認済みの価格（official_registry）とずれていないこと。
ずれた旧値は previous_registered_price（発売時定価としては未検証）として残し、上書きして消さない。"""
from pathlib import Path

import yaml

from src.market import official_registry as reg

ROOT = Path(__file__).resolve().parent.parent
PRODUCTS = yaml.safe_load((ROOT / "config" / "products.yaml").read_text(encoding="utf-8"))["products"]


def test_マスターの価格は公式で確認済みの現在価格と一致する():
    bad = []
    for p in PRODUCTS:
        v = reg.VERIFIED_URLS.get(p["id"]) or {}
        if v.get("conf") == "high" and v.get("price_kind") == "official_direct" and p.get("retail_price") and v.get("price") \
                and p["retail_price"] != v["price"]:
            bad.append((p["id"], p["retail_price"], v["price"]))
    assert not bad, bad


def test_旧マスターの値は発売時定価として未検証のまま履歴に残る():
    by = {p["id"]: p for p in PRODUCTS}
    for pid, old in (("prod_iphone17_256", 139800), ("prod_airpods_pro3", 39800), ("prod_x100vi", 269500),
                     ("prod_r5ii", 620000), ("prod_z8", 590000)):
        assert by[pid]["previous_registered_price"] == old and by[pid]["previous_registered_price_note"].startswith("発売時定価ではない")
        assert by[pid]["retail_price"] != old


def test_追加候補はマスターに入っていない_JANは公式掲載なしならnull():
    cand = yaml.safe_load((ROOT / "config" / "product_master_candidates.yaml").read_text(encoding="utf-8"))["candidates"]
    names = {p["name"] for p in PRODUCTS}
    assert cand and not names & {c["name"] for c in cand}
    assert all(c["jan"] is None and c["verified_on"] == "2026-12-16" for c in cand)


def test_GR_IVの現在価格と改定予定を分けて持つ():
    by = {p["id"]: p for p in PRODUCTS}
    assert by["prod_gr4"]["retail_price"] == 211800 and by["prod_gr4"]["announced_price_revision"]["price"] == 239800
    assert by["prod_gr4_hdf"]["retail_price"] == 222000 and by["prod_gr4_hdf"]["announced_price_revision"]["effective_on"] == "2027-01-06"


# ---- 価格改定の前日・当日・翌日 -------------------------------------------------------------------------------------
from src.market.price_schedule import current_official_price  # noqa: E402


def _gr4():
    return {p["id"]: p for p in PRODUCTS}["prod_gr4"]


def test_価格改定の前日は現在の公式価格のまま_改定後の価格を現在価格にしない():
    r = current_official_price(_gr4(), "2027-01-05")
    assert r["price"] == 211800 and r["basis"] == "current_official" and r["verified"] is True


def test_価格改定の当日と翌日は改定後の価格だが_公式の再確認までは未確認として扱う():
    for d in ("2027-01-06", "2027-01-07"):
        r = current_official_price(_gr4(), d)
        assert r["price"] == 239800 and r["basis"] == "announced_revision_in_effect" and r["verified"] is False


def test_改定予定の無い商品は日付に関わらず現在価格():
    p = {p["id"]: p for p in PRODUCTS}["prod_r5ii"]
    assert current_official_price(p, "2030-01-01")["price"] == 654500


def test_旧登録価格は現在価格にも発売時定価にもならない():
    p = {p["id"]: p for p in PRODUCTS}["prod_r5ii"]
    assert p["previous_registered_price"] != current_official_price(p, "2026-12-16")["price"]
    assert "launch_msrp" not in p
