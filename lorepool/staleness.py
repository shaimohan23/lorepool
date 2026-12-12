"""Decide whether an anchored file still matches the bytes a memory was written against.

The check is mechanical. ``possibly_stale`` means the file is missing, or its
current bytes differ from the stored sha256, or (when no hash was stored) from
``git show <revision>:<path>``. It does not mean the memory's statement is false.
A line range is not part of the hash: any byte change in the file counts.
"""

import hashlib
import subprocess
from pathlib import Path

from lorepool.models import Staleness

REASON_CHANGED = "changed"
REASON_DELETED = "deleted"
REASON_NO_PATH = "no path"
REASON_NO_CHECKOUT = "no checkout"
REASON_ESCAPE = "path escapes checkout"
REASON_NO_BASIS = "no content hash or revision"
REASON_REVISION = "revision not comparable"

_GIT_TIMEOUT_SECONDS = 5


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def anchored_file(checkout: Path, relpath: str) -> Path | None:
    """Resolve ``relpath`` inside ``checkout``, or None if it escapes."""
    root = checkout.resolve()
    candidate = (root / relpath).resolve()
    if not candidate.is_relative_to(root):
        return None
    return candidate


def head_commit(checkout: Path) -> str | None:
    """Return HEAD, or None when this directory is not a git checkout with a commit."""
    try:
        completed = subprocess.run(
            ["git", "-C", str(checkout), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
            timeout=_GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return None
    sha = completed.stdout.strip()
    return sha or None


def file_at_revision(checkout: Path, revision: str, relpath: str) -> bytes | None:
    """Bytes of ``relpath`` at ``revision``, or None if git cannot show that path."""
    try:
        completed = subprocess.run(
            ["git", "-C", str(checkout), "show", f"{revision}:{relpath}"],
            check=True,
            capture_output=True,
            timeout=_GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return None
    return completed.stdout


def capture_anchor(
    *,
    checkout: Path,
    path: str,
    revision: str | None,
    content_hash: str | None,
    require_file: bool,
) -> tuple[str | None, str | None]:
    """Fill a missing hash from the file and a missing revision from HEAD.

    Returns ``(revision, content_hash)``. Caller-supplied values are kept.
    ``require_file`` raises when the path is missing, which update uses when
    the caller asked to reanchor. Write does not require the file to exist.
    """
    file_path = anchored_file(checkout, path)
    if file_path is None:
        raise ValueError("path escapes checkout")
    if require_file and not file_path.is_file():
        raise ValueError("anchored file is missing")
    filled_hash = content_hash
    if filled_hash is None and file_path.is_file():
        filled_hash = sha256_file(file_path)
    filled_revision = revision if revision is not None else head_commit(checkout)
    return filled_revision, filled_hash


def assess_staleness(
    *,
    checkout: Path | None,
    path: str | None,
    content_hash: str | None,
    revision: str | None,
) -> Staleness:
    """Compare an anchor to a checkout. ``checked`` is false when nothing was compared."""
    if not path:
        return Staleness(checked=False, possibly_stale=None, reason=REASON_NO_PATH)
    if checkout is None:
        return Staleness(checked=False, possibly_stale=None, reason=REASON_NO_CHECKOUT)
    file_path = anchored_file(checkout, path)
    if file_path is None:
        return Staleness(checked=False, possibly_stale=None, reason=REASON_ESCAPE)
    if not file_path.is_file():
        return Staleness(checked=True, possibly_stale=True, reason=REASON_DELETED)
    if content_hash:
        current = sha256_file(file_path)
        if current != content_hash:
            return Staleness(checked=True, possibly_stale=True, reason=REASON_CHANGED)
        return Staleness(checked=True, possibly_stale=False, reason=None)
    if revision:
        previous = file_at_revision(checkout, revision, path)
        if previous is None:
            return Staleness(checked=False, possibly_stale=None, reason=REASON_REVISION)
        if previous != file_path.read_bytes():
            return Staleness(checked=True, possibly_stale=True, reason=REASON_CHANGED)
        return Staleness(checked=True, possibly_stale=False, reason=None)
    return Staleness(checked=False, possibly_stale=None, reason=REASON_NO_BASIS)
