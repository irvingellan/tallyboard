"""Optional read-only view of ChatGPT conversations (the ones that run in the cloud).

Off unless config.json has "chatgpt": true. The ChatGPT desktop app keeps a
small catalogue of conversations for its own sidebar and a diagnostic log.
This file reads four things from them, and never a message, a cookie or a login:

* the catalogue: each conversation's title and when it last changed;
* the app's own list of conversations with a turn in progress;
* log lines that say a conversation became active or idle, or that a turn in
  Work mode was prepared or ended;
* one table of ids, because a Work turn is logged under a temporary id.

None of this is a published format. When a signal goes away the conversation
simply stops being shown as running; the rest of the board keeps working.
"""
import calendar
import json
import re
import sqlite3
import time
from pathlib import Path

from sources import read_index
from state import from_dropin

HOME = Path('~/.codex').expanduser()
LOGS = Path('~/Library/Logs/com.openai.codex').expanduser()
RECENT_S = 6 * 3600
MAX_ROWS = 12
HOLD_S = 2 * 3600        # "active" with no further news is believed this long
WORK_HOLD_S = 6 * 3600   # a Work turn says when it ends, so its start is believed longer
STREAM_S = 45            # an answer being written sends several updates a second
SETTLE_S = 300           # a change nobody saw running is listed only once it is this old
CATALOGUE_LAG_S = 300
TAIL_BYTES = 2 * 1024 * 1024
STATUS_SCHEDULED = 4     # seen on conversations that a scheduled task writes to
STATUS_RUNNING = 3       # chatgpt_async_status, seen together with "active-async-turn" in the app's log
THREAD = re.compile(r'^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$')
LINE = re.compile(r'^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)\S*Z .*?\b(chatgpt_conversation_\w+)\b(.*)$')
WORK = re.compile(r'^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)\S*Z .*? IAB_LIFECYCLE (?:(prepared|canceled) local Work session route '
                  r'conversationId=((?:local-chatgpt:)?[0-9a-f-]{36})\b|registered browser sidebar window\b)')
WANTED = (b'chatgpt_conversation_', b'local Work session route', b'registered browser sidebar window')
BINDINGS = 'client-thread-bindings-v1'
FIELD = re.compile(r'\b(conversationId|statusAfter|asyncStatus|updateType)=(\S+)')


def enabled(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8')).get('chatgpt') is True
    except (OSError, ValueError, AttributeError):
        return False


def epoch(parts):
    return float(calendar.timegm(tuple(int(part) for part in parts) + (0, 0, 0)))


def event(line):
    """One log line -> (thread, epoch, kind), or None.

    kind: 'busy' | 'stream' | 'over' for a chat, 'work' | 'worked' for a Work turn, 'answered' when
    the server says a chat has a finished answer, 'restart' (no thread) when the app opened its window."""
    match = WORK.match(line)
    if match:
        kind = {'prepared': 'work', 'canceled': 'worked'}.get(match.group(7), 'restart')
        return match.group(8) or '', epoch(match.groups()[:6]), kind
    match = LINE.match(line)
    if not match:
        return None
    fields = dict(FIELD.findall(match.group(8)))
    thread, name = fields.get('conversationId', ''), match.group(7)
    if not THREAD.match(thread):
        return None
    at = epoch(match.groups()[:6])
    if name.endswith('_refetch_completed'):
        status = fields.get('statusAfter', '')
        return (thread, at, 'busy') if status.startswith('active-') else (thread, at, 'over') if status == 'idle' else None
    if name.endswith('_async_status_updated'):
        return thread, at, 'busy' if fields.get('asyncStatus') == str(STATUS_RUNNING) else 'over'
    if name.endswith('_message_update_applied') or fields.get('updateType') == 'messages':
        return thread, at, 'stream'
    if fields.get('updateType') == 'refetch':
        return thread, at, 'answered'
    return None


class ChatGPTSource:
    def __init__(self, config=None, home=HOME, logs=LOGS):
        self.config, self.home, self.logs = config or {}, Path(home), Path(logs)
        self.turns = {}    # thread -> {'since', 'began', 'until', 'last', 'ended', 'work'}
        self.bound = {}    # temporary id of a Work conversation -> its real id
        self.unbound = []  # Work events whose real id is not known yet
        self.offsets = {}  # log file -> bytes already read
        self.listed = set()
        self.looked = False
        self.links = {}

    # -- what is running -------------------------------------------------
    def note(self, thread, at, kind):
        """One event moves one conversation: it starts or goes on, it ends, or nothing changes."""
        turn = self.turns.setdefault(thread, {'since': None, 'began': None, 'until': 0, 'last': 0, 'ended': None, 'work': False})
        running = turn['since'] is not None
        if turn['work'] and kind not in ('work', 'worked') and not (kind == 'over' and at >= turn['since'] + 5):
            return  # an answer refreshed halfway is not the end of a Work turn; the app calling it idle is
        if kind in ('over', 'worked', 'answered'):
            if running:
                self.finish(turn, at)
            elif kind == 'answered' and at > (turn['ended'] or 0) + STREAM_S:  # an answer nobody saw being written
                turn.update(began=None, last=at, ended=at)
            return
        if not running or at > turn['until'] or kind == 'work':
            turn.update(since=at, began=at, ended=None)
        hold = {'stream': STREAM_S, 'work': WORK_HOLD_S}.get(kind, HOLD_S)
        turn.update(work=kind == 'work', last=max(turn['last'], at), until=max(turn['until'], at + hold))

    @staticmethod
    def finish(turn, at):
        turn.update(since=None, until=0, last=at, ended=at, work=False)

    def expire(self, now):
        for thread, turn in list(self.turns.items()):
            if turn['since'] is not None and now > turn['until']:
                self.finish(turn, turn['last'])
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
                if any(word in line for word in WANTED):
                    found = event(line.decode('utf-8', 'replace'))
                    if found and now - found[1] < RECENT_S:
                        events.append(found)
        self.offsets = {path: at for path, at in self.offsets.items() if path in files}
        waiting, self.unbound = self.unbound + sorted(events, key=lambda found: found[1]), []
        for thread, at, kind in waiting:
            if kind == 'restart':  # whatever the closed app was doing will never be reported as ended
                self.unbound = []
                for other, turn in self.turns.items():
                    if turn['work']:
                        self.note(other, turn['last'], 'worked')
                continue
            real = self.resolve(thread)
            if real:
                self.note(real, at, kind)
            elif now - at < WORK_HOLD_S:
                self.unbound.append((thread, at, kind))
        self.looked = False

    def resolve(self, thread):
        """A Work turn is logged under "local-chatgpt:<id>"; the app keeps which conversation that is."""
        if THREAD.match(thread):
            return thread
        if thread not in self.bound and not self.looked:
            self.looked = True  # at most one look per read
            try:
                row = read_index(self.home / '.codex-global-state.sqlite', lambda link: link.execute(
                    'select value from settings where key = ?', (BINDINGS,)).fetchone())
                table = json.loads(row[0]) if row else {}
                self.bound = {key: value for key, value in table.items() if key.startswith('local-chatgpt:') and THREAD.match(str(value))}
            except (sqlite3.Error, ValueError, TypeError, AttributeError):
                pass
        return self.bound.get(thread)

    # -- the catalogue ---------------------------------------------------
    def rows(self, now):
        database = self.home / 'sqlite' / 'codex.db'
        if not database.exists():
            return [], {}
        return read_index(database, lambda link: (
            link.execute(
                "select thread_id, display_title, source_updated_at, chatgpt_async_status from local_thread_catalog "
                "join local_thread_catalog_hosts using (host_id) where host_kind = 'chatgpt' and missing_candidate = 0 "
                "and source_updated_at > ? order by source_updated_at desc limit 64", (now - 86400,)).fetchall(),
            dict(link.execute('select thread_id, observed_at_ms / 1000.0 from active_chat_turns').fetchall())))

    def record_for(self, row, now):
        thread, title, updated, status = row
        turn = self.turns.get(thread) or {}
        record = {'agent': 'chatgpt', 'session': thread, 'session_title': title or None}
        if turn.get('since') is not None:
            return dict(record, state='running', started_at=turn['since'], updated_at=now)
        ended = turn.get('ended')
        if ended and updated <= ended + CATALOGUE_LAG_S:
            timer = status == STATUS_SCHEDULED and turn.get('began') is None  # a scheduled task reports in: list it quietly
            return dict(record, state='done', started_at=turn.get('began'), ended_at=ended, updated_at=ended, awaiting=True, quiet=timer)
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
        known = {row[0] for row in rows}  # a new conversation runs before the catalogue lists it
        rows = [(thread, None, now, None) for thread, turn in self.turns.items() if turn['since'] is not None and thread not in known] + rows
        found = []
        for row in rows:
            try:
                record = self.record_for(row, now) if THREAD.match(str(row[0])) else None
                item = from_dropin(record, now, self.config) if record else None
            except (ValueError, TypeError, OverflowError):
                item = None
            if item:
                item['touch'] = True
                found.append((item, ('-b', 'com.openai.codex', 'https://chatgpt.com/c/' + row[0])))
        # What runs, then what was seen to end, comes before the merely recent when the list is cut.
        found = sorted(found, key=lambda pair: (pair[0]['state'] != 'running', pair[0]['quiet']))[:MAX_ROWS]
        self.links = {item['id']: link for item, link in found}
        return [item for item, _ in found]
