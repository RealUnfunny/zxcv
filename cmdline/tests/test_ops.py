from pathlib import Path

from zxcv.ops import mirror_current_to_stable, is_excluded


def test_mirror_copies_and_deletes_but_preserves_syncthing(tmp_path: Path):
    current = tmp_path / "current"
    stable = tmp_path / "stable"
    (current / "src").mkdir(parents=True)
    (stable / ".stfolder").mkdir(parents=True)
    (stable / ".stversions").mkdir(parents=True)
    (stable / "old.txt").write_text("old", encoding="utf-8")
    (stable / ".stignore").write_text("keep\n", encoding="utf-8")

    (current / "src" / "app.txt").write_text("hello", encoding="utf-8")
    (current / "zxcv.toml").write_text("[part]\nname='x'\n", encoding="utf-8")

    report = mirror_current_to_stable(current, stable)

    assert (stable / "src" / "app.txt").read_text(encoding="utf-8") == "hello"
    assert (stable / "zxcv.toml").exists()
    assert not (stable / "old.txt").exists()  # deleted
    # preserved
    assert (stable / ".stfolder").exists()
    assert (stable / ".stversions").exists()
    assert (stable / ".stignore").read_text(encoding="utf-8") == "keep\n"


def test_mirror_skips_excluded_dirs(tmp_path: Path):
    current = tmp_path / "current"
    stable = tmp_path / "stable"
    (current / "node_modules" / "pkg").mkdir(parents=True)
    (current / "node_modules" / "pkg" / "index.js").write_text("x", encoding="utf-8")
    (current / ".env").write_text("SECRET=1", encoding="utf-8")
    (current / "app.js").write_text("ok", encoding="utf-8")

    mirror_current_to_stable(current, stable)

    assert (stable / "app.js").exists()
    assert not (stable / "node_modules").exists()
    assert not (stable / ".env").exists()


def test_is_excluded():
    assert is_excluded("node_modules")
    assert is_excluded(".git")
    assert is_excluded(".env")
    assert is_excluded(".env.local")
    assert not is_excluded("src")
