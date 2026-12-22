"""Optional sound cue when a session needs you.

Off unless config.json has "sound": true (or a dict). By default the tablet
plays it (the page synthesizes the notes); {"where": "mac"} plays macOS system
sounds from this file instead. Two cues only: one when
a session finishes its turn or breaks off, a more insistent one when a session blocks on a
permission or a question. Silent at night and on the first snapshot, so a
restart never replays old news. It plays fixed macOS system sounds; nothing
from an agent reaches the command line.
"""
import json
import subprocess
import threading
import time
from pathlib import Path

PLAYER = '/usr/bin/afplay'
SLACK_S = 60  # an app may report the end of a turn a little late
SOUNDS = {'turn': '/System/Library/Sounds/Glass.aiff', 'blocked': '/System/Library/Sounds/Funk.aiff'}


def load(path):
    """-> {'quiet': (from_hour, to_hour)} or None when sound is off."""
    try:
        raw = json.loads(Path(path).read_text(encoding='utf-8')).get('sound')
    except (OSError, ValueError, AttributeError):
        return None
    if raw is True:
        raw = {}
    if not isinstance(raw, dict):
        return None
    quiet = raw.get('quiet_hours')
    ok = (isinstance(quiet, list) and len(quiet) == 2
          and all(isinstance(h, int) and not isinstance(h, bool) and 0 <= h <= 23 for h in quiet))
    return {'quiet': tuple(quiet) if ok else (23, 7), 'where': 'mac' if raw.get('where') == 'mac' else 'tablet'}


def is_quiet(hour, quiet):
    start, end = quiet
    return start <= hour < end if start <= end else (hour >= start or hour < end)


def needs(view):
    """-> (when, {id: blocked since}, {id: turn ended at}) for everything on screen."""
    items = [view.get('focus')] + list(view.get('queue') or []) + list(view.get('recent') or []) + list(view.get('awaiting') or [])
    items = [item for item in items if isinstance(item, dict) and item.get('id')]
    return (view.get('now'), {i['id']: i.get('blocked_since') for i in items if i.get('state') == 'blocked'},
            {i['id']: i.get('ended_at') for i in items if i.get('state') in ('done', 'failed') and not i.get('quiet')})


def cue(previous, current):
    """The one sound a change deserves; blocked wins. None on the first snapshot.

    Only the top of each list is on screen: when a row leaves, an old one moves up.
    That one ended long before the last look, so it is not news."""
    if previous is None:
        return None
    looked, blocked, done = previous
    if any(ident not in blocked or blocked[ident] != since for ident, since in current[1].items()):
        return 'blocked'
    for ident, ended in current[2].items():
        if (ident not in done or done[ident] != ended) and (not looked or not ended or ended >= looked - SLACK_S):
            return 'turn'
    return None


class Sound:
    def __init__(self, config, console, popen=subprocess.Popen):
        self.config, self.console, self.popen = config, console, popen
        self.previous = None

    def step(self, hour=None):
        current = needs(self.console.state())
        wanted = cue(self.previous, current)
        self.previous = current
        hour = time.localtime().tm_hour if hour is None else hour
        if not wanted or is_quiet(hour, self.config['quiet']):
            return None
        try:
            self.popen([PLAYER, SOUNDS[wanted]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            return None
        return wanted

    def forever(self, interval=2):
        while True:
            try:
                played = self.step()
                if played:
                    print('sound: %s' % played, flush=True)
            except Exception:  # the display must outlive any sound trouble
                pass
            time.sleep(interval)

    def start(self):
        threading.Thread(target=self.forever, name='sound-cue', daemon=True).start()
