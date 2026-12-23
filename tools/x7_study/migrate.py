"""One-time staged Gilgamesh migration, with backup outside the vault."""
import shutil
from vault import ROOT, DATA, update, NAMES, HOME
import json
from study import progress

def migrate(backup, fsrs):
    if backup.exists() or (ROOT/'words'/NAMES['ielts']).exists():
        raise FileExistsError('Already migrated or backup exists')
    backup.mkdir(mode=0o700, parents=True)
    shutil.copytree(ROOT,backup/'original')
    staging=backup/'staging'
    base=(ROOT/'词汇库.base').read_text()
    views = ''
    for name in NAMES.values():
        views += f"""  - type: table
    name: {name}
    filters:
      and:
        - 'elink_deck == "{name}"'
    order:
      - note.word
      - note.phonetic
      - note.meaning_zh
      - formula.mastery_label
      - note.elink_reviews
      - formula.next_review_label
    sort:
      - property: file.name
        direction: ASC
"""
    base=base.replace('views:\n','views:\n'+views).replace('properties:\n','properties:\n  note.elink_deck:\n    displayName: 单词本\n')
    snapshot=dict(cards=[],schedules=dict(ielts=progress(fsrs.read_bytes(),3661),reading={}))
    update(staging,DATA,json.loads(json.dumps(snapshot)))
    (staging/'词汇库.base').write_text(base)
    if len(list((staging/'words'/NAMES['ielts']).glob('*.md')))!=3661:
        raise ValueError('incomplete')
    for p in ROOT.rglob('*'):
        if p.is_file() and p.read_bytes()!=(backup/'original'/p.relative_to(ROOT)).read_bytes():
            raise ValueError('concurrent edit')
    (ROOT/'words').rename(backup/'previous-words')
    try:
        (staging/'words').rename(ROOT/'words')
        (staging/'词汇库.base').replace(ROOT/'词汇库.base')
    except Exception:
        if (ROOT/'words').exists():
            (ROOT/'words').rename(staging/'words')
        (backup/'previous-words').rename(ROOT/'words')
        raise

if __name__=='__main__':
    from pathlib import Path
    import sys
    migrate(Path(sys.argv[1]), Path(sys.argv[2]))
