"""Validate device glyphs and rebuild the offset table without changing FSRS identities."""
import re
import struct
import sys
import unicodedata
from pathlib import Path

IPA = str.maketrans(dict(zip("əɪːʊɒɔʒʃˈɜʌɛɚŋɝˌɑɡθð", ["e","i",":","u","o","o","zh","sh","'","er","u","e","er","ng","er",",","a","g","th","dh"])))

def normalize(s, cmap):
    s = s.replace("㬵","胶")
    def glyph(c):
        if ord(c) in cmap or c in "\t\n":
            return c
        if ord(c) in IPA:
            return c.translate(IPA)
        return "".join(x for x in unicodedata.normalize("NFD",c) if not unicodedata.combining(x))
    result = "".join(map(glyph,s))
    bad = {c for c in result if c not in "\t\n" and (ord(c) not in cmap or re.match("[⺀-⿟\ue000-\ufaff�]",c))}
    if bad:
        raise ValueError(sorted(bad))
    return result

def build(src, old, font, dest):
    from fontTools.ttLib import TTFont
    cmap = TTFont(font).getBestCmap()
    raw = normalize(Path(src).read_text(), cmap)
    rows = raw.splitlines()
    before = Path(old).read_text().splitlines()
    if len(rows)!=3661 or len(before)!=3661:
        raise ValueError("count")
    data = bytearray()
    idx = bytearray(struct.pack("<4sII",b"ELDX",1,len(rows)))
    for i,line in enumerate(rows):
        fields = line.split("\t")
        if (len(fields)!=10 or not fields[4].strip() or fields[:2]!=before[i].split("\t")[:2]
                or len(line.encode())>=3071):
            raise ValueError(i+1)
        idx.extend(struct.pack("<I",len(data)))
        data.extend((line+"\n").encode())
    Path(dest).mkdir(exist_ok=True)
    for ext,blob in [('tsv',data),('idx',idx)]:
        (Path(dest)/('ielts_3661.'+ext)).write_bytes(blob)
    print("rows=3661 changed_ids=0 missing_glyphs=0 bytes=",len(data))

if __name__=="__main__":
    build(*sys.argv[1:])
