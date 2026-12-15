# -*- coding: utf-8 -*-
import sys
from pathlib import Path

from src.collectors import run_cache

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))


def test_成功した本文だけを保存し_古いものは使わない(tmp_path, monkeypatch):
    monkeypatch.setenv("RUN_CACHE_DIR", str(tmp_path))
    run_cache.put("https://a.example/x", "<html>ok</html>", now=1000.0)
    assert run_cache.get("https://a.example/x", now=1100.0)[0] == "<html>ok</html>"
    assert run_cache.get("https://a.example/x", now=1000.0 + 4000)[0] is None            # 30分を超えたら使わない
    assert run_cache.get("https://a.example/y", now=1100.0)[0] is None
    run_cache.put("https://a.example/z", "")                                                # 空は保存しない
    assert run_cache.get("https://a.example/z")[0] is None


def test_recheck_official_は同じ実行で同じURLを二重に取らない(tmp_path, monkeypatch):
    import recheck_official as ro
    monkeypatch.setenv("RUN_CACHE_DIR", str(tmp_path))
    calls = []
    monkeypatch.setattr(ro, "_fetch_uncached", lambda u: calls.append(u) or ("<html>p</html>", ""))
    assert ro._fetch("https://s.example/p") == ("<html>p</html>", "")
    assert ro._fetch("https://s.example/p") == ("<html>p</html>", "")                      # 2回目はキャッシュ（再アクセスなし）
    assert calls == ["https://s.example/p"]
    monkeypatch.setattr(ro, "_fetch_uncached", lambda u: calls.append(u) or (None, "site_blocked"))
    assert ro._fetch("https://s.example/q") == (None, "site_blocked") and ro._fetch("https://s.example/q") == (None, "site_blocked")
    assert calls.count("https://s.example/q") == 2                                          # 失敗はキャッシュしない（再試行はする）
