"""Resolve quest ids from archive hashes and write re/quests.json (definition + text per quest)."""
import sys, os, re, json, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sqp import Sqp
from questdec import dec, text
def parse(t):
    out = {}
    for m in re.finditer(r'(?m)^\[(\w+)\][ \t]*(?:"((?:[^"\\]|\\.)*)"|([^\n]*))', t.replace('\r\n', '\n')):
        k, q, v = m.groups()
        if q is not None: out[k] = q
        else:
            v = v.strip(); p = v.split()
            out[k] = [int(x) for x in p] if p and all(re.fullmatch(r'-?\d+', x) for x in p) else v
            if isinstance(out[k], list) and len(out[k]) == 1: out[k] = out[k][0]
    return out
if __name__ == '__main__':
    a = Sqp(sys.argv[1]); q = {}; ext = collections.Counter()
    for i in range(0, 20000):
        r = {}
        for e in ('tas', 'str', 'task', 'string'):
            b = a.find('../Data/Task/%d.%s' % (i, e))
            if b is not None: r[e] = b; ext[e] += 1
        if r: q[i] = r
    print('ids', len(q), ext, 'range', min(q), max(q)); out = {}
    for i, r in q.items():
        d = parse(text(dec(a.read(r['tas' if 'tas' in r else 'task'])))) if 'tas' in r or 'task' in r else {}
        for e in ('str', 'string'):
            if e in r: d['Text'] = parse(text(dec(a.read(r[e])))); break
        out[i] = d
    json.dump(out, open(sys.argv[2], 'w', encoding='utf-8'), ensure_ascii=False, indent=0)
    names = sum(1 for d in out.values() if d.get('Text', {}).get('Name')); print('with names', names)
    for i in sorted(out)[:12]: print(i, out[i].get('Text', {}).get('Name'), 'npc', out[i].get('Accept_NpcID'), '->', out[i].get('Complete_NpcID'), 'lvl', out[i].get('Accept_Level'), 'mon', out[i].get('Complete_Monster1'), 'exp', out[i].get('Reward_Success_Exp'))
