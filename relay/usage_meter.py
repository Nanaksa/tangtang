"""Local per-model counters. No prompts, identifiers, credentials or speculative prices."""
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
import sqlite3
import time

PATH = Path(__file__).resolve().parents[1]/'logs'/'usage.sqlite'


def record(model, usage, started, path=None, *, route=None):
    try:
        path = path or PATH
        path.parent.mkdir(exist_ok=True)
        prompt = max(0,int(usage.get('prompt_tokens') or 0))
        output = max(0,int(usage.get('completion_tokens') or 0))
        total = max(prompt+output,int(usage.get('total_tokens') or 0))
        cache = usage.get('prompt_cache_hit_tokens') or (usage.get('prompt_tokens_details') or {}).get('cached_tokens')
        row = (date.today().isoformat(),str(model)[:80],1,prompt,output,total,
               max(0,min(prompt,int(cache or 0))),int(total==0),max(0,round(1000*(time.monotonic()-started))))
        with closing(sqlite3.connect(path,timeout=.25)) as db,db:
            db.execute('''CREATE TABLE IF NOT EXISTS usage(day TEXT, model TEXT, calls INTEGER,
                input INTEGER, output INTEGER, total INTEGER, cached INTEGER, unknown INTEGER,
                ms INTEGER, PRIMARY KEY(day,model))''')
            db.execute('''INSERT INTO usage VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(day,model)
                DO UPDATE SET calls=calls+1,input=input+excluded.input,output=output+excluded.output,
                total=total+excluded.total,cached=cached+excluded.cached,unknown=unknown+excluded.unknown,
                ms=ms+excluded.ms''',row)
            if route in ('google_gemini','gemini'):
                db.execute('''CREATE TABLE IF NOT EXISTS gemini_routes(
                    day TEXT, route TEXT, calls INTEGER, tokens INTEGER, PRIMARY KEY(day,route))''')
                db.execute('''INSERT INTO gemini_routes VALUES(?,?,1,?) ON CONFLICT(day,route)
                    DO UPDATE SET calls=calls+1,tokens=tokens+excluded.tokens''',(row[0],route,total))
        return True
    except (sqlite3.Error,OSError,ValueError,OverflowError,AttributeError,TypeError):
        return False


def gemini_today(path=None):
    path=path or PATH
    if not path.is_file():return {}
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=.3)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='gemini_routes'").fetchone():
            return {}
        return dict(db.execute('SELECT route,calls FROM gemini_routes WHERE day=?',(date.today().isoformat(),)))

def today(path=None):
    path = path or PATH
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=.3)) as db:
        db.row_factory = sqlite3.Row
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='usage'").fetchone():
            return []
        return [dict(r) for r in db.execute('SELECT * FROM usage WHERE day=? ORDER BY total DESC',
                                              (date.today().isoformat(),))]


def week(path=None, end=None):
    """Seven local calendar days, with explicit gaps and no prompt data."""
    end=end or date.today()
    start=end-timedelta(days=6)
    path=path or PATH
    days={(start+timedelta(days=i)).isoformat():None for i in range(7)}
    if path.is_file():
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=.3)) as db:
            db.row_factory=sqlite3.Row
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='usage'").fetchone():
                for row in db.execute('''SELECT day,sum(calls) calls,sum(input) input,sum(output) output,
                    sum(total) total,sum(cached) cached,sum(unknown) unknown,sum(ms) ms FROM usage
                    WHERE day BETWEEN ? AND ? GROUP BY day''',(start.isoformat(),end.isoformat())):
                    if row['day'] in days:days[row['day']]=dict(row)
    return days


def by_month(path=None, end=None):
    """Local calendar month to date. Keep the model split when rates differ."""
    path = path or PATH
    end = end or date.today()
    if not path.is_file():return []
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=.3)) as db:
        db.row_factory=sqlite3.Row
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='usage'").fetchone():
            return []
        return [dict(r) for r in db.execute('''SELECT model,sum(calls) calls,sum(input) input,
                    sum(output) output,sum(total) total,sum(cached) cached,sum(unknown) unknown,sum(ms) ms
                    FROM usage WHERE day BETWEEN ? AND ? GROUP BY model ORDER BY total DESC''',
                    (end.replace(day=1).isoformat(),end.isoformat()))]
