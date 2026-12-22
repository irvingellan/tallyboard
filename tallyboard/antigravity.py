"""Optional read-only view of Antigravity (Gemini) conversations on this Mac.

Off unless config.json has "antigravity": true. It reads the conversation
index Antigravity keeps for its own sidebar and adds no hook or setting there.
Only a conversation's title and workspace folder reach the tablet.

Status values come from Antigravity's own enum. RUNNING, BUSY and CANCELING
are shown as running, WAITING_FOR_USER as "needs you", IDLE as a finished
turn. Anything else, including values this file has never seen, shows nothing.

The index can stay on RUNNING, with an old time, all through a long turn, even
while a step waits for an answer. So for a running conversation its own database
is asked one more thing: is one of the last steps WAITING? Nothing but that
number is read there, never what was said or done.
"""
import calendar
import json
import os
import re
import sqlite3
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

from sources import read_index
from state import from_dropin

HOME = Path('~/.gemini/antigravity').expanduser()
RECENT_S = 6 * 3600
SILENT_S = 1800         # "running" with no change for this long is a run that died without saying so
MAX_ROWS = 12
RUNNING = ('CASCADE_RUN_STATUS_RUNNING', 'CASCADE_RUN_STATUS_BUSY', 'CASCADE_RUN_STATUS_CANCELING')
WAITING = 'CASCADE_RUN_STATUS_WAITING_FOR_USER'
IDLE = 'CASCADE_RUN_STATUS_IDLE'
STEP_WAITING = 9        # CORTEX_STEP_STATUS_WAITING
STAMP = re.compile(r'^(\d{4})-(\d\d)-(\d\d)[ T](\d\d):(\d\d):(\d\d)(?:\.\d+)?\+00:00$')


def enabled(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8')).get('antigravity') is True
    except (OSError, ValueError, AttributeError):
        return False


def epoch(text):
    """Antigravity's UTC text stamps -> seconds; None for garbage and for year 1 ("never")."""
    match = STAMP.match(str(text or ''))
    if not match or int(match.group(1)) < 2000:
        return None
    return float(calendar.timegm(tuple(int(part) for part in match.groups()) + (0, 0, 0)))


def folder(uris):
    try:
        first = json.loads(uris)[0]
        return os.path.basename(unquote(urlsplit(first).path).rstrip('/')) or None
    except (ValueError, TypeError, IndexError, AttributeError):
        return None


def record_for(row, now, turn, alive=None):
    """turn: what follow() knows about the last question. alive: the conversation's last sign of life."""
    ident, title, status, modified, asked, uris, source = row
    touched, asked_at = epoch(modified), epoch(asked)
    if touched is not None and alive:
        touched = max(touched, alive)
    if touched is not None and status == IDLE:
        touched = turn['ended']
    if touched is None or now - touched > RECENT_S:
        return None
    record = {'agent': 'gemini', 'session': ident, 'project': folder(uris), 'session_title': title or None,
              'updated_at': now, 'started_at': turn['since'] or touched}
    if status in RUNNING:
        if now - touched > SILENT_S:
            return None
        return dict(record, state='running')
    if status == WAITING:
        return dict(record, state='blocked', blocked_since=touched, reason_kind='input', reason='@agy_waiting')
    if status == IDLE and asked_at is not None and not source:  # a person started it, in the app
        # Unless it was seen running, how long it worked is unknown, and one asked about long ago is not news.
        return dict(record, state='done', started_at=turn['since'] if turn['ran'] else None, ended_at=touched, updated_at=touched, awaiting=True,
                    quiet=not turn['ran'] and touched - asked_at > SILENT_S)
    return None


class AntigravitySource:
    def __init__(self, config=None, home=HOME):
        self.config, self.home = config or {}, Path(home)
        self.links = {}
        self.turns = {}  # conversation -> {'asked', 'since', 'ended', 'ran'} for its last question
        self.waits = {}  # conversation -> since when a step of it waits for an answer

    def look(self, row):
        """A running row, corrected by the conversation's own database: (row, time of its last sign of life)."""
        ident, alive = str(row[0]), None
        if row[2] in RUNNING and re.match(r'^[\w-]+$', ident):
            database = self.home / 'conversations' / (ident + '.db')
            for path in (database, Path(str(database) + '-wal')):
                try:
                    alive = max(alive or 0, path.stat().st_mtime)
                except OSError:
                    pass
            try:
                if alive and self._waiting(database):
                    self.waits.setdefault(ident, alive)
                    return row[:2] + (WAITING,) + row[3:], self.waits[ident]
            except sqlite3.Error:
                pass  # busy or changed: the index alone still says that it runs
        self.waits.pop(ident, None)
        return row, alive

    @staticmethod
    def _waiting(database):
        return read_index(database, lambda link: link.execute(
            'select 1 from steps where status = ? and idx > (select max(idx) from steps) - 20 limit 1', (STEP_WAITING,)).fetchone()) is not None

    def rows(self):
        database = self.home / 'conversation_summaries.db'
        if not database.exists():
            return []
        return read_index(database, lambda link: link.execute(
            "select conversation_id, title, status, last_modified_time, last_user_input_time, workspace_uris, source "
            "from conversation_summaries where parent_conversation_id = '' and agent_name = '' and killed = 0 "
            "order by last_modified_time desc limit ?", (MAX_ROWS,)).fetchall())

    def follow(self, row, now):
        """Opening a conversation also changes its time in the index, so the first end seen for a question stands."""
        ident, status, asked = row[0], row[2], row[4]
        turn = self.turns.get(ident)
        if turn is None or turn['asked'] != asked:
            turn = self.turns[ident] = {'asked': asked, 'since': epoch(asked), 'ended': None, 'ran': False}
        if status in RUNNING or status == WAITING:
            if turn['ran'] and turn['ended'] is not None:
                turn['since'] = now  # it went on by itself: a new stretch, not hours of work
            turn.update(ended=None, ran=True)
        elif status == IDLE and turn['ended'] is None:
            turn['ended'] = epoch(row[3])
        return turn

    def read(self, now=None):
        """Raises sqlite3.Error when the index cannot be read, so the caller keeps its last answer."""
        now = time.time() if now is None else now
        items, links, rows = [], {}, self.rows()
        self.turns = {row[0]: self.turns[row[0]] for row in rows if row[0] in self.turns}
        for row in rows:
            try:
                row, alive = self.look(row)
                record = record_for(row, now, self.follow(row, now), alive)
                item = from_dropin(record, now, self.config) if record else None
            except (ValueError, TypeError, OverflowError):
                item = None
            if item:
                item['touch'] = True
                links[item['id']] = ('-b', 'com.google.antigravity')  # the app has no link to one conversation
                items.append(item)
        self.links = links
        return items
