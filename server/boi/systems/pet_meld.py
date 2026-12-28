"""Melding pets: two party members each bring one pet and each get a new one of the next generation.

17514 {u8 0 meld, 1 soul fusion} from the NPC (functions 4 and 93) -> 17548 {u8 mode} opens the window for both
17515 {u64 pet} main pet -> 17549 record to both (its owner id says which side), 17577 {u64 pet} assistant -> 17579 record,
17578 assistant away -> 17580 {u32 player}; 17581 {u32 player, u16 lowest, u16 highest growth} forecast
17517 Merge -> 17551 {u32 player} is ready; when both are: pets and coins are taken, 17553; 17518 close -> 17552
17519 (functions 5 and 94) fetches the new pet. Cardie's card meld (13532 / 13533) is in gear_services.py.

From the client: opposite sexes and the same generation (0x7EB2E0), 400 coins per summon level (0x806540), five hours (dialogue 520),
soul fusion keeps quality, skills and slots, growth never below the original, bonus (growth + growth) / 160 (0x806540).
Pet.slk +17 says which pets can be melded; the results are its rows "Mutant X" (second generation) and "X 3G" (third).
Own: a common meld makes second, a soul fusion third generation pets; the forecast ranges, what an assistant adds, qualities of common melds."""
import random
import re
import time

from .. import attrs as A
from ..chat import command_
from ..handlers import on
from ..pets import QUALITY, busy, kinds, make, own, random_slots, record
from ..social import near, text
from ..wire import Writer
from .pet_forge import at, pay, ready

MELD, FETCH = (4, 93), (5, 94)
HOURS, FEE, BONUS = 5, 400, 160
FORECAST = {0: (.92, 1.08), 1: (1.0, 1.06)}            # own: common meld around the parents' mean, soul fusion from the original up
ASSIST = .02                                          # own: share of the assistant's growth that is added
QUALITY_UP = .15                                      # own: chance that a common meld is one quality better than the better parent


class Meld:
    def __init__(self, a, b, mode):
        self.players, self.mode = (a, b), mode
        self.main, self.assistant, self.ready = {}, {}, set()

    def send(self, pkt):
        for q in self.players:
            q.send(pkt)

    def other(self, p):
        return self.players[1 - self.players.index(p)]

    def pure(self, p):
        d = self.main[p]
        return d['growth'] - 100 * d.get('fruits', 0)

    def forecast(self, p):
        lo, hi = FORECAST[self.mode]
        if self.mode:
            g = self.pure(p)
        else:
            g = (self.pure(p) + self.pure(self.other(p))) / 2
        return int(g * lo), int(g * hi)

    def bonus(self, p):
        if not self.mode:
            return 0
        a = self.assistant.get(p)
        return int(sum(map(self.pure, self.players)) / BONUS + (a['growth'] * ASSIST if a else 0))


def close(world, p, *_):
    m = getattr(p, 'meld', None)
    if m:
        for q in m.players:
            q.meld = None
            q.send(Writer(17552).build())


@on(17514)
def begin(world, p, pkt):
    mode = 1 if pkt.get('B', 0x0C) else 0
    if not at(world, p, MELD[mode]):
        return
    mates = [q for q in (p.team.members if p.team else ()) if q is not p and near(p, q)]
    if len(mates) != 1 or len(p.team.members) != 2:
        return text(p, 'Melding needs two players: form a party with the owner of the other pet and come here together.')
    close(world, p)
    close(world, mates[0])
    p.meld = mates[0].meld = m = Meld(p, mates[0], mode)
    m.send(Writer(17548).u8(mode).build())


def session(world, p):
    m = getattr(p, 'meld', None)
    if m and (not near(p, m.other(p)) or m.other(p).meld is not m):
        close(world, p)
        return None
    return m


@on(17515)
def choose(world, p, pkt):
    m, d = session(world, p), ready(world, p, pkt)
    if not m or not d or p in m.ready or m.assistant.get(p) is d:
        return
    theirs = m.main.get(m.other(p))
    if not offspring(d):
        return text(p, 'This pet cannot be melded any further.')
    if d.get('gen', 1) != m.mode + 1:
        return text(p, 'Common melds take pets of the first generation, Soul Fusion those of the second.')
    if theirs and theirs.get('sex', 0) == d.get('sex', 0):
        return text(p, 'Pet Gender does not match.')
    if theirs and theirs.get('gen', 1) != d.get('gen', 1):
        return text(p, "The pet's generation does not match.")
    m.main[p] = d
    m.send(record(Writer(17549), d, p.eid).build())
    if len(m.main) == 2:
        for q in m.players:
            m.send(Writer(17581).u32(q.eid).put('2H', *(min(65535, v) for v in m.forecast(q))).build())


@on(17577)
def assist(world, p, pkt):
    m, d = session(world, p), ready(world, p, pkt)
    if m and m.mode and d and p not in m.ready and m.main.get(p) is not d:
        m.assistant[p] = d
        m.send(record(Writer(17579), d, p.eid).build())


@on(17578)
def no_assistant(world, p, pkt):
    m = session(world, p)
    if m and p not in m.ready and m.assistant.pop(p, None):
        m.send(Writer(17580).u32(p.eid).build())


@on(17518)
def cancel(world, p, pkt):
    close(world, p)


@on(17517)
def confirm(world, p, pkt):
    m = session(world, p)
    if not m or len(m.main) < 2:
        return text(p, 'Both players have to choose a pet first.')
    m.ready.add(p)
    m.send(Writer(17551).u32(p.eid).build())
    if len(m.ready) < 2:
        return
    fee = lambda q: kinds()[m.main[q]['type']].carry * FEE
    for q in m.players:
        used = [m.main[q], *filter(None, [m.assistant.get(q)])]
        if any(d not in q.pets or busy(q, d) for d in used) or q.vars.get('meld') or q.attrs.get(A.COINS, 0) < fee(q):
            m.send(Writer(17552).build())
            for x in m.players:
                x.meld = None
                text(x, '%s cannot meld now.' % q.name)
            return
    young = {q: child(m, q) for q in m.players}
    for q in m.players:
        q.meld = None
        pay(world, q, fee(q))
        for d in (m.main[q], m.assistant.get(q)):
            if d:
                world.pets.drop(q, d)
        q.vars['meld'] = {'pet': young[q], 'ready': int(time.time()) + HOURS * 3600}
        q.send(Writer(17553).build())
        text(q, 'The meld has begun. Your new pet can be collected in %d hours.' % HOURS)
    world.db.save_roles(*[q.to_role() for q in m.players])


def offspring(d):
    """The pet this one turns into: "Taurus" -> "Mutant Taurus" -> "Taurus 3G"."""
    kind = kinds()[d['type']]
    plain = re.sub(r'^(Elite )?Muta(nt|ted) ', '', kind.name)
    names = {1: ('Mutant ' + plain, 'Mutated ' + plain, 'Elite Mutant ' + plain), 2: (plain + ' 3G',)}.get(kind.gen, ())
    found = [k for k in kinds().values() if k.name in names]
    return min(found, key=lambda k: abs(k.carry - kind.carry)) if kind.meld and found else None


def child(m, p):
    mine, theirs = m.main[p], m.main[m.other(p)]
    d = make(offspring(mine), 1, mine['quality'])
    d['growth'] = random.randint(*m.forecast(p)) + m.bonus(p)
    if m.mode:
        d.update(types=list(mine['types']), skills=list(mine['skills']), growth=max(d['growth'], m.pure(p)))
    else:
        best = max(mine['quality'], theirs['quality'])
        d['quality'] = min(4, best + 1) if random.random() < QUALITY_UP else random.choice((mine['quality'], theirs['quality']))
        d['types'] = random_slots(d['quality'])
        d['skills'] = [0] * len(d['types'])
    d['essence'] = min(10, d['quality'] * 2 + 2)       # "adult" pets are the ones worth feeding to others
    return d


@on(17519)
def fetch(world, p, pkt):
    got = p.vars.get('meld')
    if not at(world, p, *FETCH):
        return
    if not got:
        return text(p, 'No pet to recover.')
    left = got['ready'] - time.time()
    if left > 0:
        return text(p, 'The meld needs %d more minutes.' % (left // 60 + 1))
    if world.pets.add(p, got['pet']):
        del p.vars['meld']


@command_('meldnow', 'meldnow   (finish a running pet meld)')
def _meldnow(world, p, args, say):
    if p.vars.get('meld'):
        p.vars['meld']['ready'] = 0


def setup(world):
    world.listen('leave', lambda p: close(world, p))
    world.listen('map', lambda p: close(world, p))
