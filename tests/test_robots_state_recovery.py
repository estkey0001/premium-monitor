# -*- coding: utf-8 -*-
"""robots の Retry-After の状態ファイル: 初回起動（不存在）と既存ファイルの破損を区別し、状態が不明・保存に失敗したときは取得を保留する（別プロセスでも確認）。"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
import requests

from src.collectors import robots_checker as rcmod
from src.collectors.robots_checker import RobotsChecker
from tests.test_robots_compare import _Resp, _r429

ROOT = Path(__file__).resolve().parent.parent
URL = "https://shop.example/items/1"
OTHER = "https://other.example/items/1"


def _ok_get(calls):
    def g(url, **kw):
        calls.append(url)
        return _Resp(200, "User-agent: *\nAllow: /\n")
    return g


def test_初回起動_状態ファイルが無いだけなら_通常どおり取得する(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(requests, "get", _ok_get(calls))
    chk = RobotsChecker(retry_state_path=tmp_path / "none" / "state.json")           # ディレクトリごと存在しない（初回）
    assert chk.is_allowed(URL) is True and len(calls) == 1 and chk.robots_status(URL) == "allowed"


@pytest.mark.parametrize("content", ['{"https://shop.example/robots.txt": 99', "", "[1,2]", '{"https://shop.example/robots.txt": "x"}', "\x00\x01"])
def test_既存の状態ファイルが破損_形が違うなら_取得を保留する(monkeypatch, tmp_path, content):
    calls = []
    monkeypatch.setattr(requests, "get", _ok_get(calls))
    st = tmp_path / "state.json"
    st.write_text(content, encoding="utf-8")
    chk = RobotsChecker(retry_state_path=st)
    assert chk.is_allowed(URL) is False and calls == []                              # 取りに行かない
    assert chk.robots_status(URL) == "state_unknown"
    assert st.read_text(encoding="utf-8") == content                                  # 勝手に上書き・削除しない（人が確認して復旧する）


def test_状態ファイルがディレクトリ_読めない場合も保留する(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(requests, "get", _ok_get(calls))
    st = tmp_path / "state.json"
    st.mkdir()
    chk = RobotsChecker(retry_state_path=st)
    assert chk.is_allowed(URL) is False and calls == []


def test_復旧_破損ファイルを退避して消せば_次の確認から通常に戻る(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(requests, "get", _ok_get(calls))
    st = tmp_path / "state.json"
    st.write_text("{broken", encoding="utf-8")
    assert RobotsChecker(retry_state_path=st).is_allowed(URL) is False
    st.rename(tmp_path / "state.json.corrupt")                                         # 復旧手順: 退避（または削除）
    chk = RobotsChecker(retry_state_path=st)
    assert chk.is_allowed(URL) is True and len(calls) == 1


def test_待機期限の保存に失敗したら_そのプロセスの全ドメインの取得を止める(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(requests, "get", _r429("120", calls))
    monkeypatch.setattr(os, "replace", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    chk = RobotsChecker(retry_state_path=tmp_path / "s.json")
    assert chk.is_allowed(URL) is False and len(calls) == 1
    assert chk.robots_status(URL) == "rate_limited"                                   # このドメインは待機中
    assert chk.is_allowed(OTHER) is False and len(calls) == 1 and chk.robots_status(OTHER) == "state_unknown"      # 別ドメインも、引き継げない状態では取らない


def test_ロックを取れないとき_保存失敗として扱う(monkeypatch, tmp_path):
    import fcntl
    calls = []
    monkeypatch.setattr(requests, "get", _r429("120", calls))
    monkeypatch.setattr(rcmod, "_LOCK_TIMEOUT_S", 0.1)
    real = fcntl.flock

    def busy(f, op):
        if op & fcntl.LOCK_EX:
            raise OSError("busy")
        return real(f, op)
    monkeypatch.setattr(fcntl, "flock", busy)
    chk = RobotsChecker(retry_state_path=tmp_path / "s.json")
    assert chk.is_allowed(URL) is False
    assert chk.is_allowed(OTHER) is False and len(calls) == 1


def test_正常時は不要な停止をしない_429が無ければ複数ドメインとも通常に取得(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(requests, "get", _ok_get(calls))
    chk = RobotsChecker(retry_state_path=tmp_path / "s.json")
    assert chk.is_allowed(URL) is True and chk.is_allowed(OTHER) is True and len(calls) == 2


# ---- 別プロセス ----
CODE = r"""
import sys, json, requests
sys.path.insert(0, %r)
from src.collectors.robots_checker import RobotsChecker
mode, st, url = sys.argv[1], sys.argv[2], sys.argv[3]
class R:
    def __init__(s, c, t="", h=None): s.status_code, s.text, s.headers = c, t, h or {}
calls = []
def get(u, **k):
    calls.append(u)
    if mode == "A": return R(429, "", {"Retry-After": "600"})
    raise SystemExit("取得してはいけない: " + u)
requests.get = get
c = RobotsChecker(retry_state_path=st)
print(json.dumps({"allowed": c.is_allowed(url), "status": c.robots_status(url), "calls": len(calls)}))
"""


def _proc(mode, st, url):
    p = subprocess.run([sys.executable, "-c", CODE % str(ROOT), mode, str(st), url], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stdout + p.stderr
    return json.loads(p.stdout.strip().splitlines()[-1])


def test_別プロセスA_429_別プロセスB_は取得せず_待機を引き継ぐ(tmp_path):
    st = tmp_path / "s.json"
    a = _proc("A", st, URL)
    assert a["allowed"] is False and a["calls"] == 1 and a["status"] == "rate_limited"
    b = _proc("B", st, URL)                                                            # B は取得しようとすると失敗する
    assert b["allowed"] is False and b["calls"] == 0 and b["status"] == "rate_limited"


def test_別プロセスで状態が破損していたら_保留_他プロセスは取得しない(tmp_path):
    st = tmp_path / "s.json"
    st.write_text("{oops", encoding="utf-8")
    b = _proc("B", st, URL)
    assert b["allowed"] is False and b["calls"] == 0 and b["status"] == "state_unknown"
