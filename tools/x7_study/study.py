"""Single-device study projection. Only X7 writes scheduling state."""
import json
import re
import sqlite3
import sys
import threading
import time
import unicodedata
from pathlib import Path
from urllib.request import urlopen
from urllib.parse import urlencode
from deck import normalize

ROOT = Path(__file__).resolve().parent
LOCK = threading.Lock()

def checksum(data):
    n = 2166136261
    for b in data:
        n = (n ^ b)*16777619 & 0xffffffff
    return n

def lookup(word, cmap):
    url = 'https://dict.youdao.com/jsonapi?' + urlencode(dict(xmlVersion='5.1',jsonversion=2,q=word))
    with urlopen(url, timeout=3) as response:
        d = json.loads(response.read(2**20))
    ec = d['ec']['word'][0]
    meanings = [tr['tr'][0]['l']['i'][0] for tr in ec['trs'][:4]]
    ex = (d.get('blng_sents_part',{}).get('sentence-pair') or [{}])[0]
    pos = re.match(r'^[a-z]+\.',meanings[0])
    wf = [x['wf']['value'] for x in ec.get('wfs',[])[:5]]
    fields = ['0',word,ec.get('ukphone') or ec.get('usphone',''),pos[0] if pos else '',
              '；'.join(meanings)[:260],ex.get('sentence','')[:150],
              ex.get('sentence-translation','')[:150],'',' / '.join(wf),word]
    def clean(x):
        x = unicodedata.normalize('NFKC',' '.join(x.split()))
        return normalize(x,cmap)
    return '\t'.join(map(clean,fields))

def progress(raw, limit):
    result = {}
    for line in raw.decode().splitlines():
        fields = line.split('\t')
        if len(fields)!=9 or len(line)>160:
            raise ValueError('invalid schedule')
        i,state,step,reps,lapses = map(int,fields[:5])
        stability,difficulty = map(float,fields[5:7])
        due,last = map(int,fields[7:])
        if not (0<=i<limit and i not in result and 0<=state<=3 and 0<=lapses<=reps
                and 0<=stability<1e9 and 0<=difficulty<=11 and 0<=due<2**32 and 0<=last<2**32):
            raise ValueError('invalid values')
        result[i] = [state,reps,lapses,stability,difficulty,due,last]
    return result

class Study:
    def __init__(self,db,root=ROOT):
        self.db = db
        self.cmap = set(json.loads((root/'glyphs.json').read_text()))
        self.words = {}
        lines = (root/'ielts_3661.tsv').read_text().splitlines()
        if len(lines)!=3661:
            raise ValueError('wrong deck')
        for line in lines:
            self.words.setdefault(line.split('\t')[1].lower(),line)
        with sqlite3.connect(db) as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS reading(word TEXT PRIMARY KEY, card TEXT, attempts INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS schedules(deck TEXT PRIMARY KEY, data TEXT NOT NULL);
            """)

    def sync(self,raw,record,today):
        header,body = raw.split(b'\n',1)
        magic,offset,digest,n,m = header.split()
        offset,digest,n,m = map(int,(offset,digest,n,m))
        if magic!=b'X7S1' or not (0<=n<=65536 and 0<=m<=262144 and n+m<=len(body)):
            raise ValueError('bad frame')
        clips,todos = [],[]
        for line in body[:n].splitlines():
            op = json.loads(line)
            if not isinstance(op,dict):
                raise ValueError('invalid op')
            if op.get('type')=='clip':
                word = op.get('word')
                if not isinstance(word,str) or not re.fullmatch("[a-zA-Z][a-zA-Z'-]{0,47}",word):
                    raise ValueError('invalid word')
                clips.append(word.lower())
            else:
                todos.append(op)
        with LOCK, sqlite3.connect(self.db) as c:
            rows = [r[0] for r in c.execute('SELECT card FROM reading WHERE card IS NOT NULL ORDER BY rowid')]
            data = ''.join(x+'\n' for x in rows).encode()
            if offset<0 or offset>len(data) or (offset and data[offset-1]!=10) or checksum(data[:offset])!=digest:
                raise ValueError('prefix mismatch')
            schedules = {'ielts':progress(body[n:n+m],3661),'reading':progress(body[n+m:],data[:offset].count(b'\n'))}
            for op in todos:
                record(self.db,op)
            c.executemany('INSERT OR IGNORE INTO reading(word) VALUES(?)',[(w,) for w in clips])
            c.executemany('INSERT OR REPLACE INTO schedules VALUES(?,?)',[(k,json.dumps(v)) for k,v in schedules.items()])
            c.commit()
            # Append only. The FSRS key is the physical line number, including after retries.
            deadline = time.monotonic()+3
            for (w,) in c.execute('SELECT word FROM reading WHERE card IS NULL ORDER BY attempts,rowid LIMIT 20').fetchall():
                if time.monotonic()>deadline:
                    break
                try:
                    row = self.words.get(w) or lookup(w,self.cmap)
                    cols = row.split('\t')
                    if len(cols)!=10 or not cols[4] or len(row.encode())>=3071:
                        raise ValueError('incomplete card')
                except Exception as exc:
                    print('study pending:',type(exc).__name__,file=sys.stderr,flush=True)
                    c.execute('UPDATE reading SET attempts=attempts+1 WHERE word=?',(w,))
                    continue
                # Move resolved entries to the tail so a previously failed lookup cannot reorder cards.
                c.execute('DELETE FROM reading WHERE word=?',(w,))
                c.execute('INSERT INTO reading(word,card) VALUES(?,?)',(w,row))
                data += (row+'\n').encode()
            pending = c.execute('SELECT count(*) FROM reading WHERE card IS NULL').fetchone()[0]
            end = min(len(data),offset+192*1024)
            end = data.rfind(b'\n',0,end)+1
            meta = dict(server_epoch=int(time.time()), pending=bool(pending or end<len(data)))
            line = json.dumps(json.loads(today()),ensure_ascii=False,separators=(',',':'))
            return (json.dumps(meta,separators=(',',':'))+'\n'+line+'\n').encode()+data[offset:end]

def export(db):
    with sqlite3.connect(f'file:{db}?mode=ro',uri=True) as c:
        c.execute('BEGIN')
        return dict(cards=[r[0] for r in c.execute('SELECT card FROM reading WHERE card IS NOT NULL ORDER BY rowid')],
                    schedules={k:json.loads(v) for k,v in c.execute('SELECT deck,data FROM schedules')})

if __name__=='__main__':
    print(json.dumps(export(Path.home()/'.local/state/elink/x7_inbox.sqlite3')))
