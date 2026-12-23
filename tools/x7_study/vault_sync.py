"""Server-side X7 -> Gilgamesh Obsidian wordbook writer (runs on the box, no Mac needed).

study.Study.sync() calls update_from_db() after committing a X7 frame; the existing
Obsidian Headless (`ob sync --continuous --path .../Gilgamesh`) publishes the vault to
Obsidian Sync.  Only X7-managed elink_* fields (and new reading notes) are written;
normal syncs touch only the cards whose schedule/card actually changed.
"""
import datetime as dt
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = Path('/var/lib/elink/obsidian/Gilgamesh/04 Vocabulary')
NAMES = {'ielts': '雅思', 'reading': '阅读划词'}
STATE = HERE / 'vault_last.json'


def date(minutes):
    if minutes < 28000000:
        return None
    return dt.datetime.fromtimestamp(minutes * 60, dt.timezone.utc).astimezone().isoformat(timespec='seconds')


def replace(p, value):
    tmp = p.with_suffix('.x7tmp')
    tmp.write_text(value)
    tmp.replace(p)


def render(p, deck, i, row, schedule):
    num, word, phone, pos, meaning, en, zh, roots, memory, syllables = row.split('\t')
    state, reps, lapses, stability, difficulty, due, last = schedule or [0] * 7
    key = f'{deck}-{i+1}'
    fields = dict(elink_x7=key, elink_deck=NAMES[deck], elink_status=['new', 'learning', 'review', 'relearning'][state],
                  elink_reviews=reps, elink_lapses=lapses, elink_stability=stability, elink_difficulty=difficulty,
                  elink_due=date(due), elink_last_review=date(last))
    old = p.read_text() if p.exists() else ''
    if old:
        header, sep, body = old[4:].partition('\n---\n')
        if not old.startswith('---\n') or not sep or f'elink_x7: "{key}"' not in header.splitlines():
            raise ValueError(f'Unmanaged note at {key}')
        rest = '\n'.join(line for line in header.splitlines() if line.split(':', 1)[0] not in fields)
    else:
        info = dict(word=word, phonetic=phone, pos=pos, meaning_zh=meaning, context=en, sources=[NAMES[deck]])
        rest = '\n'.join(f'{k}: {json.dumps(v, ensure_ascii=False)}' for k, v in info.items())
        body = '\n\n'.join(x for x in ['# ' + word, syllables, phone, meaning, en, zh, roots, memory] if x) + '\n'
    front = '\n'.join(f'{k}: {json.dumps(v, ensure_ascii=False)}' for k, v in fields.items())
    new = f'---\n{front}\n{rest}\n---\n{body}'
    if new != old:
        replace(p, new)
    return int(new != old)


def _changed(prev, snap, deck, n):
    if prev is None:
        return range(n)
    changed = set()
    ps = prev.get('schedules', {}).get(deck, {}) or {}
    ns = snap.get('schedules', {}).get(deck, {}) or {}
    for k in set(ps) | set(ns):
        if ps.get(k) != ns.get(k):
            try:
                changed.add(int(k))
            except (TypeError, ValueError):
                pass
    if deck == 'reading':
        old = list(prev.get('cards') or [])
        new = list(snap.get('cards') or [])
        if new[:len(old)] != old:
            return range(n)          # cards were rewritten: fall back to a full pass
        changed.update(range(len(old), len(new)))
    return sorted(x for x in changed if 0 <= x < n)


def update(root, data, snapshot, state=None):
    """Apply snapshot to the vault; returns number of notes rewritten."""
    root = Path(root)
    data = Path(data)
    state = Path(state) if state else STATE
    rows = (data / 'ielts_3661.tsv').read_text().splitlines()
    if len(rows) != 3661:
        raise ValueError('Expected 3661 IELTS cards')
    decks = {'ielts': rows, 'reading': snapshot.get('cards') or []}
    prev = None
    if state.exists():
        try:
            prev = json.loads(state.read_text())
        except Exception:
            prev = None
    missing_dirs = not all((root / 'words' / n).is_dir() for n in NAMES.values())
    if prev == snapshot and not missing_dirs:
        return 0
    total = 0
    for deck, deckrows in decks.items():
        folder = root / 'words' / NAMES[deck]
        folder.mkdir(parents=True, exist_ok=True)
        idxs = range(len(deckrows)) if (prev is None or missing_dirs) else _changed(prev, snapshot, deck, len(deckrows))
        sch = snapshot.get('schedules', {}).get(deck, {}) or {}
        for i in idxs:
            row = deckrows[i]
            word = re.sub(r"[^\w '-]", '_', row.split('\t')[1])[:80]
            p = folder / f'{i + 1:04d} {word}.md'
            total += render(p, deck, i, row, sch.get(str(i)))
    replace(state, json.dumps(snapshot))
    return total


def update_from_db(db):
    """Called from study.Study.sync() after the frame was committed."""
    import study
    return update(ROOT, HERE, study.export(db))


if __name__ == '__main__':
    db = sys.argv[1] if len(sys.argv) > 1 else str(Path.home() / '.local/state/elink/x7_inbox.sqlite3')
    print('vault notes rewritten:', update_from_db(db))
