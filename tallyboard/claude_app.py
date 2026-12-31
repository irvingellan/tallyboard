"""Optional read-only view of what the Claude desktop app knows about its conversations.

Off unless config.json has "claude_app": true. The hook reports a session only
while it is open, and the app ends every session when it restarts: a question
nobody had answered yet left the board with it. The app itself keeps one file per
conversation, and writes there what a finished turn still needs from you. This
reads those files, never writes to them, and adds four things to the hook's word:

- a question, or something only you can do, stays listed until you answer;
- what the agent needs shows even when its last line was not a question;
- a scheduled task that only finished, or work that goes on by itself, is nobody's turn;
- what a turn achieved, in the agent's own summary, for the list of what got done today.

Each file also holds that conversation's settings and permissions. Only the few
fields summary() names are kept. The agent's own words reach the tablet only with
"answers": true; without it a row says who is waiting, not for what.
"""
import json
import os
import time
from pathlib import Path

from state import app_session, clean, from_dropin, normalize_config, parse_time

ROOT = Path('~/Library/Application Support/Claude/claude-code-sessions').expanduser()
MAX_BYTES = 8 * 1024 * 1024


def enabled(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8')).get('claude_app') is True
    except (OSError, ValueError, AttributeError):
        return False


def _dict(value):
    return value if isinstance(value, dict) else {}


def _text(value):
    return value.strip() or None if isinstance(value, str) else None


def folder(cwd):
    """The project's folder name; None for the throwaway folders the app makes up."""
    path = _text(cwd)
    return None if not path or 'scratch-workspaces' in path else os.path.basename(path.rstrip('/')) or None


def summary(raw, answers=True):
    """The few fields the board needs from one conversation's file, or None."""
    ident = app_session({'app_session': _dict(raw).get('sessionId')})
    if not ident or not _text(raw.get('cliSessionId')):
        return None
    last, box, turn = _text(raw.get('lastAssistantUuid')), _dict(raw.get('answerBox')), _dict(raw.get('postTurnSummary'))
    judged = bool(last) and turn.get('summarizes_uuid') == last  # else it is about an earlier reply
    need = _text(box.get('ask')) if last and box.get('afterUuid') == last else None
    if not need and judged and (turn.get('status_category') == 'blocked' or turn.get('asks_user') is True):
        need = _text(turn.get('needs_action')) or _text(turn.get('status_detail')) or '@waiting'
    said = _text(_dict(raw.get('turnWrapUp')).get('description')) or last and box.get('afterUuid') == last and _text(box.get('recap'))
    detail = _text(turn.get('status_detail')) if judged else None
    if detail and not said and not detail.endswith('?'):  # terse, but about the result; a question is not one
        said = detail if detail[1:2].isupper() else detail[0].upper() + detail[1:]
    return {
        'app': ident, 'cli': raw['cliSessionId'].strip(), 'title': _text(raw.get('title')), 'project': folder(raw.get('originCwd')),
        'edge': parse_time(raw.get('lastTurnEdgeAt')), 'ended': None if raw.get('turnOpenAt') else parse_time(raw.get('lastTurnEdgeAt')),
        'archived': raw.get('isArchived') is True, 'over': judged, 'alone': bool(raw.get('scheduledTaskId')) or judged and turn.get('goes_on') is True,
        'needs': need if answers or not need else '@waiting',
        'said': said or None if answers else None,
    }


class ClaudeApp:
    def __init__(self, config=None, root=ROOT, answers=False):
        self.config, self.root, self.answers = config or {}, Path(root), answers
        self.keep = normalize_config(self.config)
        self.links = {}
        self.about = []  # every conversation it knows, on the board or not: its name and what its last finished turn achieved
        self.files = {}  # path -> (its time and size, its few fields): only a file that changed is read again

    def chats(self, now):
        files = {}
        for path in sorted(self.root.glob('*/*/local_*.json')):
            known = self.files.get(path)
            try:
                info = path.lstat()
                mark = (info.st_mtime, info.st_size)
                if now - info.st_mtime > self.keep['ask_ttl'] or info.st_size > MAX_BYTES or path.is_symlink():
                    continue
                files[path] = known if known and known[0] == mark else (mark, summary(json.loads(path.read_text(encoding='utf-8')), self.answers))
            except (OSError, ValueError):
                if known:
                    files[path] = known  # caught half written: what it said a moment ago still stands
        self.files = files
        return [chat for _, chat in files.values() if chat]

    def complete(self, items, links, now=None):
        """The hook's items, corrected by what the app knows, plus the sessions only the app still remembers."""
        now = time.time() if now is None else now
        chats = {chat['app']: chat for chat in self.chats(now)}
        owner = {'dropin:claude:%s' % chat['cli']: name for name, chat in chats.items()}
        self.links = {ident: ('claude://claude.ai/epitaxy/' + name,) for ident, name in owner.items()}
        self.about = [{'id': 'dropin:claude:%s' % chat['cli'], 'agent': 'claude', 'agent_label': 'Claude', 'state': 'done', 'session_title': chat['title'], 'said': chat['said'],
                       'ask': chat['needs'], 'awaiting': not chat['alone'], 'quiet': chat['alone'],
                       'ended_at': chat['edge']} for chat in chats.values()]  # of one at work, when it started again: until then this was the news
        out, known = [], {item['id'] for item in items}
        for item in items:
            name = owner.get(item['id']) or links.get(item['id'], ('',))[0].rsplit('/', 1)[-1]
            chat = chats.pop(name, None)
            if chat and chat['title']:
                item = dict(item, session_title=clean(chat['title'], 60))
            if chat and item['awaiting']:
                if chat['archived']:
                    continue
                ask = item['ask'] or chat['needs']
                item = dict(item, awaiting=False, quiet=True) if chat['alone'] and not ask else dict(item, ask=ask)
                if chat['said'] and chat['ended'] and chat['ended'] >= item['ended_at'] - 5:  # about this turn, not the one before
                    item['said'] = clean(chat['said'], 220)
            out.append(item)
        for chat in chats.values():
            item = self.recall(chat, now)
            if item and item['id'] not in known:
                known.add(item['id'])
                out.append(item)
        return out

    def recall(self, chat, now):
        """A conversation the hook no longer reports: listed if it still waits, and never announced again."""
        limit = self.keep['ask_ttl'] if chat['needs'] else self.keep['awaiting_ttl'] if chat['over'] and not chat['alone'] else 0
        if chat['archived'] or not chat['ended'] or now - chat['ended'] >= limit:
            return None
        return from_dropin({'agent': 'claude', 'session': chat['cli'], 'app_session': chat['app'], 'session_title': chat['title'], 'project': chat['project'],
                            'state': 'done', 'updated_at': chat['ended'], 'ended_at': chat['ended'], 'awaiting': True, 'quiet': True,
                            'ask': chat['needs'], 'said': chat['said']}, now, self.config)
