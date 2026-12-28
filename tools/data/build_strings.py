"""Extract the string tables from Other.sqp. '#N' in slk tables indexes one of them."""
import sys, os, re, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sqp import Sqp
from questdec import dec, text
a = Sqp(sys.argv[1]); out = sys.argv[2]; os.makedirs(out, exist_ok=True); byidx = {}
cand = [p+n+e for p in ('../Data/', 'Language/', '../Data/Language/', '../LogicData/', '../Data/Task/', '') for n in ('String', 'item', 'str', 'ErrorString', 'Error', 'guild', 'NpcTalk', 'story', 'MainStory', 'GuildError', 'servererror', 'GuildErr', 'ServerString', 'ui', 'task') for e in ('.str', '.string', '.txt', '.slk')]
for n in cand:
    i = a.find(n)
    if i is not None: byidx[i] = n
print(byidx)
for i in [0, 1, 2, 3, 4, 5, 6, len(a.B)-4, len(a.B)-3, len(a.B)-2, len(a.B)-1]:
    t = text(dec(a.read(i))).replace('\r\n', '\n'); n = byidx.get(i, 'idx%05d' % i).replace('../', '').replace('/', '_')
    d = dict(re.findall(r'(?m)^(\S+)[ \t]+"((?:[^"\\]|\\.)*)"', t)); print(i, n, len(d), list(d.items())[1][1][:50] if len(d) > 1 else '')
    json.dump(d, open(os.path.join(out, n+'.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=0)
