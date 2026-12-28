"""Fate cards ("tarot"): collecting, the deck, fate energy, achievements and the special card skills.

Packets (receiver 0x6782A0, stream 0x649140, senders 0x8448E0 0x8449D0 0x82DB40 0x82DB80 0x831EB0 0x859250 0x82F260):
  24002 S>C u16 card                                        a new card (the client counts it by itself)
  24003 C>S u16 card, u32 slot (FFFFFFFF = any)             put into the deck
  24004 S>C u16 card, u16 energy in use, u8 ok, u8 slot
  24005 C>S u16 card / 24006 S>C u16 card, u8 ok, u16 energy in use          take out
  24007 S>C u16 101, u8 open slots, u16 energy limit, 4 x {u16 n, u16 ids}: owned, deck by slot, [not read], not looked at yet; u16 energy in use
  24008 S>C u8 open slots;  24011 S>C u8 energy limit;  24009 C>S clear the deck
  24012 C>S u32 player / 24013 S>C as 24007, opens the window of somebody else's deck
  24014 C>S u16 card has been looked at
  24016 C>S u8 a, u8 b / 24017 S>C u8 a, u8 b, u16 card now in a, u16 card now in b       swap two slots
  24019 S>C u16 n, n x {u16 achievement, u32 state: 0 open, 1 can be claimed, 2 claimed};  24021 C>S u16 achievement, claim it

TarotCard.slk: 0 id, 2 code that starts with the map id, 3 skills, 4 how to get it, 5 monster, 6 grade, 7 kind, 8 energy, 10 1 bronze 2 silver 3 gold, 11 not obtainable.
TarotSkill.slk: blocks of 15 rows per attribute, ten levels up and five down. TarotAward.slk: bronze cards -> energy limit.
From the client's texts: level 20, 20 energy from the system, limit 220, Ties of Fate four times."""
import random
import re
import time
from functools import cache

from .. import attrs as A
from .. import packets as P
from .. import stats
from ..bags import uses
from ..data import DATA
from ..entities import Monster, Player
from ..handlers import on
from ..skills import BOOK, CLASS_ATTACK
from ..social import text
from ..wire import Writer

LEVEL, BASE_ENERGY, MAX_ENERGY, DECK = 20, 20, 220, 10
BRONZE, SILVER, GOLD = 1, 2, 3
VERSION = 101
KEY_OF_FATES, HEART_OF_FATES, TIES_OF_FATE = 64481, 64482, (64479, 64480)
# Our own values: slots open at the start and the chance of a card per kill. Silver and gold cards came from server
# events (Arethusa's Request, Titan Quests ...) that left no data, so here the same monster gives them now and then.
FIRST_SLOTS = 4
DROP = {BRONZE: .02, SILVER: .004, GOLD: .001}
BOSS_DROP = {BRONZE: .30, SILVER: .06, GOLD: .02}
ORPHAN_DROP = .01                     # any monster of a map for the cards whose own monster has no known place there
CHARM_CHANCE = .5                      # "Right-click for a chance to receive" on the Fatecharms

# (first row, attributes, amount per level, points per level when the text always says 1%)
_UP = ((1, (A.MAX_HP,), 548), (16, (A.MAX_MP,), 548), (31, (A.HP_REGEN,), 2), (46, (A.MP_REGEN,), 2), (61, (A.HIT,), 43), (76, (A.SPEED,), 0),
       (91, (A.DODGE,), 11), (106, (A.STR,), 5), (121, (A.VIT,), 5), (136, (A.DEX,), 5), (151, (A.INT,), 5), (166, (A.SPI,), 5), (181, (A.CRIT,), 0),
       (196, (A.CRIT_HURT_ADD,), 7), (211, (A.HOLY_HIT,), 0), (226, (A.LUCKY_HIT,), 0), (241, (A.ATK_MIN,), 20), (256, (A.ATK_MAX,), 20),
       (271, (A.MAGIC_ATK,), 20), (286, (A.FIRE_ATK,), 17), (301, (A.ICE_ATK,), 17), (316, (A.LIGHT_ATK,), 17), (331, (A.DARK_ATK,), 17),
       (346, (A.PHYS_SUB,), 100), (361, (A.MAGIC_SUB,), 100), (376, (A.FIRE_SUB,), 100), (391, (A.DEF,), 8), (406, (A.MAGIC_DEF,), 8),
       (421, (A.FIRE_DEF,), 100), (436, (A.ICE_DEF,), 100), (451, (A.LIGHT_DEF,), 100), (466, (A.DARK_DEF,), 100), (481, (A.HEAL_ADD,), 100),
       (496, (A.BE_HEALED_ADD,), 100), (511, (A.CRIT_ODDS_SUB,), 0), (526, (A.CRIT_HURT_SUB,), 7), (541, (A.ICE_SUB,), 100),
       (556, (A.LIGHT_SUB,), 100), (571, (A.DARK_SUB,), 100))
MINUTE, HOUR = 60, 3600
# special skills: id -> (cooldown in seconds, share of HP below which it starts or chance when hit / when hitting)
WHEN_LOW = {591: (30 * MINUTE, .2), 592: (30 * MINUTE, .3), 593: (30 * MINUTE, .2), 594: (30, .7), 599: (HOUR, .1), 600: (HOUR, .1), 601: (HOUR, .1),
            603: (HOUR, .1), 604: (HOUR, .1)}
WHEN_HIT = {595: (HOUR, .001), 596: (HOUR, .001), 597: (HOUR, .001), 598: (HOUR, .001), 605: (30 * MINUTE, .001)}
WHEN_HITTING = {602: (10 * MINUTE, .01), 606: (30 * MINUTE, .001)}
SHOW = {591: 21611, 599: 21619, 603: 21620, 606: 5395}                    # one second statuses that only show the name
SELF_STATUS = {592: 6392, 593: 6393, 594: 6394, 602: 6413}
HEIRS = {595: (24106, 6399, A.HP, 50000), 596: (24107, 6400, A.MP, 100000), 597: (24105, 6401, None, 0), 598: (24108, 6403, None, 0)}
# what the status texts say in words that skills.stat_mods does not read
MODS = {6401: {A.MAGIC_ATK: (10, 0), A.FIRE_ATK: (100, 0)}, 6403: {A.PHYS_RES: (0, 70), A.MAGIC_RES: (0, 70)},
        6411: {a: (0, 1000) for a in (A.HIT, A.ATK_MIN, A.ATK_MAX, A.MAGIC_ATK)} | {A.MAX_HP: (0, 3500)},
        6412: {A.DODGE: (0, -3000), A.DEF: (0, -1500), A.MAGIC_DEF: (0, -1500)},
        6413: {a: (0, 10000) for a in (A.FIRE_SUB, A.ICE_SUB, A.LIGHT_SUB, A.DARK_SUB)}}
PHOENIX, TURTLE, FROZEN, SILENCED, VALIANCE, OPPRESSION = 6401, 6403, 6410, 5394, 6411, 6412


class Card:
    def __init__(self, r):
        self.id, self.name, self.how, self.monster = int(r[0]), DATA.text(r[1]), DATA.text(r[4]), DATA.text(r[5]).strip()
        self.map = int(re.match(r'\d*', r[2])[0] or 0)
        self.skills = [int(s) for s in r[3].split(';') if s]
        self.kind, self.energy, self.metal, self.off = int(r[7]), int(r[8]), int(r[10]), int(r[11]) != 0


@cache
def cards():
    return {c.id: c for c in map(Card, DATA.rows('TarotCard')) if c.id > 100}


@cache
def by_monster():
    """monster name in lower case -> cards that its death can give"""
    out = {}
    for c in cards().values():
        if not c.off and c.monster:
            out.setdefault(c.monster.lower(), []).append(c)
    return out


def plain_name(name):
    """'Desert Vampire Bat - LV9' -> 'desert vampire bat'"""
    return re.sub(r'\s*-?\s*LV ?\d+$', '', name.strip()).strip().lower()


@cache
def orphans(map_id):
    """Cards of a map whose monster does not stand there: bosses that only scripts called and names that were translated twice."""
    here = {plain_name(DATA.monsters[m].name) for m, _, _ in DATA.monster_points.get(map_id, ()) if m in DATA.monsters}
    return [c for c in cards().values() if c.map == map_id and not c.off and c.monster.lower() not in here]


@cache
def starters():
    return [c.id for c in cards().values() if c.how.startswith('Automatically acquired at LV20')]


@cache
def effects():
    """skill row -> [(attribute, percent, flat)]"""
    out = {}
    for first, ids, step in _UP:
        for i in range(15):
            n = i + 1 if i < 10 else 9 - i                     # +1..+10, then -1..-5
            sign = 1 if n > 0 else -1
            if step > 0:
                mod = (0, n * step)
            elif step < 0 or ids[0] == A.SPEED:                 # "Fire Resistance by 2%"; speed and chances say 1% on every level
                mod = (n if step else sign, 0)
            else:
                mod = (0, sign)
            out[first + i] = [(a, *mod) for a in ids]
    return out


@cache
def achievements():
    """id -> (cards needed or None, item, count)"""
    return {int(r[0]): ([int(c) for c in DATA.text(r[3]).split(';') if c and c != '0'], int(r[4]), int(r[5])) for r in DATA.rows('TarotAchievement')}


# achievements 1-12 count cards: (metal or None for any, how many)
COUNTED = {1: (BRONZE, 1), 2: (BRONZE, 10), 3: (BRONZE, 100), 4: (BRONZE, 500), 5: (SILVER, 1), 6: (SILVER, 10), 7: (SILVER, 100), 8: (GOLD, 1),
           9: (GOLD, 10), 10: (None, 100), 11: (None, 500), 12: (None, 1000)}


def state(p):
    return p.vars.setdefault('tarot', {'cards': [], 'new': [], 'deck': [0] * DECK, 'slots': FIRST_SLOTS, 'extra': 0, 'ties': 0, 'claimed': []})


def count(s, metal=None):
    return sum(1 for c in s['cards'] if metal is None or cards()[c].metal == metal)


def limit(s):
    n = count(s, BRONZE)
    award = max((int(r[5]) for r in DATA.rows('TarotAward') if int(r[1]) <= n), default=0)
    return min(MAX_ENERGY, BASE_ENERGY + award + s['extra'])


def in_use(s):
    return sum(cards()[c].energy for c in s['deck'] if c)


def deck_packet(op, s):
    w = Writer(op).u16(VERSION).u8(s['slots']).u16(limit(s))
    for ids in (s['cards'], s['deck'], (), s['new']):
        w.u16(len(ids)).put('%dH' % len(ids), *ids)
    return w.u16(in_use(s)).build()


def achieved(s, i):
    need = achievements()[i][0]
    if i in COUNTED:
        metal, n = COUNTED[i]
        return count(s, metal) >= n
    return bool(need) and set(need) <= set(s['cards'])


def achievement_packet(s):
    w = Writer(24019).u16(len(achievements()))
    for i in achievements():
        w.u16(i).u32(2 if i in s['claimed'] else 1 if achieved(s, i) else 0)
    return w.build()


def show(p):
    s = state(p)
    p.send(deck_packet(24007, s))
    p.send(achievement_packet(s))


def gain(world, p, card_id):
    """A new card; the client counts it and shows the picture. False when it is already in the collection."""
    s = state(p)
    if card_id not in cards() or card_id in s['cards'] or p.level < LEVEL:
        return False
    before = limit(s)
    s['cards'].append(card_id)
    s['new'].append(card_id)
    p.send(Writer(24002).u16(card_id).build())
    if limit(s) != before:
        p.send(Writer(24011).u8(limit(s)).build())
    p.send(achievement_packet(s))
    return True


def changed(world, p):
    world.combat.changed(p)


def bonuses(p):
    s = p.vars.get('tarot')
    return [m for c in s['deck'] if c for k in cards()[c].skills for m in effects().get(k, ())] if s else []


# -- the deck
@on(24003)
def put_in(world, p, pkt):
    card, slot = pkt.get('Hi', 0x0C)
    s = state(p)
    if card not in s['cards'] or card in s['deck']:
        return
    if slot < 0:
        slot = next((i for i in range(s['slots']) if not s['deck'][i]), -1)
    old = s['deck'][slot] if 0 <= slot < s['slots'] else 0
    free = limit(s) - in_use(s) + (cards()[old].energy if old else 0)
    ok = 0 <= slot < s['slots'] and cards()[card].energy <= free
    if ok:
        same = [c for i, c in enumerate(s['deck']) if c and i != slot and cards()[c].monster == cards()[card].monster]
        if same:                                                  # bronze, silver and gold of one picture do not add up
            ok = False
            text(p, 'A card of this kind is already in your deck.')
    elif 0 <= slot < s['slots']:
        text(p, 'Not enough Fate Energy.')
    if ok:
        s['deck'][slot] = card
    p.send(Writer(24004).u16(card).u16(in_use(s)).u8(ok).u8(max(0, slot)).build())
    if ok:
        changed(world, p)


def remove(p, s, card):
    s['deck'][s['deck'].index(card)] = 0
    p.send(Writer(24006).u16(card).u8(1).u16(in_use(s)).build())


@on(24005)
def take_out(world, p, pkt):
    card, s = pkt.get('H', 0x0C), state(p)
    if card and card in s['deck']:
        remove(p, s, card)
        changed(world, p)


@on(24009)
def clear(world, p, pkt):
    s = state(p)
    for card in [c for c in s['deck'] if c]:
        remove(p, s, card)
    changed(world, p)


@on(24016)
def swap(world, p, pkt):
    a, b = pkt.get('BB', 0x0C)
    s = state(p)
    if a < s['slots'] and b < s['slots']:
        d = s['deck']
        d[a], d[b] = d[b], d[a]
        p.send(Writer(24017).u8(a).u8(b).u16(d[a]).u16(d[b]).build())


@on(24014)
def looked_at(world, p, pkt):
    s = state(p)
    card = pkt.get('H', 0x0C)
    if card in s['new']:
        s['new'].remove(card)


@on(24012)
def see_deck(world, p, pkt):
    q = world.players.get(pkt.get('I', 0x0C))
    if q:
        p.send(deck_packet(24013, state(q)))


@on(24021)
def claim(world, p, pkt):
    i, s = pkt.get('H', 0x0C), state(p)
    if i not in achievements() or i in s['claimed'] or not achieved(s, i):
        return
    _, item, n = achievements()[i]
    if world.bags.give_new(p, item, n):
        s['claimed'].append(i)
    p.send(achievement_packet(s))


@uses
def use_item(world, p, it, info, target):
    return open_item(world, p, info) and bool(world.bags.take_slot(p, world.bags.by_guid(p, it['guid'])[0]))


def open_item(world, p, info):
    """Key of Fates, Heart of Fates, Ties of Fate, "X Fate Card (Silver)" and the Fatecharms."""
    s = state(p)
    if info.id == KEY_OF_FATES:
        if s['slots'] >= DECK:
            text(p, 'All card slots are open.')
            return False
        s['slots'] += 1
        p.send(Writer(24008).u8(s['slots']).build())
        return True
    if info.id == HEART_OF_FATES or info.id in TIES_OF_FATE:
        if limit(s) >= (200 if info.id in TIES_OF_FATE else MAX_ENERGY) or info.id in TIES_OF_FATE and s['ties'] >= 4:
            text(p, 'Your Fate Energy cannot be raised further with this.')
            return False
        s['extra'] += 10 if info.id == HEART_OF_FATES else 5
        s['ties'] += info.id in TIES_OF_FATE
        p.send(Writer(24011).u8(limit(s)).build())
        return True
    if info.id in (54074, 54108):                             # 6 Milla / Silver Misha Fatecharms -> Silver Card
        cid = 12516 if info.id == 54074 else 12517
        if p.level < LEVEL or cid in s['cards']:
            text(p, 'You already have this card.' if cid in s['cards'] else 'Fate Cards are available from level %d.' % LEVEL)
            return False
        if world.bags.count(p, info.id) < 6:
            text(p, 'You need 6 Fatecharms to combine this card.')
            return False
        world.bags.take(p, info.id, 5)
        return gain(world, p, cid)
    if info.id in (54054, 54079, 54080, 54081, 54084, 54070, 54087, 54101):
        if p.level < LEVEL:
            text(p, 'Fate Cards are available from level %d.' % LEVEL)
            return False
        if info.id == 54101:
            pool = [c.id for c in cards().values() if 12501 <= c.id <= 12512 and c.id not in s['cards']]
            fallback = 0
        elif info.id == 54087:
            pool = [c.id for c in cards().values() if not c.off and c.metal in (SILVER, GOLD) and 'lord' in c.name.lower() and c.id not in s['cards']]
            fallback = 59951                                  # LV4 Odin's Star Seal
        elif info.id == 54070:
            pool = [c.id for c in cards().values() if not c.off and c.metal in (SILVER, GOLD) and c.id not in s['cards']]
            fallback = 54089                                  # Titan's Blood
        else:
            pool = [c.id for c in cards().values() if not c.off and c.metal in (BRONZE, SILVER) and c.id not in s['cards']]
            fallback = 54088                                  # Arethusa's Tear
        if pool and random.random() < CHARM_CHANCE:
            return gain(world, p, random.choice(pool))
        if fallback:
            world.bags.give_new(p, fallback, 1)
        else:
            text(p, 'The Fatecharm crumbles to dust.')
        return True
    m = re.match(r'(.+) Fate Card(?: \((Silver|Gold|Bronze)\))?$', info.name.strip())
    if m:
        metal = m[2] or next((x for x in ('Silver', 'Gold') if 'A %s ' % x in info.desc), 'Bronze')      # both Misha cards have the same name
        card, sure = find(m[1], metal), True
    else:
        flat_desc = ' '.join(re.sub(r'<#\w+=', '', info.desc or '').replace('\\n', ' ').split())
        m = 'Fatecharm' in info.name and re.search(r'receive (?:an?|n)? ?([^()]+?) ?\((Silver|Gold|Bronze)\)', flat_desc)
        card, sure = (find(m[1], m[2]), False) if m else (None, True)
    if not m or not card:
        return False
    if p.level < LEVEL or card.id in s['cards']:
        text(p, 'You already have this card.' if card.id in s['cards'] else 'Fate Cards are available from level %d.' % LEVEL)
        return False
    if not sure and random.random() > CHARM_CHANCE:
        text(p, 'The Fatecharm crumbles to dust.')
        return True
    return gain(world, p, card.id)


def find(monster, metal):
    metal = {'Bronze': BRONZE, 'Silver': SILVER, 'Gold': GOLD}[metal]
    monster = monster.strip().lower().lstrip('n') if monster.startswith('nA') else monster.strip().lower()
    return next((c for c in cards().values() if c.monster.lower() == monster and c.metal == metal), None)


# -- where cards come from
def killed(world, p, mo):
    heir = getattr(mo, 'heir_of', None)
    if heir and heir[0] is p:
        inherit(world, p, heir[1])
        for m in list(mo.map.monsters.values()):
            if m is not mo and getattr(m, 'heir_of', (None,))[0] is p:
                mo.map.remove(m)
    if p.level < LEVEL or mo.summoned:
        return
    odds = BOSS_DROP if mo.row.kind == 'boss' or mo.row.rank >= 5 else DROP
    for c in by_monster().get(plain_name(mo.name), ()):
        if c.metal == GOLD and 'Exalted lands' in c.how and not p.field_level:
            continue
        if (not c.map or c.map == mo.map.id or odds is BOSS_DROP) and random.random() < odds[c.metal]:
            gain(world, p, c.id)
    lost = orphans(mo.map.id)
    if lost and random.random() < ORPHAN_DROP:
        c = random.choice(lost)
        if random.random() < DROP[c.metal] / DROP[BRONZE]:
            gain(world, p, c.id)


def begin(world, p):
    if p.level >= LEVEL:
        s = state(p)
        for c in starters():
            if c not in s['cards']:
                s['cards'].append(c)
                s['new'].append(c)
        show(p)


# -- special card skills
def ready(p, skill, cooldown):
    now = time.monotonic()
    p.card_ready = getattr(p, 'card_ready', {})
    if now < p.card_ready.get(skill, 0):
        return False
    p.card_ready[skill] = now + cooldown
    return True


def special(p):
    s = p.vars.get('tarot')
    return [k for c in s['deck'] if c for k in cards()[c].skills if k > 590] if s else ()


def blow(world, a, b, damage):
    if isinstance(b, Player) and not b.dead and b.hp > 0:
        for k in special(b):
            if k in WHEN_LOW and b.hp < b.max_hp * WHEN_LOW[k][1] and ready(b, k, WHEN_LOW[k][0]):
                start(world, b, k, a)
            elif k in WHEN_HIT and random.random() < WHEN_HIT[k][1] and ready(b, k, WHEN_HIT[k][0]):
                start(world, b, k, a)
    if isinstance(a, Player) and not a.dead:
        for k in special(a):
            if k in WHEN_HITTING and random.random() < WHEN_HITTING[k][1] and ready(a, k, WHEN_HITTING[k][0]):
                start(world, a, k, b)


def near(world, p, radius, foes):
    c = world.combat
    if foes:
        return [e for e in [*p.map.monsters.values(), *p.map.players.values(), *p.map.pets.values()] if not e.dead and e.hp > 0 and c.hostile(p, e) and p.distance(e) <= radius]
    mates = p.team.members if p.team else [p]
    return [q for q in p.map.players.values() if q in mates and not q.dead and p.distance(q) <= radius]


def heal(p, amount, attr=A.HP):
    p.attrs[attr] = min(p.max_hp if attr == A.HP else p.max_mp, p.attrs.get(attr, 0) + amount)
    p.map.broadcast(p, P.attributes(p.eid, {attr: p.attrs[attr]}))


def status(world, e, p, sid):
    world.combat.add_status(e, p, BOOK.status(sid, 1))
    if sid in MODS and sid in e.buffs:
        e.buffs[sid].mods = MODS[sid]
        world.combat.changed(e)


def start(world, p, k, other):
    c = world.combat
    if k in SHOW:
        c.add_status(p, p, BOOK.status(SHOW[k], 1), 1000)
    if k in SELF_STATUS:
        status(world, p, p, SELF_STATUS[k])
    elif k == 591:
        heal(p, 30000)
    elif k == 599:
        for q in near(world, p, 10, False):
            heal(q, 20000)
    elif k == 600:
        for q in near(world, p, 12, False):
            status(world, q, p, VALIANCE)
    elif k == 601:
        for e in near(world, p, 12, True):
            status(world, e, p, OPPRESSION)
    elif k == 603:
        for e in near(world, p, 15, True):
            hurt(world, p, e, int((c.stat(p, A.MAGIC_ATK) + c.stat(p, A.ATK_MAX)) * 3 + c.stat(p, A.FIRE_ATK)))
    elif k == 604:
        for e in near(world, p, 15, True):
            c.add_status(e, p, BOOK.status(FROZEN, 1))
    elif k == 605:
        for e in near(world, p, 5, True):
            c.add_status(e, p, BOOK.status(SILENCED, 1))
    elif k == 606:
        for _ in range(3):
            if not other.dead and other.map is p.map:
                c.resolve(p, other, BOOK.get(CLASS_ATTACK[p.profession], 1), None, None, 2)
    elif k in HEIRS:
        for m in p.map.spawn_group(DATA.monsters[HEIRS[k][0]], p.x, p.y, 4):
            m.summoned, m.aggressive, m.heir_of = True, False, (p, k)


def hurt(world, p, e, damage):
    from ..combat import status_packet
    e.hp = max(world.combat.floor(p, e), e.hp - damage)
    e.map.broadcast(e, status_packet(e, p.eid, SHOW[603], 1, 3, damage))
    world.combat.provoke(p, e, damage)
    if e.hp <= 0:
        world.combat.kill(p, e)


def inherit(world, p, k):
    _, sid, attr, amount = HEIRS[k]
    status(world, p, p, sid)
    if attr:
        heal(p, amount, attr)


def tick(world, now):
    """The turtle's strength ends with the first step, the phoenix leaves with a bang."""
    for p in list(world.players.values()):
        if TURTLE in p.buffs and p.moving:
            world.combat.remove_status(p, TURTLE)
        had, has = getattr(p, 'phoenix', False), PHOENIX in p.buffs
        if had and not has and not p.dead and p.map:
            for e in near(world, p, 10, True):
                world.combat.add_status(e, p, BOOK.status(FROZEN, 1))
        p.phoenix = has


def setup(world):
    world.listen('login', lambda p: begin(world, p))
    world.listen('level', lambda p: p.level >= LEVEL and not set(starters()) <= set(state(p)['cards']) and begin(world, p))
    world.listen('kill', lambda p, mo: killed(world, p, mo) if isinstance(mo, Monster) else None)
    world.listen('blow', lambda a, b, d: blow(world, a, b, d))
    world.listen('tick', lambda now: tick(world, now))


stats.SOURCES.append(bonuses)

from ..chat import command_  # noqa: E402


@command_('card', 'card ID | all   (fate cards)')
def _card(world, p, args, say):
    ids = [c.id for c in cards().values() if not c.off] if args[0] == 'all' else [int(args[0])]
    if len(ids) > 1:
        s = state(p)
        s['cards'] += [i for i in ids if i not in s['cards']]
        show(p)
    elif not gain(world, p, ids[0]):
        say('You need level %d, or the card is there already.' % LEVEL)
