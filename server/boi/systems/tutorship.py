"""Tutorship: master and disciple, scores, master titles, the register of helpers and beginners.

Layouts from the client (senders 0x601D30-0x6023F0 and 0x6AA7E0-0x6DA9C0, receivers 0x698530 and 0x6E38E0), see
docs/systems/social_extras.md. Rules from its texts: a master is LV45+ and holds a master title (quest "It Won't Be Easy III"),
a disciple is LV10+, both form a party to bind; graduation at LV75; expelling costs 5,000 coins, betraying 15,000 and both
clear the friendship; presents when the disciple reaches LV30, 40, 50, 60 and 70 and at the end; one Tutor Star per level."""
from .. import attrs as A
from .. import npcs
from ..bags import uses
from ..handlers import on
from ..social import DISCIPLE, FRIEND, MASTER, NAME, announce_title, fixed, grant_title, near, text
from ..wire import Writer

BIND, GRADUATE, EXPEL, BETRAY, RELEASE, UPGRADE, WINGS_MENU = 11, 12, 13, 14, 15, 33, 37      # NPC functions
MASTER_TITLES = {7: None, 8: 40000, 9: 80000, 10: 150000, 11: 500000, 12: 1000000}            # title -> honour it takes
DISCIPLE_TITLE = 28
MASTER_LEVEL, DISCIPLE_LEVEL, GRADUATION = 45, 10, 75
HELPER_LEVEL = 60                                                                              # register: helpers LV60+, beginners below
EXPEL_COST, BETRAY_COST = 5000, 15000
WINGS, STAR = 60010, 60095
# level of the disciple -> (packs for the master, pack for the disciple). There are two packs per step with the same text;
# which is the better one is not said, so the first goes to a tutorship made GOOD_START or more levels before it.
PRESENTS = {30: ((63227, 63228), 63233), 40: ((63229, 63230), 63234), 50: ((63231, 63232), 63235), 60: ((64550, 64551), 64554), 70: ((64552, 64553), 64555)}
MASTER_END, DISCIPLE_END = (63236, 63237, 63238), (63239, 63240, 63241)                        # by score good, ok, bad
# own values
MAX_DISCIPLES, GOOD_START, HONOUR_PER_LEVEL, HONOUR_GRADUATION = 5, 10, 100, 5000


class Tutorships:
    """of: disciple -> {'master', 'since' level}; saved in the world table"""

    def __init__(self, world):
        self.world = world
        self.of = {int(k): v for k, v in world.db.load('tutorship', {}).items()}
        self.asked = {}                # role id -> (what, master, disciple)
        self.helpers, self.beginners = {}, {}        # registered players, in order

    def save(self):
        self.world.db.store('tutorship', self.of)

    def relations(self, rid):
        out = {d: DISCIPLE for d, t in self.of.items() if t['master'] == rid}
        if rid in self.of:
            out[self.of[rid]['master']] = MASTER
        return out

    def disciples(self, rid):
        return [d for d, t in self.of.items() if t['master'] == rid]

    @staticmethod
    def rank(p):
        """Highest master title of a player, 0 without one."""
        return max((t for t in p.titles if t in MASTER_TITLES), default=0)

    def partner(self, p):
        q = next((q for q in p.team.members if q is not p), None) if p.team and len(p.team.members) == 2 else None
        return q if q and near(p, q, 20) else None

    def why_not(self, m, d):
        if not self.rank(m) or m.level < MASTER_LEVEL:
            return 'The master must be LV45+ and hold a Master title.'
        if d.level < DISCIPLE_LEVEL or d.level >= m.level or d.level >= GRADUATION:
            return 'A disciple must be LV10 or higher and below the level of the master.'
        if d.eid in self.of:
            return '%s already has a master.' % d.name
        if len(self.disciples(m.eid)) >= MAX_DISCIPLES:
            return 'A master can have %d disciples.' % MAX_DISCIPLES
        return None

    def bind(self, m, d):
        self.of[d.eid] = {'master': m.eid, 'since': d.level, 'given': [n for n in PRESENTS if n <= d.level]}
        self.save()
        self.world.friends.show(m, d.eid), self.world.friends.show(d, m.eid)
        grant_title(self.world, d, DISCIPLE_TITLE)
        text(m, '%s is now your disciple.' % d.name), text(d, '%s is now your master.' % m.name)

    def part(self, disciple, angry=False):
        """Ends a tutorship, also when one of the two is away. angry: the friendship is lost."""
        t = self.of.pop(disciple)
        self.save()
        if angry:
            f = self.world.friends
            f.add_amity(t['master'], disciple, -f.amity(t['master'], disciple))
        for rid, other, bit in ((t['master'], disciple, DISCIPLE), (disciple, t['master'], MASTER)):
            q = self.world.players.get(rid)
            if q:
                self.world.friends.changed(q, other, bit)
        d = self.world.players.get(disciple)
        if d:
            self.untitle(d)

    def untitle(self, d):
        d.titles.discard(DISCIPLE_TITLE)
        if d.title == DISCIPLE_TITLE:
            d.title = 0
            announce_title(self.world, d)

    def honour(self, p, n):
        p.vars['honour'] = p.vars.get('honour', 0) + n
        text(p, 'You get Tutorship Value %d.' % n)

    def present(self, rid, item_id, note):
        """Into the bag, or by mail when away or full."""
        q = self.world.players.get(rid)
        if q and self.world.bags.fits(q, [(item_id, 1)]):
            return self.world.bags.give_new(q, item_id, 1)
        self.world.mail.deliver(rid, 'Gallaja', 0, 'Tutorship', note, item=self.world.new_item(item_id))

    def level(self, d):
        t = self.of.get(d.eid)
        if not t:
            return
        m = self.world.players.get(t['master'])
        if m:
            self.world.bags.give_new(m, STAR, 1)
            self.honour(m, HONOUR_PER_LEVEL)
        for n, (packs, own) in PRESENTS.items():
            if n <= d.level and n not in t['given']:
                t['given'].append(n)
                self.present(t['master'], packs[0 if t['since'] <= n - GOOD_START else 1], '%s reached LV%d.' % (d.name, n))
                self.present(d.eid, own, 'You reached LV%d.' % n)
        self.save()

    def leave(self, p):
        self.helpers.pop(p.eid, None), self.beginners.pop(p.eid, None)       # "When you go offline, your registration will be cleared"
        self.asked.pop(p.eid, None)

    def master_name(self, p):
        t = self.of.get(p.eid)
        c = t and self.world.friends.card(t['master'])
        return c[0] if c else ''


def setup(world):
    t = world.tutorships = Tutorships(world)
    world.friends.extra.append(t.relations)
    world.friends.titles[DISCIPLE_TITLE] = t.master_name
    world.listen('level', t.level)
    world.listen('leave', t.leave)
    world.listen('login', lambda p: t.untitle(p) if DISCIPLE_TITLE in p.titles and p.eid not in t.of else None)


def regulator(p, function):
    """These requests carry no NPC; one with the option has to be near."""
    return any(function in p.map.world.shops.functions(n) for n in p.map.npcs.values() if p.distance(n) <= npcs.RANGE)


# ------------------------------------------------------------------ binding
@on(10518)
def bind(world, p, pkt):
    t = world.tutorships
    q = t.partner(p)
    if not regulator(p, BIND):
        return
    if not q:
        return text(p, 'The Master and Disciple have to form a party first.')
    m, d = (p, q) if p.level >= q.level else (q, p)
    why = t.why_not(m, d)
    if why:
        return text(p, why)
    for x in (m, d):
        t.asked[x.eid] = ('bind', m.eid, d.eid)
        x.send(Writer(10527).u32(m.eid).u32(d.eid).build())
    t.agreed = getattr(t, 'agreed', set()) - {m.eid, d.eid}


@on(10519)
def bind_answer(world, p, pkt):
    """u32 master, u8 yes; both sides have to agree"""
    t = world.tutorships
    asked = t.asked.pop(p.eid, None)
    if not asked or asked[0] != 'bind':
        return
    m, d = world.players.get(asked[1]), world.players.get(asked[2])
    if not m or not d:
        return
    if not pkt.get('B', 0x10):
        t.agreed -= {m.eid, d.eid}
        t.asked.pop(m.eid, None), t.asked.pop(d.eid, None)
        return text(d if p is m else m, '%s refused.' % p.name)
    t.agreed.add(p.eid)
    if {m.eid, d.eid} <= t.agreed:
        t.agreed -= {m.eid, d.eid}
        why = t.why_not(m, d) or (None if t.partner(m) is d else 'The Master and Disciple have to form a party first.')
        if why:
            return text(m, why), text(d, why)
        t.bind(m, d)


@on(10520)
def graduate(world, p, pkt):
    """Master option; the disciple then scores the master (10528)."""
    t = world.tutorships
    q = t.partner(p)
    if not regulator(p, GRADUATE):
        return
    if not q or t.of.get(q.eid, {}).get('master') != p.eid:
        return text(p, 'Form a party with your disciple first.')
    if q.level < GRADUATION:
        return text(p, 'Your disciple has to be LV75 or higher to graduate.')
    t.asked[q.eid] = ('score', p.eid, q.eid)
    q.send(Writer(10528).u32(p.eid).build())


@on(10521)
def score(world, p, pkt):
    """u32 master, u8 0 good, 1 ok, 2 bad"""
    t = world.tutorships
    asked, n = t.asked.pop(p.eid, None), pkt.get('B', 0x10)
    if not asked or asked[0] != 'score' or n > 2 or p.eid not in t.of:
        return
    master = t.of[p.eid]['master']
    t.part(p.eid)
    t.present(master, MASTER_END[n], '%s has finished the tutorship.' % p.name)
    t.present(p.eid, DISCIPLE_END[n], 'You have finished your apprenticeship.')
    m = world.players.get(master)
    if m:
        t.honour(m, HONOUR_GRADUATION)


@on(10522)
def expel(world, p, pkt):
    rid = pkt.get('I', 0x0C)
    t = world.tutorships
    if regulator(p, EXPEL) and t.of.get(rid, {}).get('master') == p.eid:
        if not world.events.add(p, A.COINS, -EXPEL_COST):
            return text(p, 'You do not have enough coins.')
        t.part(rid, angry=True)


@on(10523)
def betray(world, p, pkt):
    t = world.tutorships
    if regulator(p, BETRAY) and p.eid in t.of:
        if not world.events.add(p, A.COINS, -BETRAY_COST):
            return text(p, 'You do not have enough coins.')
        t.part(p.eid, angry=True)


def pair(t, a, b):
    """(master, disciple) ids when these two belong together"""
    return next(((m, d) for m, d in ((a.eid, b.eid), (b.eid, a.eid)) if t.of.get(d, {}).get('master') == m), None)


@on(10524)
def release(world, p, pkt):
    t = world.tutorships
    q = t.partner(p)
    if not regulator(p, RELEASE):
        return
    both = q and pair(t, p, q)
    if not both:
        return text(p, 'Form a party with your master or disciple first.')
    t.asked[q.eid] = ('release', *both)
    q.send(Writer(10529).u32(p.eid).build())


@on(10525)
def release_answer(world, p, pkt):
    t = world.tutorships
    asked = t.asked.pop(p.eid, None)
    if asked and asked[0] == 'release' and t.of.get(asked[2], {}).get('master') == asked[1]:
        if pkt.get('B', 0x0C):
            t.part(asked[2])
        else:
            text(world.players.get(asked[2] if p.eid == asked[1] else asked[1]), '%s refused.' % p.name)


@on(10526)
def upgrade(world, p, pkt):
    """The next master title for honour (texts eComTeacherLeavlText1-5)."""
    t = world.tutorships
    rank = t.rank(p)
    cost = MASTER_TITLES.get(rank + 1)
    if not regulator(p, UPGRADE) or not rank or not cost:
        return
    if p.vars.get('honour', 0) < cost:
        return text(p, 'You need %d Honor, you have %d.' % (cost, p.vars.get('honour', 0)))
    p.vars['honour'] -= cost
    grant_title(world, p, rank + 1)


@on(10530)
def get_wings(world, p, pkt):
    if not regulator(p, WINGS_MENU):
        return
    if p.eid not in world.tutorships.of:
        return text(p, 'Only a disciple can receive the Wings of Disciple.')
    if world.bags.count(p, WINGS):
        return text(p, 'You already have the Wings of Disciple.')
    world.bags.give_new(p, WINGS, 1)


@uses
def wings(world, p, it, info, target):
    """"Can teleport apprentice to master at once." Not used up."""
    if info.id != WINGS:
        return False
    t = world.tutorships.of.get(p.eid)
    m = t and world.players.get(t['master'])
    if not m or getattr(m.map, 'game', None) is not None:
        text(p, 'Your master cannot be reached.')
        return False
    world.teleport(p, m.map_id, m.x, m.y)
    return True


# ------------------------------------------------------------------ register of helpers and beginners
def send_list(p, op, who):
    """15015 / 15017: u16 n, n x {str name, u8 class, u8 sex, u16 level}"""
    rows = list(who.values())[:200]
    w = Writer(op).u16(len(rows))
    for q in rows:
        w.string(q.name).u8(q.profession).u8(q.sex).u16(q.level)
    p.send(w.build())


@on(15002)
def register_helper(world, p, pkt):
    if p.level < HELPER_LEVEL:
        return text(p, 'You need to be LV60 or higher to register as a master.')
    world.tutorships.helpers[p.eid] = p


@on(15003)
def register_beginner(world, p, pkt):
    t = world.tutorships
    if p.level >= HELPER_LEVEL:
        return text(p, 'Only players below LV60 can register as a new beginner.')
    t.beginners[p.eid] = p
    if t.helpers:
        p.send(Writer(15004).build())                 # "Do you need master's help?"


@on(15012)
def cancel_helper(world, p, pkt):
    world.tutorships.helpers.pop(p.eid, None)


@on(15013)
def cancel_beginner(world, p, pkt):
    world.tutorships.beginners.pop(p.eid, None)


@on(15014)
def list_helpers(world, p, pkt):
    send_list(p, 15015, world.tutorships.helpers)


@on(15016)
def list_beginners(world, p, pkt):
    send_list(p, 15017, world.tutorships.beginners)


@on(15005)
def wants_help(world, p, pkt):
    """u8 yes -> the helper closest in level is asked: 15006 {name of the beginner}"""
    t = world.tutorships
    if pkt.get('B', 0x0C) and t.helpers:
        h = min(t.helpers.values(), key=lambda q: q.level)
        t.asked[h.eid] = ('help', h.eid, p.eid)
        h.send(Writer(15006).raw(fixed(p.name, NAME)).build())


@on(15007, 15009, 15011)
def helper_answer(world, p, pkt):
    """15007 (28): u8 yes, name; 15009 / 15011 (43): name, name, u8 yes. "If you choose Yes, the system will automatically
    invite the player as a friend." """
    t = world.tutorships
    asked = t.asked.pop(p.eid, None)
    yes = pkt.get('B', 0x0C if pkt.op == 15007 else 0x2A)
    q = asked and asked[0] == 'help' and world.players.get(asked[2])
    if not q or q is p:
        return
    if not yes:
        return text(q, '%s cannot help you right now.' % p.name)
    for a, b in ((p, q), (q, p)):
        world.friends.set(a, b.eid, a.friends.get(b.eid, 0) & ~0x100 | FRIEND)
    text(q, '%s will help you.' % p.name)
