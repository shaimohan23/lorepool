import hashlib
from pathlib import Path

from lorepool.staleness import (
    REASON_CHANGED,
    REASON_DELETED,
    REASON_ESCAPE,
    REASON_NO_BASIS,
    REASON_NO_CHECKOUT,
    REASON_NO_PATH,
    REASON_REVISION,
    assess_staleness,
    capture_anchor,
    sha256_file,
)
from tests.support import commit_file, init_repo


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def test_hash_marks_a_changed_or_deleted_file(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    init_repo(repo)
    relpath = "src/parser.py"
    original = "print('v1')\n"
    commit_file(repo, relpath, original, "add parser")
    digest = _digest(original)
    fresh = assess_staleness(
        checkout=repo, path=relpath, content_hash=digest, revision="ignored-when-hash-matches"
    )
    assert fresh.checked is True
    assert fresh.possibly_stale is False
    assert fresh.reason is None

    (repo / relpath).write_text("print('v2')\n")
    changed = assess_staleness(checkout=repo, path=relpath, content_hash=digest, revision=None)
    assert changed.checked is True
    assert changed.possibly_stale is True
    assert changed.reason == REASON_CHANGED

    (repo / relpath).unlink()
    deleted = assess_staleness(checkout=repo, path=relpath, content_hash=digest, revision=None)
    assert deleted.possibly_stale is True
    assert deleted.reason == REASON_DELETED


def test_revision_compare_when_no_hash_is_stored(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    init_repo(repo)
    relpath = "src/parser.py"
    sha = commit_file(repo, relpath, "one\n", "add parser")
    fresh = assess_staleness(checkout=repo, path=relpath, content_hash=None, revision=sha)
    assert fresh.possibly_stale is False

    (repo / relpath).write_text("two\n")
    changed = assess_staleness(checkout=repo, path=relpath, content_hash=None, revision=sha)
    assert changed.possibly_stale is True
    assert changed.reason == REASON_CHANGED

    unknown = assess_staleness(
        checkout=repo,
        path=relpath,
        content_hash=None,
        revision="deadbeefdeadbeefdeadbeefdeadbeefdeadbeef",
    )
    assert unknown.checked is False
    assert unknown.possibly_stale is None
    assert unknown.reason == REASON_REVISION

    (repo / relpath).unlink()
    deleted = assess_staleness(
        checkout=repo,
        path=relpath,
        content_hash=None,
        revision="deadbeefdeadbeefdeadbeefdeadbeefdeadbeef",
    )
    assert deleted.reason == REASON_DELETED


def test_unchecked_without_a_path_checkout_or_basis(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "src").mkdir()
    (repo / "src" / "parser.py").write_text("x\n")
    no_path = assess_staleness(checkout=repo, path=None, content_hash=None, revision=None)
    assert no_path.reason == REASON_NO_PATH
    no_checkout = assess_staleness(
        checkout=None, path="src/parser.py", content_hash="ab" * 32, revision=None
    )
    assert no_checkout.reason == REASON_NO_CHECKOUT
    no_basis = assess_staleness(
        checkout=repo, path="src/parser.py", content_hash=None, revision=None
    )
    assert no_basis.checked is False
    assert no_basis.reason == REASON_NO_BASIS
    escaped = assess_staleness(
        checkout=repo, path="../outside", content_hash="ab" * 32, revision=None
    )
    assert escaped.reason == REASON_ESCAPE
    assert escaped.possibly_stale is None


def test_capture_hashes_the_whole_file_and_reads_head(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    init_repo(repo)
    relpath = "src/parser.py"
    content = "alpha\nbeta\n"
    sha = commit_file(repo, relpath, content, "add parser")
    revision, digest = capture_anchor(
        checkout=repo, path=relpath, revision=None, content_hash=None, require_file=False
    )
    assert revision == sha
    assert digest == sha256_file(repo / relpath)
    assert digest == _digest(content)

    kept_revision, kept_hash = capture_anchor(
        checkout=repo,
        path=relpath,
        revision="supplied",
        content_hash="cd" * 32,
        require_file=False,
    )
    assert kept_revision == "supplied"
    assert kept_hash == "cd" * 32


def test_capture_without_git_still_hashes_the_file(tmp_path: Path) -> None:
    checkout = tmp_path / "plain"
    checkout.mkdir()
    target = checkout / "notes.txt"
    target.write_text("hello\n")
    revision, digest = capture_anchor(
        checkout=checkout, path="notes.txt", revision=None, content_hash=None, require_file=True
    )
    assert revision is None
    assert digest == _digest("hello\n")
    fresh = assess_staleness(
        checkout=checkout, path="notes.txt", content_hash=digest, revision=None
    )
    assert fresh.possibly_stale is False
    target.write_text("hello!\n")
    changed = assess_staleness(
        checkout=checkout, path="notes.txt", content_hash=digest, revision=None
    )
    assert changed.reason == REASON_CHANGED
