# -*- coding: utf-8 -*-
"""状態保存の排他制御・原子的書き込み・途中失敗後の復旧（合成データ）。"""
import json
import multiprocessing as mp
import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.market import stock_probe_state as spst  # noqa: E402


def _worker(d, n, q):
    lock = d / ".lock"
    f = d / "counter.json"
    for _ in range(n):
        with spst.exclusive(lock, timeout_s=60):
            v = json.loads(f.read_text())["n"] if f.exists() else 0
            time.sleep(0.002)                      # 読む→書くの間に別プロセスが割り込める隙間
            spst.atomic_write(f, json.dumps({"n": v + 1}))
    q.put("ok")


def test_複数プロセスが同時に更新しても_更新が失われない(tmp_path):
    q = mp.Queue()
    ps = [mp.Process(target=_worker, args=(tmp_path, 20, q)) for _ in range(4)]
    [p.start() for p in ps]
    [p.join(60) for p in ps]
    assert [q.get() for _ in ps] == ["ok"] * 4
    assert json.loads((tmp_path / "counter.json").read_text())["n"] == 80


def test_排他ロックが取れなければ_待ち時間の後に失敗し_状態を変えない(tmp_path):
    with spst.exclusive(tmp_path / ".lock"):
        with pytest.raises(spst.LockBusy):
            with spst.exclusive(tmp_path / ".lock", timeout_s=0.2):
                raise AssertionError("入れてはいけない")


def test_書き込みの途中で失敗しても_元のファイルは壊れず_一時ファイルも残らない(tmp_path, monkeypatch):
    f = tmp_path / "state.json"
    spst.atomic_write(f, '{"ok": 1}')
    monkeypatch.setattr(os, "replace", lambda *a, **k: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(OSError):
        spst.atomic_write(f, '{"ok": 2}')
    monkeypatch.undo()
    assert json.loads(f.read_text()) == {"ok": 1}
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]


def test_異常終了したプロセスのロックは残らない_破損した状態は安全に初期化して理由を出す(tmp_path):
    lock = tmp_path / ".lock"
    p = mp.Process(target=_hold_and_die, args=(lock,))
    p.start(); p.join(10)
    with spst.exclusive(lock, timeout_s=2):          # 異常終了した相手のロックは OS が解放している
        pass
    bad = tmp_path / "state.json"
    bad.write_text('{"schema": "x", ', encoding="utf-8")                      # 書き込み途中で切れた JSON
    st, info = spst.load(bad)
    assert info["status"] == "reset" and info["reason"] == "unreadable_or_corrupt_json" and st == spst.empty()


def _hold_and_die(lock):
    cm = spst.exclusive(lock)
    cm.__enter__()
    os._exit(1)
