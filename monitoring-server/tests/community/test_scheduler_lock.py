# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""common.scheduler_lock imports and works where fcntl does not exist (Windows, where the
pre-build tests run; the import failed there on 28 Dec 2026), and elects one leader on Linux."""
import importlib
import os
import sys
from pathlib import Path

import pytest

SERVER = Path(__file__).resolve().parents[2]
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))
os.environ.setdefault("SECRET_KEY", "test-secret")

from axara.community.common import scheduler_lock  # noqa: E402


def test_without_fcntl(monkeypatch):
    """With no fcntl the module imports, acquire says start and release does nothing."""
    monkeypatch.setitem(sys.modules, "fcntl", None)          # import fcntl -> ImportError
    mod = importlib.reload(scheduler_lock)
    try:
        assert mod.fcntl is None
        assert mod.acquire_scheduler_lock("t-nofcntl") is True
        assert mod.acquire_scheduler_lock("t-nofcntl") is True
        mod.release_scheduler_lock("t-nofcntl")
    finally:
        monkeypatch.delitem(sys.modules, "fcntl")
        importlib.reload(scheduler_lock)


@pytest.mark.skipif(os.name == "nt", reason="flock is POSIX-only")
def test_one_holder_until_released():
    """The first acquire wins, a second open of the same lock is refused, release frees it."""
    name = f"t-lock-{os.getpid()}"
    assert scheduler_lock.acquire_scheduler_lock(name) is True
    assert scheduler_lock.acquire_scheduler_lock(name) is False
    scheduler_lock.release_scheduler_lock(name)
    assert scheduler_lock.acquire_scheduler_lock(name) is True
    scheduler_lock.release_scheduler_lock(name)
