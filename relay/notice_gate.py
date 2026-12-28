"""Deduplicate service failures for the single private pair, even after a restart."""
from contextlib import closing
from pathlib import Path
import sqlite3
from time import time

INTERVAL = 30 * 60


class NoticeGate:
    """One alert per incident AND at most one attempted delivery per interval.

    Store only the channel, last attempt time, incident kind and a notified bit.
    The two rows are independent. No user ID, message, audio or error is needed.
    Unverified local previews never open the owner's database.
    """
    def __init__(self, channel, path=None):
        if channel not in ('chat', 'call'):
            raise ValueError('invalid notification channel')
        self.channel = channel
        self.path = path
        self.active = ''
        self._last = None
        self._warned = False
        try:
            if path is not None and Path(path).is_file():
                with closing(sqlite3.connect(path, timeout=.05)) as db:
                    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tang_notice'").fetchone():
                        self._read(db)
        except (sqlite3.Error, OSError):
            # Retry on the next real response or failure. Never block an answer.
            self.active = channel

    def _read(self, db):
        row = db.execute("SELECT last_attempt, active, warned FROM tang_notice WHERE channel=?",
                         (self.channel,)).fetchone()
        self._last, self.active, self._warned = row or (None, '', False)
        if self._last is not None and not isinstance(self._last, (int, float)):
            raise sqlite3.DatabaseError('invalid last notice timestamp')

    def reserve(self, *, translation=False):
        """Commit before sending. A lost receipt or interrupted notice is ambiguous."""
        return self._change(False, translation)

    def recovered(self, *, translation=False):
        if self.active:
            self._change(True, translation)

    def _change(self, recovered, translation):
        if self.path is None:
            return self._step(recovered, translation)
        try:
            with closing(sqlite3.connect(self.path, timeout=.05)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("""CREATE TABLE IF NOT EXISTS tang_notice (
                    channel TEXT PRIMARY KEY CHECK(channel IN ('chat','call')),
                    last_attempt REAL, active TEXT NOT NULL, warned INTEGER NOT NULL)""")
                self._read(db)
                before = self._last, self.active, self._warned
                permitted = self._step(recovered, translation)
                after = self._last, self.active, self._warned
                if after != before:
                    db.execute("INSERT OR REPLACE INTO tang_notice(channel,last_attempt,active,warned) VALUES(?,?,?,?)",
                               (self.channel, *after))
                return permitted
        except (sqlite3.Error, OSError):
            # Fail closed for notices only. No parallel, untracked fallback send.
            self.active = self.channel
            return False

    def _step(self, recovered, translation):
        if recovered:
            # A translation alone cannot establish that normal calls work again.
            if not translation or self.active == 'translation':
                self.active, self._warned = '', False
            return False
        if not translation or not self.active:
            self.active = 'translation' if translation else self.channel
        now = time()
        if self._warned or (self._last is not None and now - self._last < INTERVAL):
            return False
        self._last, self._warned = now, True
        return True
