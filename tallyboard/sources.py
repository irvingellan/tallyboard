"""Read-only sources for Tallyboard.

Every source returns agent-neutral work items (see state.py). Nothing here
answers an agent, approves anything, or talks to anything off this computer.
"""
import json
import sqlite3
import threading
import time
from pathlib import Path
from urllib.parse import quote

from state import app_session, from_dropin

MAX_DROPIN_BYTES = 16 * 1024
MAX_DROPIN_FILES = 32
KEEP_S = 30  # a source that cannot be read keeps its last answer this long, then shows nothing


def _ask(database, how, question):
    link = sqlite3.connect('file:%s?%s' % (quote(str(database)), how), uri=True, timeout=1)
    try:
        return question(link)
    finally:
        link.close()


def read_index(database, question):
    """question(connection) -> its answer, from another app's SQLite index opened read-only.

    Closed cleanly, a write-ahead index has no side files, and some SQLite builds
    cannot open it read-only then. With no -wal file nothing is pending: read the
    file as it is."""
    try:
        return _ask(database, 'mode=ro', question)
    except sqlite3.OperationalError as error:
        if 'unable to open' not in str(error) or not Path(database).exists() or Path(str(database) + '-wal').exists():
            raise
        return _ask(database, 'mode=ro&immutable=1', question)


def _changed(path):
    try:
        return path.lstat().st_mtime
    except OSError:
        return 0


class DropinSource:
    """Status files any local agent may write into <state-dir>/agents.d/.

    This is how an agent appears on the board without the board knowing
    anything about it: the Claude Code hook writes one file per session.
    """

    def __init__(self, directory, config=None):
        self.directory = Path(directory)
        self.config = config or {}
        self.links = {}  # item id -> arguments for macOS `open`, for the touch-to-open action

    def read(self, now=None):
        now = time.time() if now is None else now
        items, links = [], {}
        try:
            newest = sorted(self.directory.glob('*.json'), key=_changed, reverse=True)[:MAX_DROPIN_FILES]
            paths = sorted(newest)  # in a steady order, whoever wrote last
        except OSError:
            return items
        for path in paths:
            try:
                if path.is_symlink() or path.stat().st_size > MAX_DROPIN_BYTES:
                    continue
                with path.open('rb') as handle:
                    body = handle.read(MAX_DROPIN_BYTES + 1)
                if len(body) > MAX_DROPIN_BYTES:
                    continue
                record = json.loads(body.decode('utf-8'))
                item = from_dropin(record, now, self.config)
            except (OSError, ValueError, TypeError, OverflowError):
                continue
            if item:
                items.append(item)
                if item['touch']:
                    links[item['id']] = ('claude://claude.ai/epitaxy/' + app_session(record),)
        self.links = links
        return items


class Collector:
    """Single-flight cache so a slow source can never stack up requests."""

    def __init__(self, dropin, min_interval=2.5, extra=(), app=None):
        self.dropin = dropin
        self.app = app  # completes the hook's items with what the agent's own app knows about them
        self.min_interval = min_interval
        self.extra = list(extra)  # further read-only sources, each with read() -> items
        self._kept = {}           # source index -> (its last good answer, when)
        self._lock = threading.Lock()
        self._at = None  # monotonic() may start near zero, so 0.0 is not "never"
        self._value = []

    def link(self, item_id):
        """What `open` needs to bring this item's own app forward, or None."""
        for source in [self.dropin, self.app] + self.extra:
            found = getattr(source, 'links', {}).get(item_id)
            if found:
                return found
        return None

    def snapshot(self):
        """-> items"""
        if self._at is not None and time.monotonic() - self._at < self.min_interval:
            return self._value
        if not self._lock.acquire(blocking=False):
            return self._value  # someone else is refreshing; serve what we have
        try:
            items = self.dropin.read()
            if self.app:
                try:
                    items = self.app.complete(items, self.dropin.links)
                except Exception:
                    pass  # its files belong to another program: without them the hook still fills the board
            for index, source in enumerate(self.extra):
                try:
                    self._kept[index] = (source.read(), time.monotonic())
                except Exception:
                    # A busy index must not make its sessions blink out for one poll:
                    # that would re-ring the chime and forget waved-off rows. One that stays
                    # unreadable must not leave "running" on the screen for ever either.
                    if index in self._kept and time.monotonic() - self._kept[index][1] > KEEP_S:
                        del self._kept[index]
                items = items + self._kept.get(index, ([], 0))[0]
            self._value = items
            self._at = time.monotonic()
        finally:
            self._lock.release()
        return self._value
