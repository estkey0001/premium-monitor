# -*- coding: utf-8 -*-
"""商品マスターの retail_price（現在の公式販売価格）が、公式で確認済みの価格（official_registry）とずれていないこと。
ずれた旧値は launch_msrp（発売時定価としては未検証）として残し、上書きして消さない。"""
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
        assert by[pid]["launch_msrp"] == old and by[pid]["launch_msrp_verified"] is False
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
