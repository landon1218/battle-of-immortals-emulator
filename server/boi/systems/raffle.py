"""Raffles: the wheel (Raffle.UI, kind 0), twelve cards (Raffle_Single.UI "Noble's Gift", kind 1) and five covers (kind 2, but its VIP_Raffle.UI is missing from this client).

award = u16 n, n x {u32 item, u16 count}, str title, u16 k, k x u32 item needed for a turn, u8 kind (reader 0x5CD550)
22110 S>C award                        opens the window of this kind (0x86DF30)
22102 C>S a turn                    -> 22103 S>C u8 inner wheel, award: what can be won (28 places outside, 20 inside)
22104 C>S sent by the client on 22103 (covers) or together with 22106 (wheel)
22105 S>C u8 inner wheel, u8 1 = no spinning, award: what was won; the wheel stops there after the Stop button, the cover shows it
Seen live: after the outer wheel the window offers Acquire and Pray; Pray asks for another turn (and another card) and that is the inner wheel.
22106 C>S take the prize
22111 S>C "Bag is full!";  22107 S>C u16 n, n x {str player, u32 item, u8 count, u64 time, u8}: the list of winners
A raffle map holds each item once, so the places need different (item, count) pairs.

What opened raffles and what was in them was on the server. Here the lottery cards of the game do it, and
world.raffle.open(player, prizes) is there for other systems. Prizes and weights are our own; the first prize is kept when the inner wheel is tried,
which holds the better half of the prizes in double number."""
import random
import time
from functools import cache

from ..bags import uses
from ..data import DATA
from ..handlers import on
from ..social import text
from ..wire import Writer

WHEEL, COVERS, FIVE = 0, 1, 2
SPIN = 2.0                             # seconds before the wheel is told where to stop
PLACES = {WHEEL: 28, COVERS: 12, FIVE: 5}
INNER = 20                             # places of the inner wheel
# item -> kind of raffle; the texts of these items promise a draw
CARDS = {44094: WHEEL, 44140: WHEEL, 44141: WHEEL, 44156: WHEEL, 44248: WHEEL, 63757: WHEEL, 63753: COVERS, 44522: COVERS, 44523: COVERS}
# (item, count, weight): crystals, charms, gem coins, pet and mount gems, orbs, holy water and, rarely, a mount
POOL = [(1, 5, 40), (1, 10, 30), (2, 1, 40), (2, 2, 25), (2, 5, 12), (2, 10, 5), (2223, 1, 30), (2223, 3, 12), (59837, 1, 30), (59838, 1, 20), (59839, 1, 10),
        (59840, 1, 4), (63359, 1, 20), (63359, 3, 8), (60505, 1, 15), (60505, 3, 6), (59122, 5, 25), (59122, 10, 15), (59122, 20, 6), (64350, 1, 15),
        (51801, 1, 25), (51801, 2, 15), (59141, 1, 20), (59141, 3, 8), (6005, 10, 30), (6010, 10, 30), (71, 1, 6), (62070, 1, 1)]
WINNERS = 20


@cache
def pool():
    return [(i, n, w) for i, n, w in POOL if DATA.item(i)]


def award(w, prizes, needs=(), kind=0, title=''):
    w.u16(len(prizes))
    for item, n in prizes:
        w.u32(item).u16(n)
    w.string(title).u16(len(needs))
    for i in needs:
        w.u32(i)
    return w.u8(kind)


class Draw:
    def __init__(self, prizes, kind, card):
        self.prizes, self.kind, self.card = prizes, kind, card            # prizes: [(item, count, weight)]
        self.won, self.stop_at, self.inner = None, 0.0, 0


class Raffle:
    def __init__(self, world):
        self.world, self.winners = world, []

    def open(self, p, prizes=None, kind=WHEEL, card=0):
        """prizes: [(item, count, weight)], at most 28, 12 or 5; card: item used up by a turn (0 = one free turn)"""
        prizes = prizes or pool()
        if len(prizes) > PLACES[kind]:
            prizes = random.sample(prizes, PLACES[kind])
        self.collect(p)
        p.raffle = Draw(prizes, kind, card)
        p.send(award(Writer(22110), [q[:2] for q in prizes], [card] if card else [], kind).build())
        self.show_winners(p)

    def show_winners(self, p):
        if getattr(p, 'raffle', None) and p.raffle.kind == WHEEL:
            w = Writer(22107).u16(len(self.winners))
            for name, item, n, when in self.winners:
                w.string(name).u32(item).u8(n).u64(when).u8(0)
            p.send(w.build())

    def turn(self, p):
        d = getattr(p, 'raffle', None)
        again = bool(d and d.won and d.kind == WHEEL and not d.inner and d.stop_at is None)
        if not d or d.won and not again or d.card is None:
            return
        if d.card and not self.world.bags.take(p, d.card, 1):
            return text(p, 'Unable to use, required item not found.')
        if again:
            self.collect(p)
            if d.won:                                      # the bag is full
                return
            d.prizes = [(i, min(99, n * 2), w) for i, n, w in sorted(d.prizes, key=lambda q: q[2])[:INNER]]
        d.inner = 1 if again else 0
        d.won = random.choices(d.prizes, [q[2] for q in d.prizes])[0][:2]
        if not d.card:
            d.card = None                                  # the free turn is gone
        d.stop_at = time.monotonic() + SPIN if d.kind == WHEEL else 0
        p.send(award(Writer(22103).u8(d.inner), [q[:2] for q in d.prizes], [d.card] if d.card else [], d.kind).build())

    def reveal(self, p):
        d = getattr(p, 'raffle', None)
        if d and d.won and d.stop_at is not None:
            d.stop_at = None
            p.send(award(Writer(22105).u8(d.inner).u8(0), [d.won], [d.card] if d.card else [], d.kind).build())

    def collect(self, p, leaving=False):
        """Give what was won, by letter when the player leaves with a full bag."""
        d = getattr(p, 'raffle', None)
        if not d or not d.won:
            return
        item, n = d.won
        if not self.world.bags.fits(p, [(item, n)]):
            if not leaving:                                # keep it for the next try
                return p.send(Writer(22111).build())
            self.world.mail.deliver(p.eid, 'Raffle', 0, 'Your prize', 'Your bag was full.', 0, self.world.new_item(item, n))
        elif self.world.bags.give_new(p, item, n):
            self.winners = [(p.name, item, n, int(time.time())), *self.winners][:WINNERS]
        d.won = None
        d.stop_at = 0.0
        self.show_winners(p)

    def tick(self, now):
        for p in list(self.world.players.values()):
            d = getattr(p, 'raffle', None)
            if d and d.won and d.stop_at and now >= d.stop_at:
                self.reveal(p)


def setup(world):
    world.raffle = Raffle(world)
    world.listen('tick', world.raffle.tick)
    world.listen('leave', lambda p: world.raffle.collect(p, True))


@uses
def card(world, p, it, info, target):
    if info.id not in CARDS:
        return False
    world.raffle.open(p, None, CARDS[info.id], info.id)
    return True


@on(22102)
def turn(world, p, pkt):
    world.raffle.turn(p)


@on(22104)
def ready(world, p, pkt):
    if getattr(p, 'raffle', None) and p.raffle.kind != WHEEL:
        world.raffle.reveal(p)


@on(22106)
def take(world, p, pkt):
    world.raffle.collect(p)
