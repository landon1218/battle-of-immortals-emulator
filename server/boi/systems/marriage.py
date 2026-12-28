"""Marriage: proposal, simple and luxury wedding, booking the garden, divorce, couple levels and couple skills.

Layouts from the client (senders 0x602450-0x612750, receiver 0x634200), see docs/systems/social_extras.md. The priests' menu
comes from NPCMarry.slk: function 48 reserve, 49 marry, 50 divorce, 51 enter. Conditions are the ones the NPCs name (texts
862, 864, 873): two people in one party, 10,000 friendship, level 50, a Seed of Love; the garden needs its Book, within
the next three days, one wedding at a time. MarriageExp.slk gives days and minutes per level and the couple skills."""
import datetime
import random
import time
from functools import cache

from .. import attrs as A
from .. import npcs
from .. import packets as P
from .. import stats
from ..bags import uses
from ..combat import ACTIONS
from ..data import DATA
from ..handlers import on
from ..social import NAME, SPOUSE, announce_title, grant_title, near, text
from ..training import set_skill
from ..wire import Writer

RESERVE, MARRY, DIVORCE, ENTER = 48, 49, 50, 51                    # NPC functions
KINDS = {1: RESERVE, 2: MARRY, 3: ENTER, 4: DIVORCE, 5: DIVORCE}   # column 1 of NPCMarry.slk
SEED, BOOK_ITEM, JOY_CHIP = 52100, 52010, 52015
MIN_AMITY, MIN_LEVEL = 10000, 50
MUTUAL_COST, FORCED_COST = 100000, 200000                          # named by the client's questions
GARDEN, GARDEN_DOOR = 208, (166.0, 190.0)                          # Garden of Gentleness
PRIEST_SIMPLE = 1975
PLACES = {1971: 1, 1972: 2}                                        # NPC -> place shown in the booking lists
DAYS, DAY = 3, 86400
WEDDING_TIME = 3600                # how long the garden belongs to a couple; our own value
BALLOONS, BALLOON_CHANCE = 12, .5  # balloons at a luxury wedding, chance of Joy Chips in one; our own values
COUPLE_TITLE = 65
NEED_PASSWORD, PASSWORD_CHANGED = 6, 13                            # codes of 10542 and 10551
YES_WEDDING, YES_DIVORCE = 7, 9
REVIVE, TELEPORT, HEALTH, EXP_BONUS = 8492, 8493, 8494, 8495       # couple skills
HEALTH_BONUS, EXP_PERCENT = 3000, 5                                # their tooltips
FEAST = {52001 + i: 52040 + i for i in range(9)} | {52011: 52030}  # order -> table that appears; both carry the same names
FOOD = {52040 + i: 6801 + i for i in range(9)} | {52030: 6811}     # table -> what a guest takes from it
HELPINGS = 6                       # guests one order feeds; our own value
FIREWORKS = {52012, 52013, 52016, 52017, 52018, 52019, 52020}


@cache
def levels():
    """level -> (days of marriage, minutes together to the next one, couple skill)"""
    return {int(r[0]): (int(r[1]), int(r[2]), int(r[5])) for r in DATA.rows('MarriageExp') if int(r[0]) > 0}


@cache
def lines():
    """NPC -> [kind] in the order of the table; the menu shows them in this order"""
    out = {}
    for r in DATA.rows('NPCMarry'):
        out.setdefault(int(r[0]), []).append(int(r[1]))
    return out


def grade(points, column):
    """(level, points towards the next one)"""
    lvl = 1
    while lvl < max(levels()) and points >= levels()[lvl][column] > 0:
        points -= levels()[lvl][column]
        lvl += 1
    return lvl, points


class Marriages:
    """couples: [{'a', 'b', 'since', 'bliss' minutes}]; bookings: [{'place', 'start', 'end', 'a', 'b', 'password'}]"""

    def __init__(self, world):
        self.world, self.next_minute = world, time.monotonic() + 60
        d = world.db.load('marriage', {})
        self.couples, self.bookings = d.get('couples', []), d.get('bookings', [])
        self.of = {rid: c for c in self.couples for rid in (c['a'], c['b'])}
        self.asked = {}                # who was asked -> (who asked, what, seed or None)
        self.balloons_for = None

    def save(self):
        self.world.db.store('marriage', {'couples': self.couples, 'bookings': self.bookings})

    def spouse(self, rid):
        c = self.of.get(rid)
        return c and (c['b'] if c['a'] == rid else c['a'])

    def relations(self, rid):
        s = self.spouse(rid)
        return {s: SPOUSE} if s else {}

    def name(self, rid):
        c = self.world.friends.card(rid)
        return c[0] if c else ''

    def title(self, p):
        """Text under a character that wears the couple title."""
        s = self.spouse(p.eid)
        return '%s\'s %s' % (self.name(s), 'Wife' if p.sex else 'Husband') if s else ''

    # -- levels
    def skills(self, p, quiet=False):
        """Couple skills follow the bliss level."""
        c = self.of.get(p.eid)
        lvl = grade(c['bliss'], 1)[0] if c else 0
        for n, (_, _, sid) in levels().items():
            if sid and (n <= lvl) != (sid in p.skills):
                if n <= lvl:
                    set_skill(self.world, p, sid, 1)
                else:
                    del p.skills[sid]
                    p.send(Writer(11016).u8(2).u8(0).u16(sid).u16(1).u32(0).u32(0).build())
                    self.world.combat.changed(p)

    def tick(self, now):
        if now < self.next_minute:
            return
        self.next_minute = now + 60
        together = False
        for c in self.couples:
            a, b = self.world.players.get(c['a']), self.world.players.get(c['b'])
            if a and b and a.team and a.team is b.team:
                before = grade(c['bliss'], 1)[0]
                c['bliss'] += 1
                together = True
                if grade(c['bliss'], 1)[0] != before:
                    self.skills(a), self.skills(b)
        if together:
            self.save()
        old = [b for b in self.bookings if b['end'] < time.time()]
        if old:
            self.bookings = [b for b in self.bookings if b not in old]
            self.save()

    # -- weddings
    def current(self, place=2):
        now = time.time()
        return next((b for b in self.bookings if b['place'] == place and b['start'] <= now < b['end']), None)

    def partner(self, p):
        """The other one of a party of two, beside p."""
        return next((q for q in p.team.members if q is not p), None) if p.team and len(p.team.members) == 2 else None

    def refusal(self, p, q, npc):
        """Why these two cannot marry now, or None."""
        if not q or not near(p, q, 20):
            return 'You and your partner must be here in a party of two.'
        if self.spouse(p.eid) or self.spouse(q.eid):
            return 'One of you is already married.'
        if min(p.level, q.level) < MIN_LEVEL:
            return 'You both need to be LV%d or higher to get married.' % MIN_LEVEL
        if self.world.friends.amity(p.eid, q.eid) < MIN_AMITY:
            return 'You need at least 10,000 Friendship with your partner.'
        if npc.npc_id != PRIEST_SIMPLE:
            b = self.current()
            if not b or p.eid not in (b['a'], b['b']) or q.eid not in (b['a'], b['b']):
                return 'I can only hold a wedding ceremony for the couple booked.'
        if not self.world.bags.count(p, SEED) and not self.world.bags.count(q, SEED):
            return 'You need a Seed of Love to get married.'
        return None

    def wed(self, p, q, npc):
        why = self.refusal(p, q, npc)
        if why:
            return text(p, why), text(q, why)
        self.world.bags.take(p if self.world.bags.count(p, SEED) else q, SEED, 1)
        c = {'a': p.eid, 'b': q.eid, 'since': int(time.time()), 'bliss': 0}
        self.couples.append(c)
        self.of[p.eid] = self.of[q.eid] = c
        self.save()
        for x, y in ((p, q), (q, p)):
            grant_title(self.world, x, COUPLE_TITLE)
            self.world.friends.show(x, y.eid)
            self.skills(x)
            announce_title(self.world, x)
        from ..chat import announce
        announce(self.world, 'Congratulations to %s and %s on their wedding!' % (p.name, q.name))
        self.send_info(p), self.send_info(q)

    def part(self, p):
        """End the marriage of p, whoever else is online. "All couple skills and values will be cleared." """
        c = self.of.pop(p.eid)
        other = c['b'] if c['a'] == p.eid else c['a']
        self.of.pop(other, None)
        self.couples.remove(c)
        self.save()
        for rid in (p.eid, other):
            x = self.world.players.get(rid)
            if x:
                self.clear(x)
                self.world.friends.changed(x, other if rid == p.eid else p.eid, SPOUSE)

    def clear(self, x):
        self.skills(x)
        x.titles.discard(COUPLE_TITLE)
        if x.title == COUPLE_TITLE:
            x.title = 0
            announce_title(self.world, x)

    def send_info(self, p):
        """10555: marriage window"""
        c = self.of.get(p.eid)
        if not c:
            return
        s = self.spouse(p.eid)
        (ml, mx), (bl, bx) = grade((time.time() - c['since']) // DAY, 0), grade(c['bliss'], 1)
        p.send(Writer(10555).string(self.name(s)).u64(c['since']).u8(ml).u32(int(mx)).u8(bl).u32(bx).u32(self.world.friends.amity(p.eid, s)).build())

    # -- booking
    def send_bookings(self, p, place):
        rows = sorted((b for b in self.bookings if b['place'] == place and b['end'] > time.time()), key=lambda b: b['start'])
        w = Writer(10549).u64(int(time.time())).u16(len(rows)).u8(place)
        for b in rows:
            w.raw(self.booking(b))
        p.send(w.build())

    def booking(self, b):
        """start, end, names of the couple"""
        return Writer(0).u64(b['start']).u64(b['end']).string(self.name(b['a'])).u32(b['a']).u32(b['b']).string(self.name(b['b'])).build()[12:]

    def send_mine(self, p):
        rows = [b for b in self.bookings if p.eid in (b['a'], b['b']) and b['end'] > time.time()]
        w = Writer(10553).u8(len(rows))
        for b in rows:
            w.u8(b['place']).raw(self.booking(b))
        p.send(w.build())

    def free_times(self, place):
        """Gaps of at least one wedding from now to the end of the third day."""
        now = int(time.time())
        t = now // 300 * 300 + 300
        last = int((datetime.datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0) + datetime.timedelta(days=DAYS)).timestamp()) - 1
        out = []
        for b in sorted((b for b in self.bookings if b['place'] == place), key=lambda b: b['start']) + [{'start': last, 'end': last}]:
            if b['start'] - t >= WEDDING_TIME:
                out.append((t, b['start']))
            t = max(t, b['end'])
        return out

    def book(self, p, place, start, password):
        q = self.partner(p)
        if not q or not near(p, q, 20):
            return 'You and your partner must be here in a party of two.'
        if self.world.friends.amity(p.eid, q.eid) < MIN_AMITY:
            return 'You need at least 10,000 Friendship with your partner.'
        if not any(a <= start and start + WEDDING_TIME <= b for a, b in self.free_times(place)):
            return 'The date you chose is taken or has expired.'
        day = datetime.date.fromtimestamp(start)
        if any({p.eid, q.eid} & {b['a'], b['b']} and datetime.date.fromtimestamp(b['start']) == day for b in self.bookings):
            return 'The garden can only be reserved once per day.'
        if not self.world.bags.take(p, BOOK_ITEM, 1):
            return 'You need a Garden of Gentleness Book.'
        self.bookings.append({'place': place, 'start': start, 'end': start + WEDDING_TIME, 'a': p.eid, 'b': q.eid, 'password': password})
        self.save()
        return None

    def enter(self, p, place, password):
        b = self.current(place)
        if not b:
            return text(p, 'There is no wedding right now.')
        if b['password'] and p.eid not in (b['a'], b['b']) and password != b['password']:
            if password:
                text(p, 'Incorrect password.')
            return p.send(Writer(10542).u8(NEED_PASSWORD).build())
        p.send(Writer(10542).u8(0).build())
        self.world.teleport(p, GARDEN, *GARDEN_DOOR)
        if self.balloons_for is not b:                 # "A lot of food and balloons will appear in the wedding ground."
            self.balloons_for = b
            m = self.world.map(GARDEN)
            for i in range(BALLOONS):
                for mo in m.spawn_group(DATA.monsters[52005 + i % 6], GARDEN_DOOR[0] + random.uniform(-15, 15), 145 + random.uniform(-15, 25), 1):
                    mo.summoned = True

    def killed(self, p, mo):
        food = FOOD.get(getattr(mo, 'monster_id', 0))
        if food:
            self.world.bags.give_new(p, food, 1, 6)
        elif 52005 <= getattr(mo, 'monster_id', 0) <= 52010 and random.random() < BALLOON_CHANCE:
            self.world.bags.give_new(p, JOY_CHIP, 1, 6)
        s = self.spouse(p.eid)
        q = s and self.world.players.get(s)
        if q and EXP_BONUS in p.skills and p.team and p.team is q.team and near(p, q, 60):
            self.world.events.gain_exp(p, (mo.row.exp or stats.mob_exp(mo.level)) * EXP_PERCENT / 100)


def setup(world):
    m = world.marriages = Marriages(world)
    world.friends.extra.append(m.relations)
    world.listen('tick', m.tick)
    world.listen('kill', m.killed)

    def login(p):
        if COUPLE_TITLE in p.titles and not m.spouse(p.eid) or any(s in p.skills for s in (REVIVE, TELEPORT, HEALTH, EXP_BONUS)):
            if not m.spouse(p.eid):
                m.clear(p)                             # divorced while away
        elif m.spouse(p.eid):
            grant_title(world, p, COUPLE_TITLE)
        m.skills(p)
    world.listen('login', login)
    world.friends.titles[COUPLE_TITLE] = m.title


stats.SOURCES.append(lambda p: [(A.MAX_HP, 0, HEALTH_BONUS)] if HEALTH in p.skills else [])
npcs.EXTRA_FUNCTIONS.append(lambda npc: list(dict.fromkeys(KINDS[k] for k in lines().get(npc.npc_id, ()))))


def priest(p, eid, kind):
    """The NPC in reach when its menu has such a line."""
    npc = npcs.npc_at(p, eid)
    return npc if npc and any(KINDS[k] == kind for k in lines().get(npc.npc_id, ())) else None


# ------------------------------------------------------------------ requests
@on(10548)
def bookings(world, p, pkt):
    npc = priest(p, pkt.get('I', 0x0D), RESERVE)
    if npc:
        world.marriages.send_bookings(p, PLACES[npc.npc_id])


@on(10535)
def free_times(world, p, pkt):
    npc = priest(p, pkt.get('I', 0x0D), RESERVE)
    if npc:
        send_free(world, p, PLACES[npc.npc_id])


def send_free(world, p, place):
    rows = world.marriages.free_times(place)
    w = Writer(10536).u64(int(time.time())).u16(len(rows))
    for a, b in rows:
        w.u64(a).u64(b)
    p.send(w.build())


@on(10539)
def reserve(world, p, pkt):
    npc = priest(p, pkt.get('I', 0x1B), RESERVE)
    if not npc:
        return
    place = PLACES[npc.npc_id]
    why = world.marriages.book(p, place, pkt.get('Q', 0x13), pkt.cstr(0x0D, 6))
    p.send(Writer(10540).u8(1 if why else 0).build())
    text(p, why or 'The Garden of Gentleness is reserved for you.')
    world.marriages.send_bookings(p, place)
    send_free(world, p, place)


@on(10541)
def enter(world, p, pkt):
    npc = priest(p, pkt.get('I', 0x13), ENTER)
    if npc:
        world.marriages.enter(p, PLACES[npc.npc_id], pkt.cstr(0x0C, 6))


@on(10537)
def marry(world, p, pkt):
    npc = priest(p, pkt.get('I', 0x0D), MARRY)
    if not npc:
        return
    m = world.marriages
    q = m.partner(p)
    why = m.refusal(p, q, npc)
    if why:
        return text(p, why)
    m.asked[q.eid] = (p.eid, 'wedding', npc)
    q.send(Writer(10543).u8(1).build())


@on(10544)
def wedding_answer(world, p, pkt):
    """u8 7 yes / 8 no, u8 the byte of 10543"""
    asked = world.marriages.asked.pop(p.eid, None)
    q = asked and asked[1] == 'wedding' and world.players.get(asked[0])
    if not q:
        return
    if pkt.get('B', 0x0C) != YES_WEDDING:
        return text(q, '%s refused.' % p.name)
    world.marriages.wed(q, p, asked[2])


@on(10545)
def divorce(world, p, pkt):
    """u32 npc, u8 line + 1. The first divorce line of the menu is the mutual one."""
    eid, line = pkt.get('IB', 0x0C)
    npc = priest(p, eid, DIVORCE)
    m = world.marriages
    if not npc:
        return
    s = m.spouse(p.eid)
    if not s:
        return text(p, 'You are not married.')
    offered = [k for k in world.shops.functions(npc)]
    mutual = line <= len(world.quests.offers(p, npc.npc_id)) + offered.index(DIVORCE) + 1
    cost = MUTUAL_COST if mutual else FORCED_COST
    if p.attrs.get(A.COINS, 0) < cost:
        return text(p, 'You do not have enough coins.')
    if mutual:
        q = world.players.get(s)
        if not q or q is not m.partner(p) or not near(p, q, 20):
            return text(p, 'You and your partner must be here in a party of two.')
        m.asked[q.eid] = (p.eid, 'divorce', None)
        return q.send(Writer(10546).u8(1).build())
    world.events.add(p, A.COINS, -cost)
    m.part(p)
    text(p, 'You are divorced.')


@on(10547)
def divorce_answer(world, p, pkt):
    asked = world.marriages.asked.pop(p.eid, None)
    q = asked and asked[1] == 'divorce' and world.players.get(asked[0])
    if not q or world.marriages.spouse(p.eid) != q.eid:
        return
    if pkt.get('B', 0x0C) != YES_DIVORCE:
        return text(q, '%s refused.' % p.name)
    if not world.events.add(q, A.COINS, -MUTUAL_COST):
        return text(q, 'You do not have enough coins.')
    world.marriages.part(p)
    text(p, 'You are divorced.'), text(q, 'You are divorced.')


@on(10552)
def my_bookings(world, p, pkt):
    world.marriages.send_mine(p)


@on(10550)
def change_password(world, p, pkt):
    """u32 npc, u8 line, u64 start of the booking, char[6] new password"""
    start = pkt.get('Q', 0x11)
    b = next((b for b in world.marriages.bookings if b['start'] == start and p.eid in (b['a'], b['b'])), None)
    if b:
        b['password'] = pkt.cstr(0x19, 6)
        world.marriages.save()
        p.send(Writer(10551).u8(PASSWORD_CHANGED).build())


@on(10554)
def marriage_window(world, p, pkt):
    world.marriages.send_info(p)


# ------------------------------------------------------------------ couple skills
def partner_of(world, p):
    s = world.marriages.spouse(p.eid)
    return s and world.players.get(s)


def eye_contact(world, p, go):
    """8493: teleports to the spouse, 30 minutes cooldown"""
    q, now = partner_of(world, p), time.monotonic()
    if TELEPORT not in p.skills or not q or now < p.cooldowns.get(TELEPORT, 0) or getattr(q.map, 'game', None) is not None:
        return False
    if go:
        p.cooldowns[TELEPORT] = now + 1800
        world.teleport(p, q.map_id, q.x, q.y)
    return True


def heartbeat(world, p, go):
    """8492: revives the spouse within 15 metres, once a day"""
    q, now = partner_of(world, p), time.monotonic()
    if REVIVE not in p.skills or not q or not q.dead or now < p.cooldowns.get(REVIVE, 0) or not near(p, q, 15):
        return False
    if go:
        p.cooldowns[REVIVE] = now + 86400
        world.combat.revive(q, q.x, q.y)
        q.send(Writer(18604).build())
    return True


ACTIONS[TELEPORT], ACTIONS[REVIVE] = eye_contact, heartbeat


@uses
def feast(world, p, it, info, target):
    """Orders and fireworks: "Can only be used in Garden of Gentleness during a wedding." """
    if info.id not in FEAST and info.id not in FIREWORKS:
        return False
    if p.map_id != GARDEN or not world.marriages.current():
        text(p, 'Can only be used in Garden of Gentleness during a wedding.')
        return False
    if not world.bags.take(p, info.id, 1):
        return False
    if info.id in FEAST:
        for mo in p.map.spawn_group(DATA.monsters[FEAST[info.id]], p.x, p.y + 2, HELPINGS):
            mo.summoned = True
    else:
        for q in p.map.players.values():
            text(q, '%s set off a %s.' % (p.name, info.name))
    return True


@uses
def wedding_pack(world, p, it, info, target):
    """Luxury Wedding Set / Extravagant Wedding Pack: contents as the tooltip lists them; which of the suits is our choice."""
    if info.id not in (52014, 52021):
        return False
    clothes = [i.id for i in DATA.item_infos.values() if i.is_gear and i.name.strip() in ('Luxury Wedding Suit', 'Luxury Wedding Dress')]
    if not clothes:
        clothes = [i.id for i in DATA.item_infos.values() if i.is_gear and i.name.strip() in ('Wedding Suit', 'Wedding Dress')][:2]
    rings = [i.id for i in DATA.item_infos.values() if i.is_gear and i.name.strip() == 'Wedding Ring'][:2]
    goods = [(i, 1) for i in dict.fromkeys(clothes[:2])] + [(i, 1) for i in rings] + [(BOOK_ITEM, 1), (52001, 1), (52007, 1), (52012, 2)]
    if not world.bags.fits(p, goods):
        text(p, 'Your bag is full.')
        return False
    world.bags.take(p, info.id, 1)
    for i, n in goods:
        world.bags.give_new(p, i, n)
    return True


assert NAME and P                      # names other systems import from here
