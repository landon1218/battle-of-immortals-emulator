"""Reads the original game server's own files into server/data/real, for the emulator to use in place of its guesses.

  python tools/data/build_real.py [path of the GameServer folder]

Without an argument it takes the copy in "BOI SERVER ACTUAL FILES". The emulator works without the result: every user of
boi/real.py falls back to what can be worked out from the client.

The server is of 2011, the client newer. Map numbers are matched by map folder; monsters, items or NPCs the client does not know
are left out here."""
import collections
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'server'))
from boi.data import DATA, TILE  # noqa: E402

SOURCE = os.path.join(ROOT, 'BOI SERVER ACTUAL FILES', 'Windows XP - game server', 'Windows', 'GameServer')
OUT = os.path.join(ROOT, 'server', 'data', 'real')


def number(s, default=0):
    try:
        f = float(s)
        return int(f) if f == int(f) else f
    except (TypeError, ValueError):
        return default


def slk(base, name):
    """[{column name: value}] of a table; the second row holds the column names."""
    with open(os.path.join(base, 'Slk', *name.split('/')) + '.slk', 'rb') as f:
        text = f.read().decode('gb18030', 'replace')
    rows, x, y = {}, 1, 1
    for line in re.split(r'\r\n|\n|\r', text):
        if line[:2] not in ('C;', 'F;'):
            continue
        value = None
        for a in re.split(r'(?<!;);(?!;)', line)[1:]:
            if a[:1] == 'Y' and a[1:].isdigit():
                y = int(a[1:])
            elif a[:1] == 'X' and a[1:].isdigit():
                x = int(a[1:])
            elif a[:1] == 'K' and value is None and line[0] == 'C':
                value = a[1:]
        if value is not None:
            rows.setdefault(y, {})[x] = value[1:-1].replace(';;', ';') if value.startswith('"') else value
    head = rows.get(2, {})
    return [{head.get(x, x): v.strip() for x, v in rows[y].items()} for y in sorted(rows) if y > 2]


def save(name, value):
    os.makedirs(OUT, exist_ok=True)
    raw = json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()
    with open(os.path.join(OUT, name + '.z'), 'wb') as f:
        f.write(zlib.compress(raw, 9))
    print('%-10s %8d bytes' % (name, os.path.getsize(f.name)))


def maps(base):
    """map folder (lower case) -> number in the client."""
    client = collections.defaultdict(list)
    for r in DATA.rows('WorldMapCfg'):
        client[r[2].lower()].append(int(r[0]))
    out = {}
    for r in slk(base, 'WorldMapCfg'):
        ids, i = client.get((r.get('MonsterPrefix') or '').lower(), []), number(r.get('MapId'), -1)
        if ids:
            out[r['MonsterPrefix'].lower()] = i if i in ids else ids[0]
    return out


def spawns(base):
    """map -> [[monster, x, y, milliseconds until it is back, 1 = strolls, AI script]]"""
    out, folder, known = {}, os.path.join(base, 'Data', 'World'), maps(base)
    for f in sorted(os.listdir(folder)):
        if not f.lower().endswith('.mapmst.xml') or f.lower()[:-11] not in known:
            continue
        rows = []
        for e in ET.parse(os.path.join(folder, f)).iter('MonsterGroupInfo'):
            i = int(e.get('Index'))
            if i in DATA.monsters and e.get('Enable') == 'true':
                ai = e.get('LuaScript') or ''
                rows += [[i, round(float(e.get('X')) * TILE, 2), round(float(e.get('Y')) * TILE, 2), int(e.get('Relife')), int(e.get('RandRange') == 'true'),
                          '' if ai == 'NULL' else ai]] * int(e.get('Number'))
        if rows:
            out[known[f.lower()[:-11]]] = rows
    return out


def groups(rows, key):
    """Rows of one owner follow each other and only the first names it."""
    out, owner = {}, None
    for r in rows:
        owner = r.get(key) or owner
        out.setdefault(owner, []).append(r)
    return out


def drops(base):
    names = ('ItemId', 'Probability', 'RandCount', 'PackProbability', 'PackProbabilityRate')
    mobs = {}
    for m, rows in groups(slk(base, 'DropItem/Monster'), 'MonsterId').items():
        if number(m) in DATA.monsters:
            mobs[m] = [[number(r.get(n)) for n in names] + [[p for k in range(5) if (p := number(r.get('CPID%d' % k), -1)) > 0]] for r in rows]
    packs = {p: [[number(r.get('ItemId')), number(r.get('Probability')), number(r.get('MinDropCount'), 1), number(r.get('MaxDropCount'), 1), number(r.get('Repeat'))]
                 for r in rows] for p, rows in groups(slk(base, 'DropItem/Common'), 'PackId').items() if p}
    task = collections.defaultdict(list)
    for r in slk(base, 'DropItem/task'):
        if number(r.get('MonsterId')):
            task[r['MonsterId']].append([number(r.get(k)) for k in ('TaskId', 'ItemId', 'Probability')])
    limit = {r['ItemID']: [number(r.get('LimitCount')), number(r.get('BakID'))] for r in slk(base, 'DropItem/ItemLimit') if number(r.get('ItemID'))}
    return {'monsters': mobs, 'packs': packs, 'quests': task, 'limits': limit}


def shops(base):
    """npc -> [[item, price kind, credit id, price, needed credit id, needed credit]]"""
    out = {}
    for r in slk(base, 'ShopItem'):
        n, i = number(r.get('NpcID')), number(r.get('ItemID'))
        if n in DATA.npcs and i in DATA.items:
            out.setdefault(n, []).append([i] + [number(r.get(k)) for k in ('Type', 'CreditID', 'Price', 'ConCreditID', 'ConCreditValue')])
    return out


def monsters(base):
    """Columns the client's table does not have, or shows differently."""
    keep = ('MaxHP', 'MinPhyAtk', 'MaxPhyAtk', 'MagicAtk', 'Hit', 'IfInitiative', 'MoveSpeed', 'IdleMoveSpeed', 'DropPet', 'DropPetRate', 'PetPackRate', 'BodyModify',
            'BaseEnmityRange', 'Credit', 'CreditValue', 'Bull', 'BullContent', 'AIScript', 'DeathScript', 'IfDisappear', 'DisappearTime')
    out = {}
    for r in slk(base, 'monster'):
        i = number(r.get('MonsterID'))
        if i in DATA.monsters:
            out[i] = {k: v if k in ('DropPet', 'DropPetRate', 'BullContent', 'AIScript', 'DeathScript') else number(v) for k in keep if (v := r.get(k)) not in (None, '', '0', 'NULL')}
    return out


def classes(base):
    out = {'convert': {}}
    for i, name in enumerate(('Warrior', 'Knight', 'Robber', 'Taoist', 'Priest'), 1):
        out[i] = [[r['Level'], {k: number(v) for k, v in r.items() if isinstance(k, str) and k not in ('Level', 'LearnSkill') and number(v)}, r.get('LearnSkill') or '']
                  for r in slk(base, 'GrowthUp/s' + name)]
    for r in slk(base, 'GrowthUp/sAttributeConvert'):
        out['convert'][r['ParamName']] = [number(r.get(k)) for k in ('Warrior', 'Knight', 'Assassin', 'Mage', 'Priest')]
    out['rebirth'] = [[number(r.get(k)) for k in ('Counts', 'BeforeLevel', 'AfterLevel', 'GivePoint', 'GiveExpRate')] for r in slk(base, 'GrowthUp/sRenascence')]
    return out


def scripts(base):
    """The .s scripts: tables of who runs which, and the texts."""
    def table(name, key):
        return {r[key]: r['FileName'].replace('\\', '/').lower() for r in slk(base, 'Script/' + name) if r.get(key) and r.get('FileName')}

    texts, folder = {}, os.path.join(base, 'Script')
    for where, _, files in os.walk(folder):
        for f in files:
            if not f.lower().endswith('.s') or f.lower().startswith('copy'):
                continue
            path = os.path.join(where, f)
            with open(path, 'rb') as h:
                raw = h.read()
            texts['script/' + os.path.relpath(path, folder).replace('\\', '/').lower()] = raw.decode('gb18030', 'replace').replace('\r\n', '\n').strip('\ufeff')
    npcs = {r['NpcID']: [r['FileName'].replace('\\', '/').lower()] + [r.get('Option%d' % k, '') for k in range(24)] for r in slk(base, 'Script/NpcScript') if r.get('NpcID') and r.get('FileName')}
    areas = [[number(r.get('SrcMapId'))] + [r.get(k, '') for k in ('SrcLeftTop', 'SrcRightTop', 'SrcLeftBottom', 'SrcRightBottom')] + [r['FileName'].replace('\\', '/').lower(), number(r.get('EffectType'))]
             for r in slk(base, 'Script/AreaScript') if r.get('FileName')]
    return {'npc': npcs, 'item': table('ItemScript', 'ItemId'), 'monster': table('MonsterScript', 'MonsterID'), 'dungeon': table('EctypeScript', 'RefMapID'), 'area': areas, 'files': texts}


def misc(base):
    revive = {}
    for r in slk(base, 'RelivePos'):
        if r.get('LandId', '').isdigit():
            revive.setdefault(r['LandId'], []).append([number(r.get(k)) for k in ('MapX', 'MapY', 'ReliveType', 'VestType')])
    keys = ('MaxHP', 'MaxMP', 'MinPhyAtk', 'MaxPhyAtk', 'MagicAtk', 'PhyDef', 'MagicDef', 'Hit', 'Flee', 'Critical', 'MonsterExp')
    growth = {r['MonsterLv']: [number(r.get(k)) for k in keys] for r in slk(base, 'monsteradd') if r.get('MonsterLv', '').isdigit()}
    kinds = {r['MonsteraddId']: [number(r.get(k)) for k in keys] for r in slk(base, 'monsteraddr') if r.get('MonsteraddId', '').isdigit()}
    copies = {r['RefMapID']: [number(r.get(k)) for k in ('Lifecycle', 'ReliveMapX', 'ReliveMapY', 'EctypeType')] for r in slk(base, 'WorldMapEctype') if r.get('RefMapID', '').isdigit()}
    used_up = [int(r['ID']) for r in slk(base, 'item') if r.get('IsExpendable') == '1']
    return {'revive': revive, 'growth': growth, 'kinds': kinds, 'copies': copies, 'used_up': used_up}


def main():
    base = sys.argv[1] if len(sys.argv) > 1 else SOURCE
    if not os.path.isdir(os.path.join(base, 'Slk')):
        sys.exit('No Slk folder in ' + base)
    for part in (spawns, drops, shops, monsters, classes, scripts, misc):
        save(part.__name__, part(base))


if __name__ == '__main__':
    main()
