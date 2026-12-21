"""Optional plan-usage strip, read from the CodexBar CLI already on this Mac.

Off unless config.json has "usage": true. CodexBar owns the login; this file
only runs its fixed command every few minutes and keeps three numbers per
window (label, percent used, reset time). Account names and emails in its
answer are never read. Any failure simply leaves the strip empty.

The other agents on the board get one number each: whichever of their limits is
closest to running out. They change slowly, so they are asked every 15 minutes.
"""
import calendar
import json
import subprocess
import threading
import time
from pathlib import Path

CLI_CANDIDATES = ('/opt/homebrew/bin/codexbar', '/usr/local/bin/codexbar',
                  '/Applications/CodexBar.app/Contents/Helpers/CodexBarCLI')
STALE_S = 1800
OTHERS_EVERY_S = 900
OTHERS_STALE_S = 5400


def command(provider):
    return ['--provider', provider, '--format', 'json']


def enabled(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8')).get('usage') is True
    except (OSError, ValueError, AttributeError):
        return False


def _window(label, raw):
    if not isinstance(raw, dict):
        return None
    used = raw.get('usedPercent')
    if isinstance(used, bool) or not isinstance(used, (int, float)) or not 0 <= used <= 1000:
        return None
    try:
        resets = calendar.timegm(time.strptime(str(raw.get('resetsAt'))[:19], '%Y-%m-%dT%H:%M:%S'))
    except ValueError:
        resets = None
    return {'label': label, 'used': int(round(used)), 'resets_at': resets}


def parse(text):
    """CodexBar JSON -> up to three windows, or [] when it is not what we expect."""
    try:
        entries = json.loads(text)
    except ValueError:
        return []
    for entry in entries if isinstance(entries, list) else []:
        usage = entry.get('usage') if isinstance(entry, dict) and entry.get('provider') == 'claude' else None
        if not isinstance(usage, dict):
            continue
        found = [_window('@u_5h', usage.get('primary')), _window('@u_week', usage.get('secondary'))]
        for extra in usage.get('extraRateWindows') or []:
            if isinstance(extra, dict) and 'fable' in str(extra.get('id')).lower():
                found.append(_window('Fable', extra.get('window')))
        return [window for window in found if window][:3]
    return []


def tightest(text, provider):
    """The window of another agent's plan that is closest to its limit, or None."""
    try:
        entries = json.loads(text)
    except ValueError:
        return None
    for entry in entries if isinstance(entries, list) else []:
        plan = entry.get('usage') if isinstance(entry, dict) and entry.get('provider') == provider else None
        if not isinstance(plan, dict):
            continue
        if provider == 'antigravity':  # its plan also meters other companies' models
            raw = [extra.get('window') for extra in plan.get('extraRateWindows') or []
                   if isinstance(extra, dict) and 'gemini' in str(extra.get('id')).lower()]
        else:
            raw = [plan.get('primary'), plan.get('secondary')]
        found = [_window('@u_5h' if window.get('windowMinutes') == 300 else '@u_week', window) for window in raw if isinstance(window, dict)]
        found = [window for window in found if window]
        return max(found, key=lambda window: window['used']) if found else None
    return None


class Usage:
    def __init__(self, run=subprocess.run, clock=time.time, others=()):
        self.run, self.clock = run, clock
        self.others, self.plans, self.asked_at = list(others), {}, None
        self.cli = next((path for path in CLI_CANDIDATES if Path(path).exists()), None)
        self.windows, self.at = [], None

    def refresh(self):
        if not self.cli:
            return False
        try:
            done = self.run([self.cli] + command('claude'), capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.SubprocessError) as error:
            self._say('usage: %s' % type(error).__name__)
            return False
        windows = parse(done.stdout or '') if done.returncode == 0 else []
        self._say('usage: ok' if windows else 'usage: exit %s, %d bytes, %s' % (
            done.returncode, len(done.stdout or ''), ' '.join((getattr(done, 'stderr', None) or '').split())[:160]))
        if windows:
            self.windows, self.at = windows, self.clock()
        return bool(windows)

    def refresh_others(self):
        if not self.cli or (self.asked_at is not None and self.clock() - self.asked_at < OTHERS_EVERY_S):
            return
        self.asked_at = self.clock()
        for provider, label in self.others:
            try:
                done = self.run([self.cli] + command(provider), capture_output=True, text=True, timeout=120)
            except (OSError, subprocess.SubprocessError):
                continue
            window = tightest(done.stdout or '', provider) if done.returncode == 0 else None
            if window:
                self.plans[provider] = {'at': self.clock(), 'agent': label, 'window': window}

    def _say(self, line):
        if line != getattr(self, '_said', None):  # one log line per change, not per read
            self._said = line
            print(line, flush=True)

    def view(self):
        """What the tablet may show: nothing once the numbers are too old to trust."""
        if self.at is None or self.clock() - self.at > STALE_S:
            return None
        others = [dict(self.plans[provider]['window'], agent=label) for provider, label in self.others
                  if provider in self.plans and self.clock() - self.plans[provider]['at'] <= OTHERS_STALE_S]
        return {'at': self.at, 'windows': self.windows, 'others': others}

    def forever(self, interval=300, retry=30):
        while True:
            fresh = False
            try:
                fresh = self.refresh()
                self.refresh_others()
            except Exception:  # the display must outlive any usage trouble
                pass
            time.sleep(interval if fresh else min(interval, retry))  # a failed read is retried soon, not in five minutes

    def start(self):
        threading.Thread(target=self.forever, name='plan-usage', daemon=True).start()
