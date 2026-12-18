# -*- coding: utf-8 -*-
"""公開用の出力先の誤削除の防止。危険な出力先の検証は、すべて隔離された一時ディレクトリの中の「模擬リポジトリ」で行う
（実際のリポジトリ・ホーム・親ディレクトリ・ユーザーのデータは対象にしない）。"""
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from src.market import public_output as po  # noqa: E402
import build_public_gate as bpg  # noqa: E402


@pytest.fixture
def repo(tmp_path):
    """模擬リポジトリ（隔離された一時ディレクトリ）。"""
    r = tmp_path / "repo"
    for d in ("docs", "exports", "data", "config", ".git", ".private", "src"):
        (r / d).mkdir(parents=True)
    (r / "docs" / "index.html").write_text("<html><body>ok</body></html>", encoding="utf-8")
    (r / "data" / "premium_monitor.db").write_bytes(b"SQLITE-DB")
    (r / ".git" / "HEAD").write_text("ref", encoding="utf-8")
    (r / ".private" / "secret.json").write_text("{}", encoding="utf-8")
    (r / "src" / "mod.py").write_text("x=1", encoding="utf-8")
    (r / "config").joinpath("source_aliases.yaml").write_text("{}", encoding="utf-8")
    return r


def snapshot(r: Path) -> dict:
    return {str(p.relative_to(r)): p.read_bytes() for p in sorted(r.rglob("*")) if p.is_file() and "public_out" not in p.parts}


@pytest.mark.parametrize("bad", [".", "..", "docs", "exports", "data", ".git", ".private", "src", "public_out", "public_out/.git", "public_out/src",
                                 "public_out/../docs", "/", "../other", "public_out/.tmp-x", "public_out/.old-x"])
def test_危険な出力先は拒否し_何も消さない(repo, bad):
    before = snapshot(repo)
    with pytest.raises(po.UnsafeOutput):
        po.validate_output(repo, bad)
    assert bad_path_unchanged(repo, before)


def bad_path_unchanged(repo, before):
    return snapshot(repo) == before


def test_ホームと親とリポジトリ外は拒否(repo, tmp_path):
    for bad in (Path(os.path.expanduser("~")), repo.parent, repo, tmp_path / "elsewhere", Path("/tmp")):
        with pytest.raises(po.UnsafeOutput):
            po.validate_output(repo, bad)


def test_シンボリックリンク経由は拒否(repo, tmp_path):
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "precious.txt").write_text("keep", encoding="utf-8")
    base = repo / "public_out"
    base.mkdir()
    (base / "link").symlink_to(victim)                      # public_out/link → リポジトリ外
    with pytest.raises(po.UnsafeOutput):
        po.validate_output(repo, "public_out/link")
    with pytest.raises(po.UnsafeOutput):
        po.validate_output(repo, "public_out/link/sub")
    assert (victim / "precious.txt").read_text(encoding="utf-8") == "keep"
    (repo / "docs2").mkdir()
    base2 = tmp_path / "repo2"
    base2.mkdir()
    (base2 / "public_out").symlink_to(victim)               # public_out そのものがリンク
    with pytest.raises(po.UnsafeOutput):
        po.validate_output(base2, "public_out/latest")


def test_印の無い既存ディレクトリは置き換えない_空は使える(repo):
    t = repo / "public_out" / "latest"
    t.mkdir(parents=True)
    (t / "user_file.txt").write_text("not ours", encoding="utf-8")
    with pytest.raises(po.UnsafeOutput):
        po.validate_output(repo, t)
    (t / "user_file.txt").unlink()
    assert po.validate_output(repo, t) == t.resolve() or po.validate_output(repo, t) == t       # 空は使える
    f = repo / "public_out" / "afile"
    f.write_text("x", encoding="utf-8")
    with pytest.raises(po.UnsafeOutput):
        po.validate_output(repo, f)


def test_入力元との重複と許可されない入力元(repo):
    with pytest.raises(po.UnsafeOutput):
        po.validate_dirs(repo, ["docs", "src"])
    with pytest.raises(po.UnsafeOutput):
        po.validate_dirs(repo, ["../.."])
    with pytest.raises(po.UnsafeOutput):
        po.validate_dirs(repo, [])
    (repo / "docs").rename(repo / "docs_real")
    (repo / "docs").symlink_to(repo / "docs_real")
    with pytest.raises(po.UnsafeOutput):
        po.validate_dirs(repo, ["docs"])


def test_レポートの出力先も検証する(repo, tmp_path):
    for bad in ("docs/index.html", "../x.json", str(tmp_path / "x.json"), "public_out/r.exe", "public_out/../docs/r.md", "config/source_aliases.yaml"):
        with pytest.raises(po.UnsafeOutput):
            po.validate_report(repo, bad)
    (repo / "public_out").mkdir()
    assert po.validate_report(repo, "public_out/report.json").name == "report.json"
    (repo / "public_out" / "dir.json").mkdir()
    with pytest.raises(po.UnsafeOutput):
        po.validate_report(repo, "public_out/dir.json")


def test_専用ディレクトリの置き換え_印のあるものだけ_失敗時は既存を残す(repo):
    target = repo / "public_out" / "latest"
    st = po.new_staging(repo)
    (st / "a.txt").write_text("v1", encoding="utf-8")
    po.promote(repo, st, target)
    assert (target / "a.txt").read_text(encoding="utf-8") == "v1" and (target / po.MARKER).is_file()
    st2 = po.new_staging(repo)
    (st2 / "a.txt").write_text("v2", encoding="utf-8")
    po.promote(repo, st2, target)
    assert (target / "a.txt").read_text(encoding="utf-8") == "v2"
    assert not [p for p in (repo / "public_out").iterdir() if p.name.startswith((".tmp-", ".old-"))]          # 一時ディレクトリは残らない
    st3 = po.new_staging(repo)
    po.discard_staging(st3)
    assert not st3.exists() and (target / "a.txt").read_text(encoding="utf-8") == "v2"
    other = repo / "public_out" / "other"
    other.mkdir()
    (other / "u.txt").write_text("user", encoding="utf-8")
    with pytest.raises(po.UnsafeOutput):
        po._remove_verified(other)                                    # 印の無いものは消さない
    assert (other / "u.txt").exists()


def test_CLIは危険な出力先を終了コード2で拒否し_何も消さない(repo, capsys):
    before = snapshot(repo)
    for bad in ("docs", ".", str(repo.parent), "public_out/../exports", ".git"):
        assert bpg.main(["--out", bad], root=repo) == 2
    assert bpg.main(["--report-json", "docs/x.json"], root=repo) == 2
    assert bpg.main(["--dirs", "src"], root=repo) == 2
    assert snapshot(repo) == before


def test_CLIの通常実行は専用ディレクトリだけに書き_再実行で置き換える(repo):
    (repo / "config" / "source_aliases.yaml").write_text("{}", encoding="utf-8")
    assert bpg.main([], root=repo) == 0
    out = repo / "public_out" / "latest"
    assert (out / "docs" / "index.html").is_file() and (out / po.MARKER).is_file()
    assert not (out / "data").exists()                                 # data/（DB など）は公開対象にしない
    (out / "stray.txt").write_text("generated by tool dir", encoding="utf-8")
    assert bpg.main([], root=repo) == 0                                # 印のあるディレクトリは置き換えられる
    assert not (out / "stray.txt").exists()
    assert (repo / "data" / "premium_monitor.db").read_bytes() == b"SQLITE-DB" and (repo / ".git" / "HEAD").is_file()


def test_公開ツリーに_シンボリックリンク_DB_バックアップ_CSV_YAMLは出さない(repo, tmp_path):
    (repo / "docs" / "ok.json").write_text(json.dumps({"a": 1}), encoding="utf-8")
    (repo / "docs" / "x.db").write_bytes(b"db")
    (repo / "docs" / "x.sqlite").write_bytes(b"db")
    (repo / "docs" / "x.bak").write_text("b", encoding="utf-8")
    (repo / "docs" / "x.zip").write_bytes(b"z")
    (repo / "docs" / "internal.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    (repo / "docs" / "internal.yaml").write_text("a: 1", encoding="utf-8")
    (repo / "docs" / ".env").write_text("KEY=1", encoding="utf-8")
    (repo / "docs" / "token.txt").write_text("t", encoding="utf-8")
    (repo / "docs" / "raw_html").mkdir()
    (repo / "docs" / "raw_html" / "p.html").write_text("<html></html>", encoding="utf-8")
    (repo / "docs" / "cache").mkdir()
    (repo / "docs" / "cache" / "c.json").write_text("{}", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("outside secret", encoding="utf-8")
    (repo / "docs" / "link.txt").symlink_to(outside)
    assert bpg.main([], root=repo) == 0
    out = repo / "public_out" / "latest" / "docs"
    names = sorted(p.name for p in out.rglob("*") if p.is_file())
    assert names == ["index.html", "ok.json"], names
