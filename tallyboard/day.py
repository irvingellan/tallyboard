"""The day so far: when each agent was working, from one line per finished turn.

The Claude hook appends {"s": start, "e": end, "id": session} to
<state-dir>/turns.jsonl (no text). Agents without a hook get their lines from
Recorder, with "a" naming the agent. view() turns today's lines, plus whatever
is running right now, into a few merged spans per agent for the idle screen.
Finished lists the conversations that got real work done today.
"""
import json
import time
from pathlib import Path

from state import clean

MAX_BYTES = 1024 * 1024
JOIN_S = 120          # turns closer than this read as one stretch at arm's length
MAX_SPANS = 96
LANES = (('claude', 'Claude'), ('chatgpt', 'ChatGPT'), ('gemini', 'Gemini'))
FAMILY = {'codex': 'chatgpt'}  # Codex threads and ChatGPT chats are one app and one plan
REAL_WORK_S = 120     # a shorter turn is an answer, not a job
DAWN_H = 6            # work finished at two in the morning belongs to the evening before
MAX_FINISHED = 40


def midnight(now, hour=0, days=0):
    local = time.localtime(now)
    return time.mktime((local.tm_year, local.tm_mon, local.tm_mday - days, hour, 0, 0, 0, 0, -1))


def dawn(now):
    """When the working day that `now` belongs to began."""
    start = midnight(now, DAWN_H)
    return start if start <= now else midnight(now, DAWN_H, days=1)


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def merge(spans, gap=0):
    out = []
    for start, end in sorted(spans):
        if out and start <= out[-1][1] + gap:
            out[-1][1] = max(out[-1][1], end)
        else:
            out.append([start, end])
    return out


def _lane(agent):
    agent = FAMILY.get(agent, agent)
    return agent if any(agent == known for known, _ in LANES) else None


def read_lines(path):
    try:
        path = Path(path)
        lines = path.read_text(encoding='utf-8').splitlines() if path.stat().st_size <= MAX_BYTES else []
    except (OSError, ValueError):
        return []
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and _number(row.get('s')) and _number(row.get('e')) and row['s'] <= row['e']:
            rows.append(row)
    return rows


def turn_key(item):
    """(agent, the short session id its turns are written under)"""
    return item['agent'], item['id'].rsplit(':', 1)[-1][:8 if item['agent'] == 'claude' else 13]


class Recorder:
    """Writes a line for each finished turn of an agent that has no hook of its own."""

    def __init__(self, path):
        self.path = Path(path)
        self.known = {(row.get('a'), row.get('id'), row['e']) for row in read_lines(self.path) if row.get('a')}

    def note(self, items):
        fresh = []
        for item in items:
            if (item.get('source') != 'dropin' or item.get('state') not in ('done', 'failed') or item.get('agent') not in ('codex', 'chatgpt', 'gemini')
                    or not item.get('started_at') or not item.get('ended_at') or item['ended_at'] < item['started_at']):
                continue
            row = {'s': round(item['started_at']), 'e': round(item['ended_at']), 'id': turn_key(item)[1], 'a': item['agent']}
            key = (row['a'], row['id'], row['e'])
            if key not in self.known:
                self.known.add(key)
                fresh.append(json.dumps(row) + '\n')
        if fresh:
            try:
                with self.path.open('a', encoding='utf-8') as handle:
                    handle.write(''.join(fresh))
            except OSError:
                pass


class Finished:
    """What got done today: one line per conversation, with its latest result.

    The log says which conversations worked and until when. Their names and words come from
    whoever knows them right now, and are kept in memory only: a result is gone from its
    source as soon as the conversation's next turn starts."""

    def __init__(self):
        self.lines = {}

    def view(self, path, now, items):
        """-> [{'id', 'agent', 'agent_label', 'title', 'text', 'at'}], newest first. Of two items for one conversation the later counts."""
        start, worked, ended, lines = dawn(now), {}, {}, {}
        for row in read_lines(path):
            key = row.get('a', 'claude'), row.get('id')
            worked[key] = worked.get(key, 0) + row['e'] - row['s']  # a turn that stopped to ask left one row per part
            if row.get('part') is not True:
                if start <= row['e'] <= now + 60 and (key in ended or worked[key] >= REAL_WORK_S):
                    ended[key] = row['e']
                worked[key] = 0
        known = {turn_key(item): item for item in items}
        for key, at in ended.items():
            line, item = self.lines.get(key), known.get(key)
            name = item and clean(item.get('session_title') or item.get('title') or item.get('project'), 60)
            if name and item['state'] not in ('failed', 'interrupted') and (item['awaiting'] or not item['quiet']):  # else a timer started it, or it broke off
                told = clean(item['said'], 220) if item['ended_at'] and item['ended_at'] >= at - 5 else None  # not about an earlier turn
                text = told or line and line['text']
                line = {'id': item['id'], 'agent': item['agent'], 'agent_label': item.get('agent_label'), 'title': name, 'text': text, 'at': at} if text or not item['ask'] else None
            if line:
                lines[key] = line
        self.lines = lines
        return sorted(lines.values(), key=lambda line: -line['at'])[:MAX_FINISHED]


def view(path, now, items=()):
    """-> {'start', 'spans', 'worked_s', 'turns', 'lanes'} or None when nothing is known.

    `worked_s` counts an hour once however many agents shared it; each lane has its own."""
    start, turns = midnight(now), 0
    lanes = {agent: [] for agent, _ in LANES}
    for row in read_lines(path):
        lane = _lane(row.get('a', 'claude'))
        if lane and start < row['e'] <= now + 60:
            if row['s'] < row['e']:
                lanes[lane].append([max(start, row['s']), row['e']])
            turns += row.get('part') is not True
    for item in items:
        lane = _lane(item.get('agent'))
        if lane and item.get('state') == 'running':
            since = item.get('active_since') or item.get('started_at')
            if since and since < now:
                lanes[lane].append([max(start, since), now])
    everything = [span for spans in lanes.values() for span in spans]
    if not everything:
        return None

    def drawn(spans):
        return [[int(a), int(b)] for a, b in merge(spans, JOIN_S)][-MAX_SPANS:]

    def worked(spans):
        return int(sum(end - begin for begin, end in merge(spans)))

    return {'start': start, 'turns': turns, 'worked_s': worked(everything), 'spans': drawn(everything),
            'lanes': [{'id': agent, 'label': label, 'worked_s': worked(lanes[agent]), 'spans': drawn(lanes[agent])}
                      for agent, label in LANES if lanes[agent]]}
