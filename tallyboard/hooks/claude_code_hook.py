#!/usr/bin/env python3
"""Optional Claude Code hook: publishes this session's status to Tallyboard.

Wire it to UserPromptSubmit, PreToolUse (AskUserQuestion), PermissionRequest,
PostToolUse, Notification, Stop and SessionEnd (see README.md).
It writes one small JSON file per session into <state-dir>/agents.d/ and
nothing else: no network, no stdout, and it always exits 0 so it can never
block a Claude Code turn.
"""
import fcntl
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

STATE_DIR = Path(os.environ.get('TALLYBOARD_STATE_DIR', '~/.local/state/tallyboard')).expanduser()
STALE_FILE_S = 2 * 86400
APP_SESSIONS = Path('~/Library/Application Support/Claude/claude-code-sessions').expanduser()
EVENT_LOG_BYTES = 64 * 1024
TURN_LOG_BYTES = 512 * 1024
LOOKUP_RETRY_S = 30


def _git(cwd, *args):
    try:
        out = subprocess.run(('git', '-C', cwd) + args, capture_output=True, text=True, timeout=2)
        return out.stdout.strip() or None if out.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def branch_of(cwd):
    return _git(cwd, 'rev-parse', '--abbrev-ref', 'HEAD')


def project_of(cwd):
    common = _git(cwd, 'rev-parse', '--git-common-dir')
    if common:  # worktrees report the real repository, not the worktree folder
        return (Path(cwd) / common).resolve().parent.name
    return Path(cwd).name


def desktop_session(cli_session, root=None):
    """The Claude desktop app's own id and title for this session, if it is one of its sessions.

    Lets the console show the name you see in the sidebar and open the
    session on a tap. Only the newest few files are read; terminal sessions
    simply have no match."""
    try:
        files = sorted((root or APP_SESSIONS).glob('*/*/local_*.json'), key=lambda p: p.stat().st_mtime, reverse=True)[:12]
    except OSError:
        return None, None
    for path in files:
        try:
            text = path.read_text(encoding='utf-8')
            if cli_session not in text:
                continue
            data = json.loads(text)
        except (OSError, ValueError):
            continue
        if data.get('cliSessionId') == cli_session and isinstance(data.get('sessionId'), str):
            title = data.get('title')
            return data['sessionId'], title[:60] if isinstance(title, str) and title.strip() else None
    return None, None


SERVERS = {'Claude_Browser': '@browser', 'claude-in-chrome': '@chrome', 'computer-use': '@computer'}


def activity(tool, tool_input):
    """What the session is doing right now, from the tool it is about to run.

    Only the tool's name, a file's base name, or the short description the
    agent itself wrote for a command: never the command, a path or content.
    Phrases the board words itself are codes ("@editing:state.py") that the
    page turns into the viewer's language."""
    given = tool_input if isinstance(tool_input, dict) else {}
    name = os.path.basename(str(given.get('file_path') or given.get('notebook_path') or ''))[:40]
    if tool == 'Bash':
        said = ' '.join(str(given.get('description') or '').split())
        return said.lstrip('@')[:60] or '@command'
    if tool in ('Edit', 'Write', 'NotebookEdit'):
        return '@editing:%s' % name if name else '@editing_files'
    if tool == 'Read':
        return '@reading:%s' % name if name else '@reading_files'
    if tool in ('Grep', 'Glob', 'ToolSearch'):
        return '@searching'
    if tool in ('WebSearch', 'WebFetch'):
        return '@web'
    if tool in ('Agent', 'Task'):
        return '@subagent'
    if tool.startswith('mcp__'):
        server = tool.split('__')[1] if tool.count('__') >= 2 else ''
        if re.match(r'^[0-9a-f]{8}-', server) or not server:
            return '@connector'
        return SERVERS.get(server) or '@using:%s' % server.replace('_', ' ')[:40]
    return None


# Whole blocks the harness adds around what a person typed: reminders, notices
# from other sessions, pasted text. Their inner lines look like ordinary prose.
_BLOCK = re.compile(r'<([a-z][\w-]*)(?:\s[^>]*)?>.*?</\1(?:\s[^>]*)?>', re.S)


def typed_line(prompt):
    """The first line the person actually typed, or None."""
    for line in _BLOCK.sub('', str(prompt or '')).splitlines():
        line = line.strip()
        if line and line[0] not in '<[>':
            return line[:140]
    return None


STEP_STATES = {'pending': 'next', 'in_progress': 'now', 'completed': 'done'}


def plan_after(plan, tool, given):
    """The agent's own checklist after this call: [{'t': text, 's': next|now|done}] or None.

    Understands the desktop app's update_plan (a full list, "advance", or
    1-based "done"/"start") and TodoWrite (always a full list)."""
    given = given if isinstance(given, dict) else {}
    rows = given.get('todos') if tool == 'TodoWrite' else given.get('items')
    if isinstance(rows, list):
        steps = [{'t': ' '.join(str(row.get('content') or '').split())[:90], 's': STEP_STATES.get(row.get('status'), 'next')}
                 for row in rows[:12] if isinstance(row, dict) and str(row.get('content') or '').strip()]
        return steps or None
    steps = [dict(step) for step in plan or []]
    if not steps:
        return None
    if given.get('advance') is True:
        for index, step in enumerate(steps):
            if step['s'] == 'now' and any(later['s'] == 'next' for later in steps):
                steps[index]['s'] = 'done'
        for step in steps:
            if step['s'] == 'next':
                step['s'] = 'now'
                break
    for number in given.get('done') if isinstance(given.get('done'), list) else []:
        if isinstance(number, int) and 1 <= number <= len(steps):
            steps[number - 1]['s'] = 'done'
    start = given.get('start')
    if isinstance(start, int) and not isinstance(start, bool) and 1 <= start <= len(steps):
        for step in steps:
            step['s'] = 'next' if step['s'] == 'now' else step['s']
        steps[start - 1]['s'] = 'now'
    return steps


def closing(message):
    """(question, headline) from the agent's last message: what it wants to know, or what it said first."""
    text = re.sub(r'```.*?(?:```|$)', '', str(message or ''), flags=re.S)
    lines = []
    for line in text.splitlines():
        line = re.sub(r'!?\[([^\]]*)\]\([^)]*\)', r'\1', line)
        line = re.sub(r'[*`]+|^\s*(?:#+|>|[-•]|\d+[.)])\s+', '', line).strip()
        if line and not line.startswith(('|', '---', '<')):
            lines.append(line)
    if not lines:
        return None, None
    if lines[-1].endswith('?'):
        ask = lines[-1]
        if len(ask) > 200:
            ask = re.split(r'(?<=[.!?])\s+', ask)[-1]
        return ask[:220], None
    return None, lines[0][:220]


def asked(event):
    """The question itself, when the agent asks one through the question card."""
    given = event.get('tool_input') if isinstance(event.get('tool_input'), dict) else {}
    rows = given.get('questions') if isinstance(given.get('questions'), list) else []
    text = ' '.join(str(rows[0].get('question') or '').split()) if rows and isinstance(rows[0], dict) else ''
    more = ' (+%d)' % (len(rows) - 1) if text and len(rows) > 1 else ''
    return text[:200] + more if text else '@question'


def permission(event, tool):
    """What the agent wants to do, in its own short description; never the command itself."""
    given = event.get('tool_input') if isinstance(event.get('tool_input'), dict) else {}
    said = ' '.join(str(given.get('description') or '').split())[:120] if tool == 'Bash' else ''
    return '@permission_for:%s' % said if said else '@permission:%s' % tool[:40] if tool else '@permission'


def _working_alone(event):
    """The turn ended but subagents or a workflow will wake the session by themselves."""
    tasks = event.get('background_tasks')
    return any(isinstance(task, dict) and task.get('type') in ('subagent', 'workflow') and task.get('status') in ('running', 'pending')
               for task in tasks) if isinstance(tasks, list) else False


def _waiting(record, now, reason, kind, notice=False):
    # A question also raises a permission-style prompt in the app: it stays a question.
    if kind == 'approval' and record.get('state') == 'blocked' and record.get('reason_kind') == 'input':
        return
    if notice and record.get('state') == 'blocked':
        return  # the generic notice repeats what a better sentence already says
    if record.get('state') != 'blocked':
        record['blocked_since'] = now
    record.update(state='blocked', reason=reason, reason_kind=kind)


def answers_enabled():
    """Whether config.json lets a line of the agent's own reply reach the board. Off unless it says so."""
    try:
        return json.loads((STATE_DIR / 'config.json').read_text(encoding='utf-8')).get('answers') is True
    except (OSError, ValueError, AttributeError):
        return False


def apply(event, record, now, answers=False):
    """Pure transition: (hook payload, previous record, now) -> record or None (= remove)."""
    name = event.get('hook_event_name')
    cwd = event.get('cwd') or os.getcwd()
    tool = str(event.get('tool_name') or '')[:160]  # shortened where it is shown: a connector's name has to be whole to be read
    record = dict(record or {})
    if name == 'SessionEnd':
        return None
    record.update(agent='claude', session=str(event.get('session_id') or 'default')[:64], updated_at=now)
    if not record.get('project'):  # asks git, so once per session
        record['project'] = project_of(cwd)
    live = record.get('state') in ('running', 'blocked')
    if name == 'UserPromptSubmit':
        # Harness notices (task notifications, reminders, pasted blocks) also arrive as prompts;
        # only a line the person actually typed may rename what the session is doing.
        typed = typed_line(event.get('prompt'))
        if typed or not live:
            record.update(started_at=now, active_since=now, title=typed or record.get('title'), plan=None)
        record.update(ask=None, said=None)
        record.update(state='running', branch=branch_of(cwd), reason=None, ended_at=None, awaiting=False, detail='@thinking')
    elif name in ('PermissionRequest', 'PreToolUse') and tool == 'AskUserQuestion' and live:
        _waiting(record, now, asked(event) if answers else '@question', 'input')
    elif name == 'PermissionRequest' and live:
        _waiting(record, now, permission(event, tool), 'approval')
    elif name == 'PreToolUse' and live and tool.endswith(('__update_plan', 'TodoWrite')):
        # the checklist itself is the news; it must not replace what the session is doing
        record.update(state='running', reason=None, plan=plan_after(record.get('plan'), tool, event.get('tool_input')))
    elif name == 'PreToolUse' and live:
        record.update(state='running', reason=None, detail=activity(tool, event.get('tool_input')) or record.get('detail'))
    elif name == 'Notification':
        # idle_prompt only ever follows Stop, when the turn is already "done"
        if event.get('notification_type') == 'permission_prompt' and live:
            wanted = re.search(r'permission to use (\S+)', str(event.get('message') or ''))
            _waiting(record, now, '@permission:%s' % wanted.group(1)[:40] if wanted else '@permission', 'approval', notice=True)
    elif name == 'Stop':
        if live and _working_alone(event):
            record.update(state='running', reason=None, detail='@subagents')
        elif live:
            ask, said = closing(event.get('last_assistant_message'))
            record['ask'], record['said'] = (ask, said) if answers else (None, None)
            if record.get('plan') and not ask:  # an ordinary end checks off the step in progress
                record['plan'] = [dict(step, s='done') if step['s'] == 'now' else step for step in record['plan']]
            record.update(state='done', ended_at=now, reason=None, awaiting=True, detail=None)  # the turn ended: the person's move
    elif name == 'PostToolUse' and record.get('state') == 'blocked':
        record.update(state='running', reason=None, detail='@thinking')  # a tool ran, so the person already answered
    return record if record.get('state') else None


def _housekeeping(folder, event, now):
    """Sessions that never said goodbye, and a tiny log of which events really fire."""
    if event.get('hook_event_name') != 'UserPromptSubmit':
        return
    for stale in folder.glob('claude--*.json'):
        try:
            if now - stale.stat().st_mtime > STALE_FILE_S:
                stale.unlink()
        except OSError:
            pass


def stretch(previous, record, now):
    """The stretch of real work this event closes, as a log line, or None.

    A turn that stops to ask counts up to the question and again from the
    answer: the hours a question waits for a person are not work."""
    was, state = (previous or {}).get('state'), record.get('state')
    if was == 'blocked' and state == 'running':
        record['active_since'] = now
    if was != 'running' or state not in ('blocked', 'done'):
        return {'s': round(now), 'e': round(now), 'id': record['session'][:8]} if was == 'blocked' and state == 'done' else None
    start = previous.get('active_since') or previous.get('started_at')
    if not start:
        return None
    line = {'s': round(start), 'e': round(now), 'id': record['session'][:8]}
    return dict(line, part=True) if state == 'blocked' else line


def _remember(line):
    """Start, end and a short session id per stretch, no text: the day line on the idle screen."""
    try:
        path = STATE_DIR / 'turns.jsonl'
        if path.exists() and path.stat().st_size > TURN_LOG_BYTES:
            path.write_text(''.join(path.read_text(encoding='utf-8').splitlines(True)[-2000:]), encoding='utf-8')
        with path.open('a', encoding='utf-8') as handle:
            handle.write(json.dumps(line) + '\n')
    except OSError:
        pass


def _log(event, now):
    try:
        path = STATE_DIR / 'hook-events.log'
        if path.exists() and path.stat().st_size > EVENT_LOG_BYTES:
            path.write_text('', encoding='utf-8')
        with path.open('a', encoding='utf-8') as handle:  # event names only, never content
            handle.write('%s %s %s %s\n' % (time.strftime('%m-%d %H:%M:%S', time.localtime(now)),
                                            str(event.get('session_id') or '')[:8], event.get('hook_event_name'),
                                            event.get('notification_type') or event.get('tool_name') or ''))
    except OSError:
        pass


def main():
    try:
        event = json.load(sys.stdin)
        now = time.time()
        session = ''.join(c for c in str(event.get('session_id') or 'default') if c.isalnum() or c in '-_')[:64]
        folder = STATE_DIR / 'agents.d'
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / ('claude--%s.json' % session)
        _log(event, now)
        # Parallel tool calls run their hooks at the same time: without a lock one
        # of them would write back a record that misses the other's change.
        guard = open(str(folder / '.lock'), 'w')
        fcntl.flock(guard, fcntl.LOCK_EX)  # released when the process ends
        try:
            previous = json.loads(target.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            previous = None
        record = apply(event, previous, now, answers_enabled())
        edge = event.get('hook_event_name') in ('UserPromptSubmit', 'Stop')
        # The app names a new session a little after its first prompt, so keep asking for a while.
        unnamed = record is not None and not record.get('session_title') and now - (record.get('started_at') or 0) < 900
        if record is not None and (edge or (unnamed and now - (record.get('looked_at') or 0) > LOOKUP_RETRY_S)):
            app_id, title = desktop_session(record['session'])
            record['looked_at'] = now
            if app_id:
                record.update(app_session=app_id, session_title=title or record.get('session_title'))
        line = stretch(previous, record, now) if record is not None else None
        if line:
            _remember(line)
        if record is None:
            target.unlink() if target.exists() else None
            return
        temporary = target.with_suffix('.%d.tmp' % os.getpid())
        temporary.write_text(json.dumps(record), encoding='utf-8')
        os.replace(str(temporary), str(target))
        _housekeeping(folder, event, now)
    except Exception:  # a status light must never break the agent it reports on
        pass


if __name__ == '__main__':
    main()
    sys.exit(0)
