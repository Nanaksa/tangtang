"""One unanswered outreach at a time. Called by the relay, the scheduler and phone worker.
Only timing and delivery counters live here. Text is kept in the normal daily history.
"""
import json,os,sqlite3,time
from contextlib import closing, contextmanager
from pathlib import Path
from dataclasses import dataclass

DATABASE = Path(__file__).resolve().parent.parent/'ame_voice'/'persona.sqlite'

def ensure(c):
    c.execute("""CREATE TABLE IF NOT EXISTS outreach (
      id INTEGER PRIMARY KEY CHECK(id=1), epoch INTEGER NOT NULL DEFAULT 0,
      last_user REAL NOT NULL DEFAULT 0, pending REAL NOT NULL DEFAULT 0,
      sent INTEGER NOT NULL DEFAULT 0, kind TEXT NOT NULL DEFAULT '',
      grace REAL NOT NULL DEFAULT 1800, lease REAL NOT NULL DEFAULT 0,
      uncertain REAL NOT NULL DEFAULT 0, text_runs INTEGER NOT NULL DEFAULT 0)""")
    c.execute("INSERT OR IGNORE INTO outreach(id) VALUES(1)")
    c.execute("""CREATE TABLE IF NOT EXISTS tang_control (
        id INTEGER PRIMARY KEY, quiet REAL DEFAULT 0, link INTEGER DEFAULT -1,
        checked REAL DEFAULT 0, generation INTEGER DEFAULT 0, last_event REAL DEFAULT 0)""")
    c.execute("INSERT OR IGNORE INTO tang_control(id) VALUES(1)")
    c.execute("CREATE TABLE IF NOT EXISTS tang_seen (key TEXT PRIMARY KEY, created REAL NOT NULL)")
    c.execute("CREATE INDEX IF NOT EXISTS tang_seen_at ON tang_seen(created)")

@contextmanager
def tx(path):
    with closing(sqlite3.connect(str(path),timeout=4)) as db,db:
        db.execute('BEGIN IMMEDIATE')
        ensure(db)
        yield db

@dataclass(frozen=True)
class Ticket:
    epoch: int
    text_runs: int

def paused(path):
    return Path(path).with_name('interaction.pause').is_file()

def call_active(path=None):
    """A local heartbeat suspends outreach during calls without changing quiet timers."""
    status=Path(path or DATABASE).with_name('call-status.json')
    try:
        info=json.loads(status.read_text('utf-8-sig'))
        return (info['phase'] in ('active','connecting') and
                -5 <= time.time()-float(info['updated']) <= 30)
    except FileNotFoundError:
        return False
    except (KeyError,TypeError,ValueError,OSError):
        # Defer a scheduled send when a newly written status is unreadable.
        try:return abs(time.time()-status.stat().st_mtime)<30
        except OSError:return True

def pause(path,enabled):
    flag=Path(path).with_name('interaction.pause')
    with tx(path) as db:
        db.execute('UPDATE tang_control SET generation=generation+1 WHERE id=1')
        db.execute('UPDATE outreach SET epoch=epoch+1,lease=0 WHERE id=1 AND uncertain=0')
        if enabled:flag.touch()
        else:flag.unlink(missing_ok=True)

def claim(path,now,min_gap=0,manual=False):
    with tx(path) as db:
        if paused(path) or call_active(path):return None
        ver,last,pending,lease,uncertain,runs=db.execute('SELECT epoch,last_user,pending,lease,uncertain,text_runs FROM outreach WHERE id=1').fetchone()
        if blocked(db,now):return None
        if lease>now or uncertain or (not manual and (pending or (last and now-last<min_gap))):
            return None
        db.execute("UPDATE outreach SET epoch=epoch+1,lease=? WHERE id=1",(now+390,))
        return Ticket(ver+1,runs)

def start_part(path,ticket,now):
    with tx(path) as db:
        if paused(path) or call_active(path) or blocked(db,now):return False
        # If the process dies during an HTTP send, wait for user contact rather than replay it.
        change=db.execute('UPDATE outreach SET uncertain=? WHERE epoch=? AND lease>? AND uncertain=0',(now,ticket.epoch,now))
        return change.rowcount==1

def accepted(path,ticket,now,kind,grace,slot='',first=True):
    with tx(path) as db:
        change=db.execute("""UPDATE outreach SET pending=?,grace=?,kind=?,uncertain=0,
            sent=CASE WHEN ? THEN 1 ELSE sent+1 END,
            text_runs=CASE WHEN ?='voice' THEN 0 ELSE text_runs+? END
            WHERE epoch=? AND uncertain>0""",
            (now,grace,kind,int(first),kind,int(first),ticket.epoch))
        if slot and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='life'").fetchone():
            db.execute('UPDATE life SET shared=1 WHERE slot=?',(slot,))
        return change.rowcount==1

def caption_accepted(path,ticket):
    """Confirm only the in-flight text companion to one already recorded voice note."""
    with tx(path) as db:
        db.execute("""UPDATE outreach SET uncertain=0 WHERE id=1 AND epoch=?
                      AND kind='voice' AND pending>0 AND uncertain>0""",(ticket.epoch,))

def release(path,ticket,rejected=False):
    with tx(path) as db:
        db.execute('UPDATE outreach SET lease=0,uncertain=CASE WHEN ? THEN 0 ELSE uncertain END WHERE epoch=?',
                   (int(rejected),ticket.epoch))

def waiting(path=None,*,for_call=False,starting=False):
    """Pending messages suppress messages only. Never race an in-flight send.

    The phone's last check runs after it announces 'connecting'. That heartbeat
    blocks claim/start_part. Take the same writer lock to observe any sender
    which passed its check just before the announcement.
    """
    path=Path(path or DATABASE)
    try:
        if for_call:
            if not path.is_file() or paused(path):return True
            if starting:
                row=json.loads(path.with_name('call-status.json').read_text('utf-8-sig'))
                if (not isinstance(row,dict) or row.get('pid')!=os.getpid()
                        or row.get('phase')!='connecting'
                        or not -5<=time.time()-float(row['updated'])<=12):return True
            elif call_active(path):return True
        with closing(sqlite3.connect(str(path),timeout=2)) as db:
            if for_call:
                if starting:db.execute('BEGIN IMMEDIATE')
                row=db.execute("""SELECT quiet,link,checked,uncertain,lease
                                  FROM tang_control JOIN outreach USING(id) WHERE id=1""").fetchone()
                if not row:return True
                quiet,link,checked,uncertain,lease=row
                now=time.time()
                return bool(quiet<0 or quiet>now or link!=1 or not -5<=now-checked<=60
                            or uncertain or lease>now or paused(path))
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='outreach'").fetchone():
                return False
            row=db.execute('SELECT pending,uncertain,lease FROM outreach WHERE id=1').fetchone()
            return bool(row and (row[0] or row[1] or row[2]>time.time()))
    except (sqlite3.Error,OSError,KeyError,TypeError,ValueError):
        # A delayed scheduled call is preferable to disturbing a quiet conversation.
        return True

def inbound(db,now):
    """Called in the same transaction as the mood update. Consume a late return once."""
    ensure(db)
    sent,kind,grace,parts=db.execute('SELECT pending,kind,grace,sent FROM outreach WHERE id=1').fetchone()
    db.execute("""UPDATE outreach SET epoch=epoch+1,last_user=?,pending=0,sent=0,kind='',
               lease=0,uncertain=0 WHERE id=1""",(now,))
    return kind, bool(sent and now-sent>=grace),parts

def seed_previous(path,sent_at,last_user,grace):
    # Migration only. Never resurrect a previous silence after the user has returned.
    with tx(path) as db:
        db.execute("""UPDATE outreach SET pending=?,kind='text',sent=1,last_user=?,grace=?,text_runs=1
                      WHERE id=1 AND epoch=0 AND pending=0 AND last_user=0 AND ?>?""",
                   (sent_at,last_user,grace,sent_at,last_user))

def info(path):
    if not Path(path).is_file():return (0,-1,0)
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True,timeout=.3)) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tang_control'").fetchone():
            return db.execute('SELECT quiet,link,checked FROM tang_control WHERE id=1').fetchone() or (0,-1,0)
    return (0,-1,0)

def quiet_until(path,now=None):
    until=info(path)[0]
    return until if until<0 or until>(time.time() if now is None else now) else 0

def blocked(db,now):
    quiet,link,checked=db.execute('SELECT quiet,link,checked FROM tang_control WHERE id=1').fetchone()
    return quiet<0 or quiet>now or (link==0 and now-checked<60)

def set_quiet(path,until):
    with tx(path) as db:
        db.execute('UPDATE tang_control SET quiet=? WHERE id=1',(until,))
        if until:
            # Never clear a pending/ambiguous send. Cancel only work not handed to QQ yet.
            db.execute('UPDATE outreach SET epoch=epoch+1,lease=0 WHERE id=1 AND uncertain=0')

def link_label(path):
    _,link,checked=info(path)
    if link<0 or time.time()-checked>55:return 'QQ · 尚无近期检测'
    return 'QQ · 在线' if link else 'QQ · 连接异常'

def link_state(path,online,now):
    with tx(path) as db:
        previous=db.execute('SELECT link FROM tang_control WHERE id=1').fetchone()[0]
        changed=previous!=int(online)
        db.execute("UPDATE tang_control SET link=?,checked=?,generation=generation+? WHERE id=1",
                   (int(online),now,int(changed and not online)))
        if changed and not online:
            db.execute('UPDATE outreach SET epoch=epoch+1,lease=0 WHERE id=1 AND uncertain=0')
        if changed and (not online or previous==0):return 'up' if online else 'down'
    return ''

def received(path,key,stamp,now):
    # Only immutable OneBot IDs are persisted, never text or quoted material.
    with tx(path) as db:
        db.execute("DELETE FROM tang_seen WHERE created<?",(now-7*86400,))
        gen,last=db.execute("SELECT generation,last_event FROM tang_control WHERE id=1").fetchone()
        if stamp and (stamp<last or now-stamp>180):return None
        if not db.execute('INSERT OR IGNORE INTO tang_seen VALUES(?,?)',(key,now)).rowcount:return None
        if paused(path):return None
        db.execute("UPDATE tang_control SET generation=generation+1,last_event=max(last_event,?) WHERE id=1",(stamp,))
        # Keep pending until prepare() consumes it, but invalidate an in-progress outreach.
        db.execute("UPDATE outreach SET last_user=?,epoch=epoch+1,lease=0 WHERE id=1",(now,))
        return gen+1

def current(path,gen):
    if paused(path):return False
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True,timeout=.4)) as db:
        row=db.execute("SELECT generation FROM tang_control WHERE id=1").fetchone()
    return bool(row and row[0]==gen)

def preference_received(path,generation):
    """A pure mode command bypasses mood preparation. Consume only a confirmed
    older outreach for this accepted event, without changing the reply token.
    """
    if type(generation) is not int or generation<1:return False
    with tx(path) as db:
        if paused(path):return False
        change=db.execute("""UPDATE outreach SET pending=0,sent=0,kind=''
             WHERE id=1 AND pending>0 AND pending<=last_user AND uncertain=0 AND lease<=?
               AND EXISTS (SELECT 1 FROM tang_control WHERE id=1 AND generation=?
                           AND (last_event=0 OR last_event>=CAST(outreach.pending AS INTEGER)))""",
             (time.time(),generation))
        return change.rowcount==1

def phone_contact(path,now):
    with tx(path) as db:
        inbound(db,now)
        db.execute("UPDATE tang_control SET generation=generation+1 WHERE id=1")
