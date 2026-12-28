"""Bounded sidecar for verified QQ shares. No private text, images, HTML or model calls."""
from collections import OrderedDict
from contextlib import closing
from dataclasses import replace
import json
import os
from pathlib import Path
import re
import sqlite3
import time

import tang_discovery as d
import tang_sources as sources
import tang_tastes as tastes

LIMIT=96*1024
DAY=86400

def _age(stamp,now,span):
    return type(stamp) in (float,int) and 0<=now-stamp<span

def _recent_keys(rows):
    # Only delivered assistant messages, including a draft split into multiple QQ bubbles.
    pieces=[]
    for row in rows[-16:]:
        if row.get('role')!='assistant':
            pieces=[]
            continue
        value=str(row.get('content',''))[:680]
        # The inbox can now deliver up to twelve natural chat bubbles.
        pieces=(pieces+[value])[-12:]
        for n in range(1,len(pieces)+1):
            text=''.join(pieces[-n:])
            key=d.key_for(text)
            if key:yield key.hex(),text

def _valid(entry,now):
    q=entry['name']
    hit=sources.Hit(**entry['source'])
    if (not _age(entry['at'],now,30*DAY) or not re.fullmatch('[0-9a-f]{64}',entry['key'])
            or not d.subject(q) or not sources.safe_url(hit.url) or hit.image is not None
            or hit.level not in ('snippet','page','multiple')):return False
    text=hit.title+hit.snippet+hit.corroboration
    return len(text)<=520 and not sources._controls(text) and not sources._PROMPT.search(text)

def _topic(item):
    return replace(d.subject(item['name']),hit=sources.Hit(**item['source']),flavor=bool(item['flavor']))

def idle(path,now):
    """Fail closed if the scheduler cannot confirm quiet, pending, call or online state."""
    import outreach
    try:
        if not path.is_file() or outreach.paused(path) or outreach.call_active(path):return False
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=.12)) as db:
            quiet,link,checked,last,pending,lease,uncertain=db.execute(
                'SELECT quiet,link,checked,last_user,pending,lease,uncertain FROM outreach JOIN tang_control USING(id) WHERE id=1').fetchone()
        return (0<=quiet<=now and link==1 and -3<=now-checked<60 and last>0 and now-last>300
                and not pending and not uncertain and lease<now)
    except (OSError,sqlite3.Error,TypeError,ValueError):return False

class Shelf:
    def __init__(self,folder):
        self.path=Path(folder)/'.public-life.json'
        self.events=[]
        self.entries=[]
        self.tastes=[]
        self.pending=OrderedDict()
        self.cache=OrderedDict()
        self.ready=None
        self.last_image=0
        self.blocked=False
        now=time.time()
        try:
            if not self.path.exists():return
            if self.path.stat().st_size>LIMIT:raise ValueError()
            obj=json.loads(self.path.read_bytes())
            if obj['v']!=1:raise ValueError()
            self.events=[t for t in obj['attempts'] if _age(t,now,DAY)][-3:]
            self.entries=[e for e in obj['public'][-32:] if _valid(e,now)]
            self.tastes=[r for r in obj['preferences'][-24:] if tastes._record(r,now) and d.subject(r['topic'])]
            if _age(obj.get('photo'),now,DAY):self.last_image=obj['photo']
        except (OSError,ValueError,KeyError,TypeError,AttributeError,OverflowError,RecursionError):
            # Preserve the unreadable sidecar and disable background activity.
            self.blocked=True
            self.entries=[]; self.tastes=[]

    def save(self):
        if self.blocked:return False
        now=time.time()
        self.entries=[e for e in self.entries[-32:] if _age(e['at'],now,30*DAY)]
        self.tastes=[r for r in self.tastes[-24:] if _age(r['last'],now,45*DAY)]
        self.events=[t for t in self.events[-3:] if _age(t,now,DAY)]
        while True:
            data=json.dumps(dict(v=1,attempts=self.events,public=self.entries,preferences=self.tastes,
                                 photo=self.last_image),ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()
            if len(data)<=LIMIT:break
            if not self.entries:return False
            self.entries.pop(0)
        temp=self.path.with_suffix('.tmp')
        try:
            temp.write_bytes(data)
            os.replace(temp,self.path)
            return True
        except OSError:
            self.blocked=True
            return False

    def propose(self,reply,topic,hit):
        # Not yet delivered. Short in-memory digest only, never a copy of a conversation.
        key=d.key_for(reply)
        if not key or not d.subject(topic.query) or not d.safe_context(reply):return
        self.pending[key.hex()]=(time.time(),topic.query,topic.flavor,replace(hit,image=None))
        while len(self.pending)>16:self.pending.popitem(last=False)

    def sync(self,rows):
        if not self.pending or self.blocked:return
        changed=False
        now=time.time()
        for key,text in _recent_keys(rows):
            record=self.pending.pop(key,None)
            if not record:continue
            when,name,flavor,hit=record
            if not _age(when,now,3600):continue
            item=dict(key=key,name=name,at=when,flavor=flavor,
                      source=dict(title=hit.title[:120],url=hit.url,snippet=hit.snippet[:230],
                                  level=hit.level,corroboration=hit.corroboration[:95]))
            if not _valid(item,now):continue
            if any(e['key']==key and e['at']>=now-DAY for e in self.entries):continue
            self.entries=[e for e in self.entries if e['key']!=key]+[item]
            changed=True
            prior=next((r for r in self.tastes if r['topic']==name),{})
            vote=tastes.learn(prior,name,text,now)
            if vote:self.tastes=[r for r in self.tastes if r!=prior]+[vote]
        if changed:self.save()

    def by_key(self,key):
        now=time.time()
        for item in reversed(self.entries):
            if item['key']==key.hex() and _age(item['at'],now,30*DAY):return _topic(item)

    def revisit(self,text):
        # No ambiguous "the other day" guessing. Match an explicitly named saved title only.
        if not (re.search('上次|昨天|前天|之前|那天|先日|この前',text) and d.safe_context(text)
                and (d.wants_link(text) or d._CONT.search(text) or d._MORE.search(text) or d._PICTURE.search(text))):return
        names={}
        for e in self.entries:
            if _age(e['at'],time.time(),30*DAY) and d.normalize(e['name']) in d.normalize(text):
                names[e['name']]=e
        if len(names)==1:
            obj=_topic(next(iter(names.values())))
            return d.requested(replace(obj,link=d.wants_link(text),follow=True),text)

    def cached(self,topic):
        if topic.picture or topic.refresh or d._FRESH.search(topic.query):return
        data=self.cache.get(d.query_for(topic))
        if data and _age(data[0],time.time(),900):return data[1]

    def keep(self,topic,hit):
        key=d.query_for(topic)
        self.cache[key]=(time.time(),replace(hit,image=None))
        self.cache.move_to_end(key)
        while len(self.cache)>12:self.cache.popitem(last=False)

    def picture(self,topic,allow,*,automatic=False,tone=''):
        now=time.time()
        if not allow or self.blocked or now-self.last_image<12*3600 or (topic.link and not topic.detail):
            return replace(topic,picture=False)
        if automatic and not topic.picture:
            if (tone not in ('bright','soft','teasing','shy') or not (topic.flavor or re.search(
                    '电影|游戏|展览|新刊|漫画|动画|零食|新作|風景|美術館',topic.query))):return topic
            if int(now//3600)%3:return topic
        elif not topic.picture:return topic
        return replace(topic,picture=True)

    def photo_used(self):
        self.last_image=time.time()
        self.save()

    def take(self,tone,history):
        if not self.ready or tone not in ('soft','bright','teasing','shy','neutral','calm','normal'):return
        when,topic=self.ready
        if not _age(when,time.time(),6*3600):
            self.ready=None
            return
        if any(d.normalize(topic.query) in d.normalize(row.get('content','')) for row in history[-10:]):return
        self.ready=None
        return topic

    async def prepare(self,lookup,proxy,store,history):
        import asyncio,tang_web
        self.sync(history)
        now=time.time()
        self.events=[t for t in self.events if _age(t,now,DAY)]
        if (self.blocked or len(self.events)>=3 or self.events and now-max(self.events)<4*3600
                or self.ready and _age(self.ready[0],now,6*3600)
                or lookup.cooldown>time.monotonic() or not await asyncio.to_thread(idle,store,now)):return
        last=next((m['content'] for m in reversed(history) if m['role']=='user'),'')
        if not last or not d.safe_context(last) or tang_web.private_turn(last) or tang_web._NO.search(last):return
        # Public themes only. Never turn the user's message into a background query.
        choice=tastes.choose(self.tastes,now)
        if not choice or len(self.events)==1 or any(d.normalize(choice) in d.normalize(m['content']) for m in history):
            themes=('日本 新曲 リリース','小説 新刊','インディーゲーム 新作','炭酸飲料 新商品','美術館 展覧会','お菓子 新商品','日本 アニメ 新作')
            choice=themes[(int(now//DAY)*3+int(now//14400))%len(themes)]
        topic=d.subject(choice)
        if not topic:return
        self.events.append(now)
        if not self.save():return
        result=await lookup.evidence(tang_web.Plan(explore=topic),proxy)
        if result and result[0].level!='snippet' and not any(e['source']['url']==result[0].url for e in self.entries):
            self.ready=(now,replace(topic,hit=replace(result[0],image=None)))
