# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Log files with one file per day, kept for a number of days.

Each day's records go to <base>-YYYY-MM-DD.log (local date) in the log folder. Several
processes may write the same file: each appends whole lines. prune() deletes day files, and
files of the older size-based rotation (<base>.log, <base>.log.1, ...), older than the
retention.
"""
import logging
import os
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import List, Optional


def day_file(directory: Path, base: str, day: date) -> Path:
    """Path of one day's log file.

    Args:
        directory: Log folder.
        base: File name prefix, e.g. "server".
        day: The day.

    Returns:
        <directory>/<base>-YYYY-MM-DD.log
    """
    return Path(directory) / f"{base}-{day.isoformat()}.log"


class DailyFileHandler(logging.Handler):
    """Write each record to the file of the day it was logged on."""

    def __init__(self, directory, base: str, encoding: str = "utf-8"):
        """Create the handler (the folder is created when missing).

        Args:
            directory: Log folder.
            base: File name prefix.
            encoding: File encoding.
        """
        super().__init__()
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.base = base
        self.encoding = encoding
        self._day: Optional[date] = None
        self._stream = None

    def _open_for(self, day: date) -> None:
        """Switch to the file of a day (closing the previous one)."""
        if self._stream is not None:
            try:
                self._stream.close()
            except OSError:
                pass
        self._stream = open(day_file(self.directory, self.base, day), "a", encoding=self.encoding)
        self._day = day

    def emit(self, record: logging.LogRecord) -> None:
        """Append the formatted record to today's file.

        Args:
            record: Log record.
        """
        try:
            msg = self.format(record)
            day = datetime.fromtimestamp(record.created).date()
            self.acquire()
            try:
                if day != self._day or self._stream is None:
                    self._open_for(day)
                self._stream.write(msg + "\n")
                self._stream.flush()
            finally:
                self.release()
        except Exception:
            self.handleError(record)

    def close(self) -> None:
        """Close the current file."""
        self.acquire()
        try:
            if self._stream is not None:
                try:
                    self._stream.close()
                except OSError:
                    pass
                self._stream = None
        finally:
            self.release()
        super().close()


_DAY_NAME = re.compile(r"-(\d{4}-\d{2}-\d{2})\.log$")


def prune(directory, base: str, keep_days: int, today: Optional[date] = None) -> List[str]:
    """Delete log files older than keep_days: day files by the date in their name (today and
    the keep_days - 1 days before it are kept), and files of the older size-based rotation by
    their modification time.

    Args:
        directory: Log folder.
        base: File name prefix.
        keep_days: Days to keep (at least 1).
        today: Today's date (tests).

    Returns:
        Names of the deleted files.
    """
    keep_days = max(1, int(keep_days))
    today = today or date.today()
    oldest_kept = today - timedelta(days=keep_days - 1)
    mtime_cutoff = time.time() - keep_days * 86400
    deleted = []
    try:
        entries = list(Path(directory).iterdir())
    except OSError:
        return deleted
    for p in entries:
        name = p.name
        if not p.is_file() or not name.startswith(base):
            continue
        m = _DAY_NAME.search(name)
        old = False
        if m and name == f"{base}-{m.group(1)}.log":
            try:
                old = date.fromisoformat(m.group(1)) < oldest_kept
            except ValueError:
                continue
        elif name == f"{base}.log" or re.fullmatch(re.escape(base) + r"\.log\.\d+", name):
            try:
                old = p.stat().st_mtime < mtime_cutoff
            except OSError:
                continue
        if old:
            try:
                os.remove(p)
                deleted.append(name)
            except OSError:
                pass
    return deleted
