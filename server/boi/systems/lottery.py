"""Fate Goddess' Diary, the wheel behind the lottery button of the area map (Lottery.UI, Lottery_Shop.UI).

24406 C>S u8 1: one turn for one Wonderland Coin -> 24407 S>C u8 ok, u32 item, u32 count (0x5B21A0); the wheel stops at the item
24402 S>C u8 n (<= 10), n x {u32 item, u32 count}   prizes waiting beside the wheel
24408 C>S u32 0: take them into the bag
24411 C>S u16 row of GoddessMovement.slk: take part in an event of the first page. The table gives both events the dates 1 to 14 January 2013.
24410 C>S u16 row, u16 count: LotteryShop.slk {row, item, Spell Score, shown}

18704 S>C u16 2 opens the number lottery (Lottery_Ticket.UI, 0x6F8D70);  24654 C>S u32 the four digits (0x597F00)

LotteryAward.slk: coin, prize, place on the wheel. The wheel shows the rows of the first coin whatever coin is used, so
all three use them. Item 52 there is a pack of coins. Own values: the odds, the coins and the score won by a turn; everything
about the number lottery except its window: one ticket costs TICKET coins, the number is drawn every midnight, prizes come by letter."""
import random
import time
from functools import cache

from .. import attrs as A
from .. import npcs
from ..data import DATA
from ..handlers import on
from ..social import text
from ..wire import Writer

COINS = (2000, 2001, 2002)                         # Wonderland Coins
MONEY = 52
ODDS = {1: 60, 2: 40, 3: 30, 4: 20, 5: 1}          # place on the wheel -> weight; the seven coin packs share the rest
MONEY_ODDS = 120
MONEY_WON = (2000, 5000, 10000, 20000, 50000)
SCORE = 220                                        # attribute "Spell Score" of the window (0x59FC70)
SCORE_PER_TURN = 1
WAITING = 10
TICKET, TICKETS_A_DAY = 10000, 5
NUMBER_PRIZES = {4: 5_000_000, 3: 200_000, 2: 20_000}        # digits at the right place -> coins
HERMES = 1198                                      # Lucky Easter Egg, "Hermes' Grace": "What's your lucky number? Come and pick one!"


@cache
def wheel():
    """[(item, place, weight)]"""
    rows = [(int(r[1]), int(r[2])) for r in DATA.rows('LotteryAward') if int(r[0]) == COINS[0]]
    return [(i, n, MONEY_ODDS if i == MONEY else ODDS.get(n, 10)) for i, n in rows]


@cache
def shop():
    return {int(r[0]): (int(r[1]), int(r[2])) for r in DATA.rows('LotteryShop')}


def waiting(p):
    return p.vars.setdefault('lottery', [])


def show(p):
    w = Writer(24402).u8(len(waiting(p)))
    for item, n in waiting(p):
        w.u32(item).u32(n)
    p.send(w.build())


def setup(world):
    world.listen('login', show)
    world.tickets = world.db.load('tickets', {'day': time.strftime('%Y-%m-%d'), 'sold': [], 'last': ''})
    world.listen('tick', lambda now: draw(world))
    if options not in npcs.OPTIONS:
        npcs.OPTIONS.append(options)


def options(world, p, npc):
    if npc.npc_id != HERMES:
        return []
    last = ' (last: %s)' % world.tickets['last'] if world.tickets['last'] else ''
    return [('Pick your lucky number, %d coins a ticket%s' % (TICKET, last), lambda: p.send(Writer(18704).u16(2).build())),
            ('Make a wish for 1 Wonderland Coin', lambda: wish(world, p))]


def wish(world, p):
    """One turn of the wheel without its window: the client only opens that between the dates of an event long ago (0x5B06F0)."""
    won = spin(world, p)
    if won:
        item, n = won
        take_prizes(world, p)
        text(p, 'You have successfully got %d %s.' % (n, 'coins' if item == MONEY else DATA.item(item).name.strip()))
    elif won is None:
        text(p, 'Insufficient Wonderland Coins. Unable to make wishes.')


@on(24654)
def ticket(world, p, pkt):
    number, t = pkt.get('I', 0x0C), world.tickets
    if number > 9999:
        return
    if sum(rid == p.eid for rid, _ in t['sold']) >= TICKETS_A_DAY:
        return text(p, 'You already have %d tickets for today.' % TICKETS_A_DAY)
    if not world.events.add(p, A.COINS, -TICKET):
        return text(p, 'You do not have enough coins.')
    t['sold'].append([p.eid, number])
    world.db.store('tickets', t)
    text(p, 'Your number is %04d. It is drawn at midnight.' % number)


def draw(world, number=None):
    t, today = world.tickets, time.strftime('%Y-%m-%d')
    if t['day'] == today and number is None:
        return
    won = '%04d' % (random.randrange(10000) if number is None else number)
    for rid, n in t['sold']:
        right = sum(a == b for a, b in zip('%04d' % n, won))
        if right in NUMBER_PRIZES:
            world.mail.deliver(rid, 'Number lottery', 0, 'You have won', 'Your number %04d, drawn %s: %d digits are right.' % (n, won, right), NUMBER_PRIZES[right])
    world.tickets = {'day': today, 'sold': [], 'last': won}
    world.db.store('tickets', world.tickets)


@on(24406)
def turn(world, p, pkt):
    won = spin(world, p)
    p.send(Writer(24407).u8(1 if won else 0).u32(won[0] if won else 0).u32(won[1] if won else 0).build())
    show(p)


def spin(world, p):
    """(item, count), None without a coin, False with too many prizes waiting"""
    coin = next((c for c in COINS if world.bags.count(p, c)), None)
    if not coin:
        return None
    if len(waiting(p)) >= WAITING:
        text(p, 'Please collect your prizes first.')
        return False
    world.bags.take(p, coin, 1)
    item, _, _ = random.choices(wheel(), [w for *_, w in wheel()])[0]
    count = random.choice(MONEY_WON) if item == MONEY else 1
    waiting(p).append([item, count])
    world.events.add(p, SCORE, SCORE_PER_TURN)
    return item, count


@on(24408)
def collect(world, p, pkt):
    take_prizes(world, p)


def take_prizes(world, p):
    left = []
    for item, n in waiting(p):
        if item == MONEY:
            world.events.add(p, A.COINS, n)
        elif not world.bags.give_new(p, item, n):
            left.append([item, n])
    p.vars['lottery'] = left
    show(p)


@on(24411)
def choose(world, p, pkt):
    text(p, 'This event is over.')


@on(24410)
def buy(world, p, pkt):
    row, count = pkt.get('HH', 0x0C)
    item, price = shop().get(row, (0, 0))
    if not item or not 0 < count <= 99:
        return
    if p.attrs.get(SCORE, 0) < price * count:
        return text(p, 'Your Spell Score is too low.')
    if world.bags.give_new(p, item, count):
        world.events.add(p, SCORE, -price * count)
