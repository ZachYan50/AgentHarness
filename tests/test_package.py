"""Exercise the release builder without touching a real distribution."""

import hashlib
import zipfile

import pytest

from scripts import package, verify_release


def test_keep_full_source_in_trimmed_tree(tmp_path, monkeypatch):
    archive = tmp_path / "source.zip"
    archive.write_bytes(b"full test suite")
    monkeypatch.setattr(package, "BASE", tmp_path)
    monkeypatch.setattr(package, "SOURCE", archive)
    package.source_archive()
    assert archive.read_bytes() == b"full test suite"


def test_archive_publication(tmp_path):
    archive = tmp_path / "portable.zip"
    sha = tmp_path / "portable.zip.sha256"
    with package._new_archive(archive, 1) as bundle:
        bundle.writestr("app.txt", "v1")
    first = archive.read_bytes()
    stamp = sha.read_text("ascii")
    assert stamp.split() == [hashlib.sha256(first).hexdigest(), archive.name]
    with pytest.raises(OSError, match="interrupted"):
        with package._new_archive(archive, 1) as bundle:
            bundle.writestr("app.txt", "truncated")
            raise OSError("interrupted")
    assert not list(tmp_path.glob(".pack-*"))
    assert archive.read_bytes() == first and sha.read_text("ascii") == stamp
    with package._new_archive(archive, 1) as bundle:
        bundle.writestr("app.txt", "v2")
    with zipfile.ZipFile(archive) as reader:
        assert reader.read("app.txt") == b"v2"
    assert sha.read_text("ascii").split() == [hashlib.sha256(archive.read_bytes()).hexdigest(), archive.name]


def test_release_token_checks():
    for prefix in (b"bsk_live_v1_", b"bsk_test_v1_", b"sk-", b"hf_"):
        assert verify_release.KEY.search(prefix + b"a" * 35)
    assert not verify_release.KEY.search(b"docs: use your own bsk_live_v1_... and hf_...")
