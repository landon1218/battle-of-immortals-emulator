"""Treasure collection (treasure.ui, Treasure_Identify.UI, treasure_prize.ui).

21405 S>C u8 n, n x {u32 treasure, u32 count}      everything collected (0x5012E0)
21402 C>S u64 guid                                  put a treasure item into the collection
21406 S>C u32 treasure, u32 count (new);  21407 the same (count changed);  21408 S>C u32 treasure (gone)
21403 C>S u64 guid, u64 guid                        identify: the spell and the unidentified thing
21409 S>C u8 done, u32 item
21404 C>S u16 award / 21410 S>C u16 award, u8 ok

TreasureItem.slk: item, treasure. treasure_ui.slk: treasure, .., most (3). AppraisalTreasure.slk: unidentified item, spell level.
TreasureAward.slk: 1 award, 2 "treasure,count;..", 3 item. The award asks for the counts, it does not use them up (the window
keeps showing them). Own value: how often an identified thing is genuine."""
import random
import re
import time
from functools import cache

from .. import npcs, stats
from ..bags import R_COMBINE
from ..data import DATA
from ..handlers import on
from ..social import text
from ..wire import Writer

GENUINE = .6
SPELL_LEVEL = 55                       # "Required: LV55+"
EXP_TRIES, EXP_SHARE = 8, .01          # "EXP will be rewarded for the first 8 identification attempts", read as a day; the share of a level is ours
COLLECTOR = 99                         # Solkrarllis: "Can be turned in to Solkrarllis in Atlantis for 10/40 Expedition Reputation"
EXPEDITION = 9                         # reputel.slk


@cache
def treasure_of():
    return {int(r[0]): int(r[1]) for r in DATA.rows('TreasureItem')}


@cache
def limits():
    return {int(r[0]): int(r[3]) for r in DATA.rows('treasure_ui')}


@cache
def unidentified():
    """item -> spell level"""
    return {int(r[0]): int(r[1]) for r in DATA.rows('AppraisalTreasure')}


@cache
def awards():
    """award -> ({treasure: count}, item)"""
    return {int(r[1]): ({int(t): int(n) for t, n in re.findall(r'(\d+),(\d+)', r[2])}, int(r[3])) for r in DATA.rows('TreasureAward')}


@cache
def outcomes(item_id):
    """(genuine, forgery) of an unidentified treasure: ids are 200 below and 100 above, or 2 and 1 above."""
    real = next((i for i in (item_id - 200, item_id + 2) if i in treasure_of()), None)
    fake = next((i for i in (item_id + 100, item_id + 1) if (info := DATA.item(i)) and 'Fake' in info.name), None)
    return real, fake


def spell_level(info):
    m = re.match(r'Treasure Identify Spell LV(\d)', info.name)
    return int(m[1]) if m else 0


def state(p):
    d = p.vars.setdefault('treasure', {'have': {}, 'claimed': []})
    return d


def login(p):
    have = state(p)['have']
    w = Writer(21405).u8(len(have))
    for t, n in have.items():
        w.u32(int(t)).u32(n)
    p.send(w.build())


@cache
def worth(item_id):
    """Reputation for a treasure: the text names two numbers, a forgery gets the first and the real thing the second."""
    fake = 'Fake' in DATA.item(item_id).name
    info = DATA.item(item_id - 300 if fake else item_id)                # forgeries 65442.. of 65142..
    m = re.search(r'Solkrarllis in Atlantis for (\d+)(?:/(\d+))? Expedition', info.desc or '') if info else None
    return int(m[1] if fake else m[2] or m[1]) if m else 0


def options(world, p, npc):
    if npc.npc_id != COLLECTOR:
        return []
    mine = {it['id'] for (b, _), it in p.bags.items() if b == 0 and worth(it['id'])}
    return [('Hand in %s: %d Expedition reputation' % (DATA.item(i).name.strip(), worth(i)), lambda i=i: hand_in(world, p, i)) for i in sorted(mine)][:10]


def hand_in(world, p, item_id):
    from .battlefield import give_reputation
    if world.bags.take(p, item_id, 1):
        give_reputation(p, EXPEDITION, worth(item_id))


def setup(world):
    world.listen('login', login)
    if options not in npcs.OPTIONS:
        npcs.OPTIONS.append(options)


@on(21402)
def collect(world, p, pkt):
    key, it = world.bags.by_guid(p, pkt.get('Q', 0x0C))
    t = it and treasure_of().get(it['id'])
    if not t:
        return
    have, n = state(p)['have'], state(p)['have'].get(str(t), 0)
    if t not in limits():
        return text(p, 'This treasure has no place in the collection.')
    if n >= limits()[t]:
        return text(p, 'Treasure at maximum. Unable to add.')
    if world.bags.take_slot(p, key):
        have[str(t)] = n + 1
        p.send(Writer(21407 if n else 21406).u32(t).u32(n + 1).build())


@on(21403)
def identify(world, p, pkt):
    pair = [world.bags.by_guid(p, g) for g in pkt.get('2Q', 0x0C)]
    if not all(it for _, it in pair):
        return
    infos = [DATA.item(it['id']) for _, it in pair]
    spell = next((i for i in (0, 1) if spell_level(infos[i])), None)
    if spell is None or infos[1 - spell].id not in unidentified():
        return
    thing, fail = infos[1 - spell].id, lambda why: (text(p, why), p.send(Writer(21409).u8(0).u32(0).build()))
    if spell_level(infos[spell]) < unidentified()[thing]:
        return fail('Identify Spell level is too low.')
    if p.level < SPELL_LEVEL:
        return fail('You need to be level %d to identify treasures.' % SPELL_LEVEL)
    real, fake = outcomes(thing)
    got = real if real and (not fake or random.random() < GENUINE) else fake
    if not got or not world.bags.fits(p, [(got, 1)]):
        return fail('Your bag is full.')
    for key, _ in pair:
        world.bags.take_slot(p, key, 1, R_COMBINE, quiet=False)
    world.bags.give_new(p, got, 1, R_COMBINE)
    d, today = state(p), time.strftime('%Y-%m-%d')
    if d.get('day') != today:
        d.update(day=today, tries=0)
    d['tries'] += 1
    if d['tries'] <= EXP_TRIES:
        world.events.gain_exp(p, int(stats.exp_to_next(p.level) * EXP_SHARE))
    p.send(Writer(21409).u8(1).u32(got).build())


@on(21404)
def award(world, p, pkt):
    n = pkt.get('H', 0x0C)
    need, item = awards().get(n, (None, 0))
    d = state(p)
    ok = need is not None and n not in d['claimed'] and all(d['have'].get(str(t), 0) >= c for t, c in need.items()) and world.bags.fits(p, [(item, 1)])
    if ok:
        d['claimed'].append(n)
        world.bags.give_new(p, item, 1)
    p.send(Writer(21410).u16(n).u8(1 if ok else 0).build())
