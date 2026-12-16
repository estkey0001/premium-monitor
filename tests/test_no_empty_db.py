# -*- coding: utf-8 -*-
"""読むだけの処理が、無い DB を 0 バイトのファイルとして作らない（本体 DB を持たない環境でも副作用を残さない）。"""
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import deploy_check as dc  # noqa: E402


def test_deploy_checkのDBの読み取りは無いDBを作らない(tmp_path):
    missing = tmp_path / "data" / "premium_monitor.db"
    with pytest.raises(FileNotFoundError):
        dc._open_db_readonly(missing)
    assert not missing.exists() and not missing.parent.exists()


def test_deploy_checkのDBの読み取りは読み取り専用(tmp_path):
    p = tmp_path / "x.db"
    c = sqlite3.connect(str(p))
    c.execute("CREATE TABLE t (a)")
    c.commit()
    c.close()
    ro = dc._open_db_readonly(p)
    assert ro.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 0
    with pytest.raises(sqlite3.OperationalError):
        ro.execute("INSERT INTO t VALUES (1)")
    ro.close()


def test_商品参照価格の読み込みは_DBが無ければ例外で終わり_作らない(tmp_path, monkeypatch):
    monkeypatch.setattr(dc, "PROJECT_ROOT", tmp_path)
    with pytest.raises(FileNotFoundError):
        dc._load_products_for_ref()
    assert not (tmp_path / "data").exists()
