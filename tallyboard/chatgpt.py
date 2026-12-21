"""Optional read-only view of ChatGPT conversations (the ones that run in the cloud).

Off unless config.json has "chatgpt": true. The ChatGPT desktop app keeps a
small catalogue of conversations for its own sidebar and a diagnostic log.
This file reads three things from them, and never a message, a cookie or a login:

* the catalogue: each conversation's title and when it last changed;
* the app's own list of conversations with a turn in progress;
* log lines that say a conversation became active or idle.

None of this is a published format. When a signal goes away the conversation
simply stops being shown as running; the rest of the board keeps working.
"""
import calendar
import json
import re
import sqlite3
import time
from pathlib import Path

from state import from_dropin

HOME = Path('~/.codex').expanduser()
LOGS = Path('~/Library/Logs/com.openai.codex').expanduser()
RECENT_S = 6 * 3600
MAX_ROWS = 12
HOLD_S = 2 * 3600        # "active" with no further news is believed this long
STREAM_S = 45            # an answer being written sends several updates a second
SETTLE_S = 300           # a change nobody saw running is listed only once it is this old
CATALOGUE_LAG_S = 300
TAIL_BYTES = 2 * 1024 * 1024
STATUS_RUNNING = 3       # chatgpt_async_status, seen together with "active-async-turn" in the app's log
THREAD = re.compile(r'^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$')
LINE = re.compile(r'^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)\S*Z .*?\b(chatgpt_conversation_\w+)\b(.*)$')
FIELD = re.compile(r'\b(conversationId|statusAfter|asyncStatus|updateType)=(\S+)')


def enabled(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8')).get('chatgpt') is True
    except (OSError, ValueError, AttributeError):
        return False


def event(line):
    """One log line -> (thread, epoch, 'busy' | 'stream' | 'over'), or None."""
    match = LINE.match(line)
    if not match:
        return None
    fields = dict(FIELD.findall(match.group(8)))
    thread, name = fields.get('conversationId', ''), match.group(7)
    if not THREAD.match(thread):
        return None
    at = float(calendar.timegm(tuple(int(part) for part in match.groups()[:6]) + (0, 0, 0)))
    if name.endswith('_refetch_completed'):
        status = fields.get('statusAfter', '')
        return (thread, at, 'busy') if status.startswith('active-') else (thread, at, 'over') if status == 'idle' else None
    if name.endswith('_async_status_updated'):
        return thread, at, 'busy' if fields.get('asyncStatus') == str(STATUS_RUNNING) else 'over'
    if name.endswith('_message_update_applied') or fields.get('updateType') == 'messages':
        return thread, at, 'stream'
    return None


class ChatGPTSource:
    def __init__(self, config=None, home=HOME, logs=LOGS):
        self.config, self.home, self.logs = config or {}, Path(home), Path(logs)
        self.turns = {}    # thread -> {'since', 'began', 'until', 'last', 'ended'}
        self.offsets = {}  # log file -> bytes already read
        self.listed = set()
        self.links = {}

    # -- what is running -------------------------------------------------
    def note(self, thread, at, kind):
        turn = self.turns.setdefault(thread, {'since': None, 'began': None, 'until': 0, 'last': 0, 'ended': None})
        if kind == 'over':
            if turn['since'] is not None:
                turn.update(since=None, until=0, last=at, ended=at)
            return
        if turn['since'] is None or at > turn['until']:
            turn.update(since=at, began=at, ended=None)
        turn.update(last=max(turn['last'], at), until=max(turn['until'], at + (HOLD_S if kind == 'busy' else STREAM_S)))

    def expire(self, now):
        for thread, turn in list(self.turns.items()):
            if turn['since'] is not None and now > turn['until']:
                turn.update(since=None, ended=turn['last'])
            if turn['since'] is None and now - (turn['ended'] or 0) > RECENT_S:
                del self.turns[thread]

    def follow_logs(self, now):
        """Read only what the app appended since the last look."""
        try:
            days = sorted(path for path in self.logs.glob('[0-9]*/[0-9]*/[0-9]*') if path.is_dir())[-2:]
            files = [path for day in days for path in day.glob('*.log') if now - path.stat().st_mtime < RECENT_S]
        except OSError:
            return
        events = []
        for path in files:
            try:
                size = path.stat().st_size
                start = self.offsets.get(path)
                if start is None or start > size:
                    start = max(0, size - TAIL_BYTES)
                if start == size:
                    continue
                with path.open('rb') as handle:
                    handle.seek(start)
                    body = handle.read(TAIL_BYTES)
            except OSError:
                continue
            whole = body.rfind(b'\n') + 1  # a line still being written waits for the next look
            if not whole and len(body) == TAIL_BYTES:
                whole = len(body)
            self.offsets[path] = start + whole
            for line in body[:whole].split(b'\n'):
                if b'chatgpt_conversation_' in line:
                    found = event(line.decode('utf-8', 'replace'))
                    if found and now - found[1] < RECENT_S:
                        events.append(found)
        self.offsets = {path: at for path, at in self.offsets.items() if path in files}
        for thread, at, kind in sorted(events, key=lambda found: found[1]):
            self.note(thread, at, kind)

    # -- the catalogue ---------------------------------------------------
    def rows(self, now):
        database = self.home / 'sqlite' / 'codex.db'
        if not database.exists():
            return [], {}
        link = sqlite3.connect('file:%s?mode=ro' % database, uri=True, timeout=1)
        try:
            rows = link.execute(
                "select thread_id, display_title, source_updated_at, chatgpt_async_status from local_thread_catalog "
                "join local_thread_catalog_hosts using (host_id) where host_kind = 'chatgpt' and missing_candidate = 0 "
                "and source_updated_at > ? order by source_updated_at desc limit 64", (now - 86400,)).fetchall()
            active = dict(link.execute('select thread_id, observed_at_ms / 1000.0 from active_chat_turns').fetchall())
        finally:
            link.close()
        return rows, active

    def record_for(self, row, now):
        thread, title, updated, _ = row
        turn = self.turns.get(thread) or {}
        record = {'agent': 'chatgpt', 'session': thread, 'session_title': title or None}
        if turn.get('since') is not None:
            return dict(record, state='running', started_at=turn['since'], updated_at=now)
        ended = turn.get('ended')
        if ended and updated <= ended + CATALOGUE_LAG_S:
            return dict(record, state='done', started_at=turn.get('began'), ended_at=ended, updated_at=ended, awaiting=True)
        if not SETTLE_S <= now - updated <= RECENT_S:
            return None
        # It changed and nobody saw it run: list it, without a "finished" screen or a sound.
        return dict(record, state='done', ended_at=updated, updated_at=updated, awaiting=True, quiet=True)

    def read(self, now=None):
        """Raises sqlite3.Error when the catalogue cannot be read, so the caller keeps its last answer."""
        now = time.time() if now is None else now
        rows, active = self.rows(now)
        self.follow_logs(now)
        listed = {thread for thread, at in active.items() if THREAD.match(str(thread)) and now - at < HOLD_S}
        for thread in listed:
            self.note(thread, now if thread in self.listed else min(now, active[thread]), 'busy')
        for thread in self.listed - listed:
            self.note(thread, now, 'over')
        self.listed = listed
        for thread, _, updated, status in rows:
            turn = self.turns.get(thread)
            if status == STATUS_RUNNING and now - updated < HOLD_S and turn is None:
                self.note(thread, updated, 'busy')
        self.expire(now)
        items, links = [], {}
        for row in rows:
            try:
                record = self.record_for(row, now) if THREAD.match(str(row[0])) else None
                item = from_dropin(record, now, self.config) if record else None
            except (ValueError, TypeError, OverflowError):
                item = None
            if item and len(items) < MAX_ROWS:
                item['touch'] = True
                links[item['id']] = ('-b', 'com.openai.codex', 'https://chatgpt.com/c/' + row[0])
                items.append(item)
        self.links = links
        return items
