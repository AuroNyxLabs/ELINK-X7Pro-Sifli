#!/usr/bin/env python3
"""ELINK IELTS deck validator: structure + data sanity + device-glyph coverage.

Usage: validate_deck.py <ielts_3661.tsv> <ielts_3661.idx> <glyphs.json> [out.json]
Exit code 0 only when every hard check passes.
"""
import json, re, struct, sys, unicodedata
from collections import Counter
from pathlib import Path

POS = re.compile(r'^(n|v|vt|vi|adj|adv|prep|conj|pron|num|art|int|interj|aux|abbr|pl|pref|suf)\.')
CJK = re.compile(r'[\u4e00-\u9fff]')
RADICAL_SUPP = re.compile(r'[\u2e80-\u2eff\ue000-\uf8ff\ufffd]')

def validate(tsv, idxp, glyphp):
    errors, warnings = [], []
    raw = Path(tsv).read_bytes()
    rows = raw.decode('utf-8').splitlines()
    if len(rows) != 3661:
        errors.append(f'row count {len(rows)} != 3661')
    fields = [r.split('\t') for r in rows]
    bad_shape = [i+1 for i, f in enumerate(fields) if len(f) != 10]
    if bad_shape: errors.append(f'bad field count: {bad_shape[:10]}')
    idx = Path(idxp).read_bytes()
    magic, ver, count = struct.unpack_from('<4sII', idx, 0)
    if (magic, ver, count) != (b'ELDX', 1, 3661): errors.append(f'idx header {magic} {ver} {count}')
    offs = struct.unpack_from('<3661I', idx, 12)
    pos = 0
    for i, r in enumerate(rows):
        line = (r + '\n').encode()
        if offs[i] != pos: errors.append(f'idx offset row {i+1}: {offs[i]} != {pos}'); break
        pos += len(line)
    if pos != len(raw): errors.append(f'idx final offset {pos} != {len(raw)}')
    for i, f in enumerate(fields):
        if len(f) != 10: continue
        n, w, ph, p, m, en, zh, roots, mem, syl = f
        if n != str(i+1): errors.append(f'row {i+1}: number field {n!r}')
        if not (1 <= len(w) <= 48 and '\t' not in w and re.match(r'[A-Za-z\u00c0-\u024f]', w)):
            errors.append(f'row {i+1}: word {w!r}')
        if not POS.match(p): errors.append(f'row {i+1}: pos {p!r}')
        if not m.strip(): errors.append(f'row {i+1}: empty meaning')
        if not CJK.search(m): errors.append(f'row {i+1}: no Chinese meaning')
        if RADICAL_SUPP.search('\t'.join(f)): errors.append(f'row {i+1}: radical-supplement/replacement char')
        if any(ord(c) < 32 and c != '\t' for c in '\t'.join(f)): errors.append(f'row {i+1}: control char')
        if bool(en) != bool(zh): errors.append(f'row {i+1}: example pair mismatch')
        if syl.replace('·', '').replace(' ', '').lower() != w.replace(' ', '').lower():
            errors.append(f'row {i+1}: syllables {syl!r} vs word {w!r}')
        if len(r.encode()) >= 3071: errors.append(f'row {i+1}: line too long')
    glyphs = set(json.loads(Path(glyphp).read_text()))
    missing = Counter()
    for f in fields:
        if len(f) != 10: continue
        for ch in '\t'.join(f):
            if ord(ch) > 127 and ord(ch) not in glyphs: missing[ch] += 1
    if missing: errors.append(f'glyphs missing in device font: {len(missing)} chars, {sum(missing.values())} uses, {missing.most_common(12)}')
    # warnings / stats, not corruption
    dups = Counter(w.lower() for _, w, *_ in fields)
    dup_words = sorted(w for w, n in dups.items() if n > 1)
    if dup_words: warnings.append(f'duplicate source words (kept, original deck order/ids preserved): {len(dup_words)} pairs')
    for i, f in enumerate(fields):
        if len(f) != 10: continue
        if not f[2]: warnings.append(f'row {i+1}: empty phonetic (no reliable source)')
        if not f[5] or not f[6]: warnings.append(f'row {i+1}: empty example pair')
        if not f[7]: warnings.append(f'row {i+1}: empty roots')
        if not f[8]: warnings.append(f'row {i+1}: empty memory')
        if len(re.sub(r'[\s;a-zA-Z.,;]+', '', f[4])) < 2: warnings.append(f'row {i+1}: very short meaning {f[4]!r}')
    stats = dict(rows=len(rows), bytes=len(raw), missing_glyphs=sum(missing.values()),
                 duplicate_words=len(dup_words), empty_phonetic=sum(1 for f in fields if len(f)==10 and not f[2]),
                 empty_example=sum(1 for f in fields if len(f)==10 and not f[5]),
                 empty_roots=sum(1 for f in fields if len(f)==10 and not f[7]),
                 empty_memory=sum(1 for f in fields if len(f)==10 and not f[8]),
                 max_meaning=max(len(f[4]) for f in fields if len(f)==10),
                 checks=['row count 3661','10 fields','idx offsets','sequential ids','word/pos format',
                         'meaning present + CJK','no radical-supplement/replacement char','no control chars',
                         'example pairs consistent','syllable dotted word matches','line < 3071 B',
                         'every non-ASCII glyph in device TTF cmap'])
    return errors, warnings, stats

if __name__ == '__main__':
    errs, warns, stats = validate(*sys.argv[1:4])
    out = dict(ok=not errs, errors=errs, warnings=len(warns), warning_examples=warns[:20], stats=stats)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    if len(sys.argv) > 4: Path(sys.argv[4]).write_text(json.dumps(out, ensure_ascii=False, indent=1))
    sys.exit(0 if not errs else 1)
