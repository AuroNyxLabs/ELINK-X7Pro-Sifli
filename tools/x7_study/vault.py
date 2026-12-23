"""Update only X7-managed fields, retain user text and custom frontmatter."""
import datetime as dt
import json
import re
import subprocess
from pathlib import Path

HOME = Path.home()
ROOT = HOME/'Obsidian/Gilgamesh/04 Vocabulary'
DATA = HOME/'.local/share/elink-study'
NAMES = {'ielts':'雅思','reading':'阅读划词'}

def date(minutes):
    if minutes<28000000:
        return None
    return dt.datetime.fromtimestamp(minutes*60,dt.timezone.utc).astimezone().isoformat(timespec='seconds')

def replace(p,value):
    tmp = p.with_suffix('.x7tmp')
    tmp.write_text(value)
    tmp.replace(p)

def render(p,deck,i,row,schedule):
    num,word,phone,pos,meaning,en,zh,roots,memory,syllables=row.split('\t')
    state,reps,lapses,stability,difficulty,due,last=schedule or [0]*7
    key = f'{deck}-{i+1}'
    fields = dict(elink_x7=key,elink_deck=NAMES[deck],elink_status=['new','learning','review','relearning'][state],
                  elink_reviews=reps,elink_lapses=lapses,elink_stability=stability,elink_difficulty=difficulty,
                  elink_due=date(due),elink_last_review=date(last))
    old = p.read_text() if p.exists() else ''
    if old:
        header,sep,body = old[4:].partition('\n---\n')
        if not old.startswith('---\n') or not sep or f'elink_x7: "{key}"' not in header.splitlines():
            raise ValueError(f'Unmanaged note at {key}')
        rest = '\n'.join(line for line in header.splitlines() if line.split(':',1)[0] not in fields)
    else:
        info = dict(word=word,phonetic=phone,pos=pos,meaning_zh=meaning,context=en,sources=[NAMES[deck]])
        rest = '\n'.join(f'{k}: {json.dumps(v,ensure_ascii=False)}' for k,v in info.items())
        body = '\n\n'.join(x for x in ['# '+word,syllables,phone,meaning,en,zh,roots,memory] if x)+'\n'
    front = '\n'.join(f'{k}: {json.dumps(v,ensure_ascii=False)}' for k,v in fields.items())
    new = f'---\n{front}\n{rest}\n---\n{body}'
    if new!=old:
        replace(p,new)
    return int(new!=old)

def update(root,data,snapshot):
    decks = dict(ielts=(data/'ielts_3661.tsv').read_text().splitlines(),reading=snapshot['cards'])
    if len(decks['ielts'])!=3661:
        raise ValueError('Expected 3661 IELTS cards')
    prev = data/'last.json'
    if prev.exists() and json.loads(prev.read_text())==snapshot and all((root/'words'/name).is_dir() for name in NAMES.values()):
        return
    for deck,rows in decks.items():
        folder = root/'words'/NAMES[deck]
        folder.mkdir(parents=True,exist_ok=True)
        schedules = snapshot['schedules'].get(deck,{})
        changed = 0
        for i,row in enumerate(rows):
            word = re.sub(r"[^\w '-]",'_',row.split('\t')[1])[:80]
            p = folder/f'{i+1:04d} {word}.md'
            changed += render(p,deck,i,row,schedules.get(str(i)))
        print(deck,'cards',len(rows),'studied',len(schedules),'changed',changed)
    replace(prev,json.dumps(snapshot))

if __name__=='__main__':
    raw = subprocess.check_output(['ssh','-i',str(HOME/'.ssh/elink_atlas'),'-o','BatchMode=yes','-o','ConnectTimeout=5',
                 'atlas@atlas-core.local','python3 -B ~/elink-dev/study98/study.py'],timeout=20)
    update(ROOT,DATA,json.loads(raw))
