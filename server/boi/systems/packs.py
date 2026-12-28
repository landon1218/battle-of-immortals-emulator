"""Gift packs, salary cards and orbs: what "Right-click to open" gives.

The contents were only on the server, but most item texts list them ("Contains: Holy Water x100", "LV3 Gem Coin (Bound) x4").
This reads those lists. A pack whose text names nothing we can find is not used up. Own values: an orb that only promises
"a lot of EXP" gives EXP_SHARE of the level, and packs with several lines of rewards never roll dice unless the text says so."""
import random
import re
import time
from functools import cache

from .. import attrs as A
from .. import gear, stats
from ..bags import uses
from ..data import DATA
from ..forge import gem_effect, gem_level
from ..skills import BOOK
from ..social import text

EXP_SHARE = .05
PURSE_COINS = 2000                     # per level, for the purses with "lots of coins"
REBATE = 200                           # Salary of a Rebate Card
POTION_OF_POTENTIAL = 5
TIMES = {'once': 1, 'twice': 2, 'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'ten': 10}
OPENS = re.compile(r'open|unlock|contain|obtain:|grants?\s+\d|right-click to (use and )?(get|receive|gain)|use (it )?to (gain|get|obtain|receive|acquire)|get \d+', re.I)
SKIP = re.compile(r'Fortification|Mount\.|Pet Egg|Fatecharm|skillbook|Recipe|quest|Used to (craft|make)', re.I)
ONE_OF = re.compile(r'one of|randomly|random ', re.I)
NAMES = {'major fortified crystal': 'major fortify crystal', 'embedding charm': 'embed charm', 'bag extension': 'bag expansion', 'festival x2 exp stone': 'double exp stone',
         '1000 salary': 'bound salary card'}


def clean(desc):
    return re.sub(r'<#\w+=', '', desc or '').replace('\\n', '\n')


def norm(name):
    name = re.sub(r'\s+', ' ', name.lower().replace('’', "'")).strip(' .:·-*"')
    name = re.sub(r'\(\+(\d+)\)', r'+\1', name)
    return re.sub(r'^salary card (\d+)$', r'salary card (\1)', name)


@cache
def by_name():
    out = {}
    for i in DATA.item_infos.values():
        if i.name and i.type not in (12,):
            out.setdefault(norm(i.name), i.id)
    return out


def find(name):
    """(item id, bound) or None; plural names are tried as singular."""
    n = norm(name)
    n = NAMES.get(n, n)
    bound = '(bound)' in n
    plain = n.replace('(bound)', '').strip()
    for v in ([n, plain] if bound else [plain]):
        for cand in (v, v[:-1] if v.endswith('s') else v, re.sub(r'ies$', 'y', v)):
            if cand in by_name():
                return by_name()[cand], bound
    return None


COUNT = re.compile(r'^(?P<a>.+?)\s*[x*×]\s*(?P<n>\d+)$|^(?P<m>\d[\d,]*)\s+(?P<b>[A-Za-z].+)$')


@cache
def contents(item_id):
    """([(kind, value, count, bound)], one of them) from the item text. Kinds: item, coins, salary, exp, zen"""
    info = DATA.item(item_id)
    body = clean(info.desc)
    out = []
    if not OPENS.search(body) or SKIP.search(body.split('\n')[0]) or info.is_gear:
        return (), False
    for line in re.split(r'\n|,|;| and (?=\d|[A-Z][\w\' ]+ ?[x*]\d)', body):
        line = re.sub(r'^.*?(?:\bgain|\bget|\bobtain|\breceive|\bacquire|\bgrants?|\bcontains?|\bfor|pack, you can get)\b\s*:?\s*', '', line.strip(), flags=re.I) \
            if re.search(r'\d', line) else re.sub(r'^.*?(?:Open to receive|Right-click to get|Use to get|to open:)\s*', '', line.strip())
        line = re.sub(r'\((?:can|cannot|valid)[^)]*\)?.*$|\s*(?:by opening|when used|for gear|by using).*$|^(?:a|an|the)\s+', '', line, flags=re.I).strip(' .!:·')
        line = re.sub(r'(?<=[a-z)])x(?=\d+$)', ' x', line)
        m = COUNT.match(line)
        name, n = (m['a'] or m['b'], int((m['n'] or m['m']).replace(',', ''))) if m else (line, 1)
        low = norm(name)
        if m and re.fullmatch(r'(marketplace )?salary( x)?|points of marketplace salary', low):
            out.append(('salary', 0, n, False))
        elif m and low in ('coins', 'coin'):
            out.append(('coins', 0, n, False))
        elif m and low == 'thousand coins':
            out.append(('coins', 0, n * 1000, False))
        elif m and low in ('exp', 'million exp'):
            out.append(('exp', 0, n * (1_000_000 if 'mill' in low else 1), False))
        elif len(low) > 3 and (hit := find(name)) and hit[0] != item_id and 0 < n <= 999:
            out.append(('item', hit[0], n, hit[1]))
    return tuple(out), bool(ONE_OF.search(body))


@cache
def gems(level):
    return [i.id for i in DATA.item_infos.values() if i.type == gear.SEAL and gem_level(i) == level and gem_effect(i.id)]


def limits(info):
    """(level, uses a day) named by the text"""
    body = clean(info.desc)
    lv = re.search(r'(?:Must be LV|Required(?: Level)?: (?:LV)?|LV)(\d+)\+?(?: to use|\n|$| can open)', body)
    day = re.search(r'(?:up to )?(\w+) times? (?:a|per) day|(once|twice) (?:a|per) day', body, re.I)
    word = day and (day[1] or day[2]).lower()
    return int(lv[1]) if lv else 0, int(word) if word and word.isdigit() else TIMES.get(word, 0)


ENERGY_PACKS = {6070: (6049, 10), 50527: (6060, 1), 50528: (6061, 1), 50529: (6064, 1), 64326: (6061, 1), 64337: (6064, 1)}
SOUL_MERGES = {61075: (1, 61072, 3), 61083: (1, 61080, 2), 61076: (5, 61072, 1), 61077: (5, 61072, 1),
               61078: (5, 61074, 1), 61079: (5, 61074, 1), 61084: (5, 61080, 1), 61085: (5, 61080, 1)}
GLYPH_SCROLLS = {44250: (4913, 4917), 44251: (4914, 4918), 44252: (4917, 4919), 44253: (4918, 4920), 44254: (4919, 4921), 44255: (4920, 4922)}
STARWORD_SCROLLS = {53863: (53310, 53317), 53864: (53322, 53327)}
ZODIAC_EGGS = (62524, 62510, 62513, 62515, 62516, 62517, 62518, 62519, 62520, 62521, 62522, 62523)
GEM_PACKS_LV2 = {63425, 63426, 63427, 63428, 63429, 63444}
GEM_PACKS_LV3 = {63430, 63431, 63432, 63433, 63434, 63445}


def special(world, p, info):
    """Things without a list. -> what to do, or None"""
    name, add = info.name.strip(), world.events.add
    body = clean(info.desc)
    if info.id == 5702:                                       # 20 Asteroid Fragments -> 1 Common Asteroid (5627)
        if world.bags.count(p, 5702) < 20:
            text(p, 'You need 20 Asteroid Fragments to combine into a Common Asteroid.')
            return None
        return lambda: (world.bags.take(p, 5702, 19), world.bags.give_new(p, 5627, 1))
    if info.id in SOUL_MERGES:
        need, out_id, cnt = SOUL_MERGES[info.id]
        if world.bags.count(p, info.id) < need:
            text(p, 'You need %d of these to combine.' % need)
            return None
        return lambda: (world.bags.take(p, info.id, need - 1), world.bags.give_new(p, out_id, cnt, bound=1))
    if info.id == 44713:                                      # 3 Cores of Odin's Soul Jade -> 20273 LV4 Jade
        if world.bags.count(p, 44713) < 3:
            text(p, "You need 3 Cores of Odin's Soul Jade to combine.")
            return None
        return lambda: (world.bags.take(p, 44713, 2), world.bags.give_new(p, 20273, 1))
    if info.id in STARWORD_SCROLLS:
        src, dst = STARWORD_SCROLLS[info.id]
        if world.bags.count(p, src) < 1:
            text(p, 'You need %s in your bag.' % DATA.item(src).name.strip())
            return None
        return lambda: (world.bags.take(p, src, 1), world.bags.give_new(p, dst, 1))
    if info.id in GLYPH_SCROLLS:
        src, dst = GLYPH_SCROLLS[info.id]
        if world.bags.count(p, src) < 5:
            text(p, 'You need 5 %s in your bag.' % DATA.item(src).name.strip())
            return None
        return lambda: (world.bags.take(p, src, 5), world.bags.give_new(p, dst, 1))
    if info.id in ENERGY_PACKS:
        out_id, cnt = ENERGY_PACKS[info.id]
        return lambda: world.bags.give_new(p, out_id, cnt, bound=1)
    if info.id == 44533:                                      # Consumption Rankings Prize (First Place)
        return lambda: (world.bags.give_new(p, 62610, 1), world.bags.give_new(p, 44386, 1), add(p, A.SALARY, 50_000))
    if info.id == 4972:                                       # Ethereal Adornment - Holy Might (random LV90 adornment)
        return lambda: world.bags.give_new(p, random.choice((43000, 43001, 43002, 43003)), 1)
    if info.id == 12827:                                      # Celesoul Emblem (5/day Exaltation)
        from . import field_level
        return lambda: field_level.gain(world, p, 5000)
    if info.id == 12880:                                      # Atlantis Secret Medicine
        return lambda: world.events.gain_exp(p, 100_000)
    if info.id == 44138:                                      # Olympic Light (1/day)
        st = BOOK.status(11778, 1)
        return lambda: (world.events.gain_exp(p, int(stats.exp_to_next(p.level) * 0.05)), add(p, A.COINS, 20_000),
                        st and world.combat.add_status(p, p, st))
    if info.id in (44679, 44701, 44702):                      # Shepherd's Appreciation (Primary/Medium/Advanced)
        from . import field_level
        tier = {44679: 1, 44701: 2, 44702: 3}[info.id]
        return lambda: (world.events.gain_exp(p, int(stats.exp_to_next(p.level) * (0.03 + 0.02 * tier))),
                        field_level.gain(world, p, 2000 * tier) if p.field_level else add(p, A.COINS, 25_000 * tier))
    if info.id in (50026, 63174, 63173):                      # Valhalla Avengers Reputation (rep 15)
        from .battlefield import give_reputation
        amt = random.randint(100, 500) if info.id == 63173 else 200
        return lambda: give_reputation(p, 15, amt)
    if info.id == 59226:                                      # Creed of Redemption (Paladins rep 7)
        from .battlefield import give_reputation
        return lambda: give_reputation(p, 7, 1000)
    if info.id == 59130:                                      # Soul Badge (+3000 Deity)
        from . import cosmos
        return lambda: cosmos.gain_deity(world, p, 3000)
    if info.id == 59155:                                      # Faint Light Soul Power (+3 Deity Debris)
        return lambda: world.bags.give_new(p, 59144, 3, bound=1)
    if info.id in (50050, 50051, 50052, 59103, 59883):        # Feedback Orbs, Book of Enlightenment, Guardian Essence
        share = 0.10 if info.id == 59883 else 0.06
        return lambda: world.events.gain_exp(p, int(stats.exp_to_next(p.level) * share))
    if info.id == 59269:                                      # Hypnos' Will -> Meso Demigod title (70) + Deity
        from . import cosmos
        from ..social import grant_title
        return lambda: (grant_title(world, p, 70), cosmos.gain_deity(world, p, 5000))
    if info.id == 59290:                                      # Soul Crystal -> Oracle Set Fragment
        return lambda: world.bags.give_new(p, random.choice((40101, 40102, 40103)), 1, bound=1)
    if info.id == 59221:                                      # Titan's Gift -> Titan Badge (36507)
        return lambda: world.bags.give_new(p, 36507, 1, bound=1)
    if info.id == 59227:                                      # Scroll of the World Tree (+1 World Tree Garden entry today)
        from . import dungeons
        def _extra_garden():
            u = dungeons.used(p, 'garden')
            u[1] = max(-5, u[1] - 1)
            text(p, 'You gained one extra entry to World Tree Garden today.')
        return _extra_garden
    if info.id == 59555:                                      # Zodiac Pet Chest
        return lambda: world.bags.give_new(p, random.choice(ZODIAC_EGGS), 1)
    if info.id in GEM_PACKS_LV2 or info.id in GEM_PACKS_LV3:
        lv = 3 if info.id in GEM_PACKS_LV3 else 2
        pool = gems(lv)
        return pool and (lambda: [world.bags.give_new(p, random.choice(pool), 1, bound=1) for _ in range(3)])
    m = re.match(r'(?:Bound |Golden )?Salary Card(?: \((\d+)\))?$', name)
    if m and not re.search(r'\d+ (?:points of Marketplace )?Salary', body):
        return lambda: add(p, A.SALARY, int(m[1] or 200))
    m = re.match(r'Rebate Card(?: \(([\d,]+)\))?$', name)
    if m:
        return lambda: add(p, A.SALARY, int((m[1] or str(REBATE)).replace(',', '')))
    if 'lots of coins' in body or 'full of coins' in body or name in ('Silver Money Bag', 'Gold Money Bag'):
        mult = 3 if 'Gold' in name else 2 if 'Silver' in name else 1
        return lambda: add(p, A.COINS, PURSE_COINS * p.level * mult)
    if name == 'Double Salary Card':
        return lambda: add(p, A.SALARY, 4000)
    if info.id == 44505:
        return lambda: world.bags.give_new(p, 63751, 1, bound=1)
    if info.id in (6623, 6624):
        st = BOOK.status(11778 if info.id == 6623 else 11779, 1)
        return st and (lambda: world.combat.add_status(p, p, st))
    if info.id in (44518, 44519, 44520, 44521):
        tier = {44518: 1, 44520: 1, 44521: 1, 44519: 2}[info.id]
        chest = 64246 if tier >= 2 else 64245
        def _exp_pack():
            world.events.gain_exp(p, int(stats.exp_to_next(p.level) * (0.04 * tier)))
            add(p, A.COINS, 150_000 * tier)
            world.bags.give_new(p, 2 if tier >= 2 else 1, 3 * tier, bound=1)
            world.bags.give_new(p, chest, 1, bound=1)
        return _exp_pack
    if info.id in (59258, 59259, 59260, 59261, 59262, 59263):
        return lambda: (world.bags.give_new(p, 59350, 1, bound=1), add(p, A.COINS, 200_000), world.events.gain_exp(p, int(stats.exp_to_next(p.level) * 0.05)))
    if info.id in range(63227, 63242) or info.id in range(64550, 64556):
        def _tutor_pack():
            world.events.gain_exp(p, int(stats.exp_to_next(p.level) * 0.06))
            add(p, A.COINS, 80_000 + p.level * 1500)
            world.bags.give_new(p, 1, 3, bound=1)
        return _tutor_pack
    if info.id == 59075:
        if world.bags.count(p, 59075) < 4:
            text(p, 'You need 4 Warrior Return Crystals to exchange for a Prime Stone pack.')
            return None
        return lambda: (world.bags.take(p, 59075, 3), world.bags.give_new(p, 64246, 1, bound=1), world.events.gain_exp(p, int(stats.exp_to_next(p.level) * 0.05)))
    m = re.search(r'(\d+) (?:LV|level )(\d+) gems? randomly', body, re.I)
    if m:
        gem = random.choice(gems(int(m[2])) or [0])
        return gem and (lambda: world.bags.give_new(p, gem, int(m[1])))
    m = re.search(r'random (?:LV|level )(\d+) gem', body, re.I) or re.match(r'LV(\d+) Gem Chest$', name, re.I)
    if m:
        gem = random.choice(gems(int(m[1])) or [0])
        return gem and (lambda: world.bags.give_new(p, gem, 1))
    if name == 'Potion of Potential':
        return lambda: add(p, A.FREE_POINTS, POTION_OF_POTENTIAL)
    if re.search(r'EXP Orb|Book of EXP|Experience Pack', name) and not re.search(r'\d+ (?:million )?EXP', body):
        return lambda: world.events.gain_exp(p, int(stats.exp_to_next(p.level) * EXP_SHARE))
    return None


@uses
def open_pack(world, p, it, info, target):
    if info.type != 4:
        return False
    action = special(world, p, info)
    goods, one = contents(info.id) if not action else ((), False)
    if not action and not goods:
        return False
    level, daily = limits(info)
    if p.level < level:
        text(p, 'You need to be level %d to use this.' % level)
        return False
    used, today = p.vars.setdefault('packs', {}), time.strftime('%Y-%m-%d')
    if daily and used.get(str(info.id), ['', 0])[0] == today and used[str(info.id)][1] >= daily:
        text(p, 'You cannot use more of these today.')
        return False
    if one and len(goods) > 1:
        goods = (random.choice(goods),)
    wanted = [(v, n) for k, v, n, _ in goods if k == 'item']
    if not world.bags.fits(p, wanted):
        text(p, 'Your bag is full.')
        return False
    if not world.bags.take_slot(p, world.bags.by_guid(p, it['guid'])[0]):
        return False
    if daily:
        used[str(info.id)] = [today, used[str(info.id)][1] + 1 if used.get(str(info.id), [''])[0] == today else 1]
    if action:
        action()
    for kind, v, n, bound in goods:
        if kind == 'item':
            world.bags.give_new(p, v, n, **({'bound': 1} if bound or it.get('bound') else {}))
        elif kind == 'exp':
            world.events.gain_exp(p, n)
        else:
            world.events.add(p, A.COINS if kind == 'coins' else A.SALARY, n)
    return True
