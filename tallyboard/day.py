"""The day so far: when each agent was working, from one line per finished turn.

The Claude hook appends {"s": start, "e": end, "id": session} to
<state-dir>/turns.jsonl (no text). Agents without a hook get their lines from
Recorder, with "a" naming the agent. view() turns today's lines, plus whatever
is running right now, into a few merged spans per agent for the idle screen.
"""
import json
import time
from pathlib import Path

MAX_BYTES = 1024 * 1024
JOIN_S = 120          # turns closer than this read as one stretch at arm's length
MAX_SPANS = 96
LANES = (('claude', 'Claude'), ('chatgpt', 'ChatGPT'), ('gemini', 'Gemini'))
FAMILY = {'codex': 'chatgpt'}  # Codex threads and ChatGPT chats are one app and one plan


def midnight(now):
    local = time.localtime(now)
    return time.mktime((local.tm_year, local.tm_mon, local.tm_mday, 0, 0, 0, 0, 0, -1))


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
            row = {'s': round(item['started_at']), 'e': round(item['ended_at']), 'id': item['id'].rsplit(':', 1)[-1][:13], 'a': item['agent']}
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
