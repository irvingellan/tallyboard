"""Optional read-only view of Codex sessions on this Mac.

Off unless config.json has "codex": true. It never writes to ~/.codex and adds
no hook there: it asks Codex's own thread index (opened read-only) which
threads were touched in the last hours, then follows each thread's log for
three things: a turn started or finished, Codex asked you something, you wrote
back. The log says "finished" for a turn that broke off too, so Codex's own
history (also opened read-only) is asked which of them failed, and why.

What reaches the tablet is the thread's name, its title as Codex stores it (the
first line of your first message), the folder, the branch and the error. Only
with "answers": true does one line of Codex's own words follow: the question it
is asking, or a finished turn's closing question or first line.
"""
import json
import os
import re
import sqlite3
import time
from pathlib import Path

from sources import read_index
from state import closing, from_dropin

HOME = Path('~/.codex').expanduser()
RECENT_S = 6 * 3600
MAX_THREADS = 12
TAIL_BYTES = 4 * 1024 * 1024
SILENT_S = 2700  # Codex works on after it asks: a log silent this long belongs to a thread that is gone
INTERACTIVE = ('cli', 'vscode')  # a person is on the other end; "exec" and sub-agents answer to a program
THREAD = re.compile(r'^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$')
MARKERS = (b'"task_started"', b'"task_complete"', b'"turn_aborted"', b'"questions"', b'"UserMessage"')


def enabled(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8')).get('codex') is True
    except (OSError, ValueError, AttributeError):
        return False


def answers_enabled(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8')).get('answers') is True
    except (OSError, ValueError, AttributeError):
        return False


class Log:
    """What a thread's log says now: its newest turn, and the question still open in it.

    The log only grows, so each look reads what was added since the last one:
    Codex works on after it asks, and megabytes may follow before anyone answers."""

    def __init__(self):
        self.offset = 0
        self.kind = self.at = self.asked = None
        self.turn = {}

    def read(self, path):
        with open(path, 'rb') as handle:
            size = handle.seek(0, os.SEEK_END)
            if size < self.offset:
                self.__init__()  # another file under the same name
            handle.seek(max(self.offset, size - TAIL_BYTES))
            lines = handle.read().split(b'\n')
            self.offset = handle.tell() - len(lines.pop())  # an unfinished last line waits for the next look
        for line in lines:
            if any(marker in line for marker in MARKERS):
                self.note(line)

    def note(self, line):
        try:
            entry = json.loads(line.decode('utf-8'))
        except ValueError:
            return
        payload = entry.get('payload') if isinstance(entry, dict) and entry.get('type') == 'event_msg' else None
        if not isinstance(payload, dict):
            return
        kind, item = payload.get('type'), payload.get('item')
        if kind == 'task_started':
            self.kind, self.at, self.turn, self.asked = 'running', _number(payload.get('started_at')), payload, None
        elif kind in ('task_complete', 'turn_aborted'):
            self.kind, self.at, self.turn = 'done', _number(payload.get('completed_at')), payload
        elif kind == 'item_completed' and isinstance(item, dict):
            if item.get('type') == 'UserMessage':
                self.asked = None  # an answer arrives as an ordinary message
            elif isinstance(item.get('questions'), list) and item['questions']:
                self.asked = {'at': (_number(payload.get('completed_at_ms')) or 0) / 1000 or None, 'text': question(item['questions'])}


def question(rows):
    text = ' '.join(str(rows[0].get('title') or '').split()) if isinstance(rows[0], dict) else ''
    more = ' (+%d)' % (len(rows) - 1) if len(rows) > 1 else ''
    return text[:200] + more if text else None


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def record_for(row, now, log, answers=False):
    """One thread row and its log -> a drop-in style record, or None when there is nothing to show."""
    ident, rollout, updated, source, cwd, title, name, branch = row
    try:
        touched = os.stat(rollout).st_mtime
        log.read(rollout)
    except (OSError, TypeError):
        return None
    interactive = source in INTERACTIVE
    record = {'agent': 'codex', 'session': ident, 'project': os.path.basename(str(cwd).rstrip('/')) or None,
              'session_title': name or None, 'title': (title or '').splitlines()[0][:140] if title else None,
              'branch': branch, 'updated_at': touched}
    if log.kind != 'done':  # or no marker at all: a long turn pushed its start out of the tail
        record.update(state='running', started_at=log.at or touched)
        if log.asked and interactive and now - touched < SILENT_S:
            record.update(state='blocked', blocked_since=log.asked['at'] or touched, reason_kind='input',
                          reason=answers and log.asked['text'] or '@question')
        return record
    if not interactive:
        return None  # a finished background run is nobody's turn
    ended = log.at or touched
    if answers:
        record['ask'], record['said'] = (log.asked['text'], None) if log.asked else closing(log.turn.get('last_agent_message'))
    record.update(state='done', started_at=_number(log.turn.get('started_at')), ended_at=ended, updated_at=ended, awaiting=True)
    return record


class CodexSource:
    def __init__(self, config=None, home=HOME, answers=False):
        self.config, self.home, self.answers = config or {}, Path(home), answers
        self.links = {}
        self.logs = {}

    def rows(self, now):
        database = self.home / 'state_5.sqlite'
        if not database.exists():
            return []
        return read_index(database, lambda link: link.execute(
            'select id, rollout_path, updated_at, source, cwd, title, name, git_branch from threads '
            'where archived = 0 and attached_thread_parent_id is null and updated_at > ? '
            'order by updated_at desc limit ?', (int(now - RECENT_S), MAX_THREADS)).fetchall())

    def scheduled(self):
        """Threads an automation writes to on a timer: their results are nobody's turn."""
        database = self.home / 'sqlite' / 'codex.db'
        if not database.exists():
            return set()
        try:
            return {row[0] for row in read_index(database, lambda link: link.execute(
                'select target_thread_id from automations where target_thread_id is not null').fetchall())}
        except sqlite3.Error:  # an older app without automations
            return set()

    def failures(self, turns):
        """[(thread, turn)] -> {thread: error} for those that broke off."""
        database = self.home / 'thread_history_1.sqlite'
        if not turns or not database.exists():
            return {}
        ask = "select error_json from thread_turns where thread_id = ? and turn_id = ? and status = 'failed'"
        try:
            found = read_index(database, lambda link: [(thread, link.execute(ask, (thread, turn)).fetchone()) for thread, turn in turns])
        except sqlite3.OperationalError as error:
            if 'no such' not in str(error):
                raise
            return {}  # another version's layout
        return {thread: row[0] for thread, row in found if row}

    def read(self, now=None):
        """Raises sqlite3.Error when the index cannot be read, so the caller keeps its last answer."""
        now = time.time() if now is None else now
        items, links, scheduled, rows = [], {}, self.scheduled(), self.rows(now)
        self.logs = {row[1]: self.logs.get(row[1]) or Log() for row in rows}
        records = [record_for(row, now, self.logs[row[1]], self.answers) for row in rows]
        failed = self.failures([(row[0], self.logs[row[1]].turn.get('turn_id')) for row, record in zip(rows, records)
                                if record and record['state'] == 'done'])
        for row, record in zip(rows, records):
            try:
                if row[0] in failed:
                    record.update(state='failed', reason=failed[row[0]])
                if record and record.get('awaiting') and row[0] in scheduled:
                    record['awaiting'], record['quiet'] = False, True
                item = from_dropin(record, now, self.config) if record else None
            except (ValueError, TypeError, OverflowError):
                item = None
            if item:
                if THREAD.match(str(row[0])):
                    item['touch'] = True
                    links[item['id']] = ('codex://threads/' + row[0],)
                items.append(item)
        self.links = links
        return items
