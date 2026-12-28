"""Money that comes with playing and spending: daily salary, feedback gifts, the spending rank, coupons, battlefield money.

Daily salary (eUI_MiniMapWeekLivenessTip: every 2 hours online, picked up when leaving the game)
  1345 C>S ask -> 1346 S>C u32 seconds online today, u32 seconds already paid, u32 waiting before that, u8 1 = after login (0x4E42A0)
  1347 C>S pick up (Movement_Cue_ExitGame).  DailySalary.slk: hour, salary so far (the third column is for something we do not know)
Feedback gifts (Consume_Newyear.UI), ConsumerAward.slk: step, ZEN spent, gift
  24204 S>C u16 n, n x {u8 step, u8 0 not yet, 1 ready, 2 taken};  24205 S>C u32 ZEN spent;  24202 C>S u8 step -> 24203 S>C u8 step
Charge Reward (Pay_Rank_List.UI, button of the marketplace): "For each 500 ZEN you have bought, you will get a Deluxe Purse."
  20502 C>S u16 300 -> 20505 S>C u16 300, u16 own rank (above 100 = none), u32, u16, u32 own total, u16 n, n x {u16 rank, u16 change, u32 total},
          u32 ZEN to the next purse, u32 purses left, u32 purses taken, u32, u32 bonus cards left, u32 bonus cards taken, u8 1 = prize of the first place (0x81A200)
  1275 C>S u8 0 purses, 1 rebate cards -> 1276 S>C u16 code (0 done, 1 failed, 2 system, 3 bag full), u32 left, u32 taken, u8 which
  1277 C>S prize of the first place -> 1277 S>C u16 code (0, 1, 2 no reward, 3 bag full)
Perfect Coupons (perfect_ticket.ui) 23504 C>S u32 amount -> 23505 S>C u32 code, u32 ZEN;  the coupons left are u32 +18 of 23503
Battlefield money: 1350 C>S u32 coins -> 1351 S>C u16 1 = not enough;  1352 C>S u32 hundreds of ZEN -> 1353 S>C u16 1 = not enough.
  The client itself stops at 1000 Battlefield ZEN (eBattleUI_MaxCovGoldCnt).
Own values: one Battlefield Coin costs BATTLE_COIN coins; one purse per PURSE_ZEN spent; the first of the rank gets TOP_PRIZE each week."""
import time
from functools import cache

from .. import attrs as A
from .. import ranking
from ..data import DATA
from ..handlers import on
from ..wire import Writer

BATTLE_COINS, BATTLE_ZEN = 107, 113            # attributes, from 0x734220
BATTLE_COIN, MOST_BATTLE_ZEN = 10, 1000
DAY = 86400
PURSE, REBATE, PURSE_ZEN, TOP_PRIZE = 64297, 63704, 500, 44533             # purse and 500 ZEN are named by the window
CHARGE_LIST = 300


@cache
def salary_table():
    return {int(r[0]): int(r[1]) for r in DATA.rows('DailySalary')}


def salary(seconds):
    return salary_table().get(min(24, int(seconds) // 7200 * 2), 0)


def online(p):
    """Seconds online today; what was earned on earlier days moves to 'waiting'."""
    today = time.strftime('%Y-%m-%d')
    d = p.vars.setdefault('salary', {'day': today, 'online': 0, 'paid': 0, 'waiting': 0})
    now = time.monotonic()
    step, p.salary_at = now - getattr(p, 'salary_at', now), now
    if d['day'] != today:
        d.update(day=today, waiting=d['waiting'] + salary(d['online']) - salary(d['paid']), online=0, paid=0)
    d['online'] = min(DAY, d['online'] + step)
    return d


def show_salary(p, login=False):
    d = online(p)
    p.send(Writer(1346).u32(int(d['online'])).u32(int(d['paid'])).u32(d['waiting']).u8(1 if login else 0).build())


@on(1345)
def ask_salary(world, p, pkt):
    show_salary(p)


@on(1347)
def collect_salary(world, p, pkt):
    d = online(p)
    total = d['waiting'] + salary(d['online']) - salary(d['paid'])
    if total > 0:
        d.update(waiting=0, paid=int(d['online']))
        world.events.add(p, A.SALARY, total)
    show_salary(p)


# -- spending
@cache
def steps():
    """step -> (ZEN, gift)"""
    return {int(r[0]): (int(r[1]), int(r[2])) for r in DATA.rows('ConsumerAward')}


def account(p):
    return p.vars.setdefault('spent', {'zen': 0, 'gifts': [], 'purses': 0, 'cards': 0})


def show_gifts(p):
    d = account(p)
    w = Writer(24204).u16(len(steps()))
    for n, (zen, _) in steps().items():
        w.u8(n).u8(2 if n in d['gifts'] else 1 if d['zen'] >= zen else 0)
    p.send(w.build())
    p.send(Writer(24205).u32(d['zen']).build())


def spent(p, zen):
    """The marketplace tells how much ZEN was used."""
    account(p)['zen'] += zen
    show_gifts(p)


@on(24202)
def fetch_gift(world, p, pkt):
    n = pkt.get('B', 0x0C)
    zen, gift = steps().get(n, (0, 0))
    d = account(p)
    if gift and n not in d['gifts'] and d['zen'] >= zen and world.bags.give_new(p, gift, 1):
        d['gifts'].append(n)
        p.send(Writer(24203).u8(n).build())
        show_gifts(p)


@on(1275)
def rank_prize(world, p, pkt):
    which, d = pkt.get('B', 0x0C), account(p)
    key, item = ('cards', REBATE) if which else ('purses', PURSE)
    left, code = d['zen'] // PURSE_ZEN - d[key], 0
    if left <= 0:
        code = 1
    elif not world.bags.give_new(p, item, 1):
        code = 3
    else:
        d[key] += 1
        left -= 1
    p.send(Writer(1276).u16(code).u32(max(0, left)).u32(d[key]).u8(1 if which else 0).build())


@on(1277)
def top_prize(world, p, pkt):
    week, done = time.strftime('%G-%V'), world.db.load('top_spender', {})
    if spenders(world)[:1] != [(account(p)['zen'], p.eid)] or done.get('week') == week:
        code = 2
    elif not world.bags.give_new(p, TOP_PRIZE, 1):
        code = 3
    else:
        code = 0
        world.db.store('top_spender', {'week': week, 'who': p.eid})
    p.send(Writer(1277).u16(code).build())


def spenders(world):
    """[(ZEN spent, player)] best first"""
    out = [(q.vars.get('spent', {}).get('zen', 0), q.eid) for q in world.players.values()]
    out += [(r['state'].get('vars', {}).get('spent', {}).get('zen', 0), r['id']) for r in world.db.all_roles() if r['id'] not in world.players]
    return sorted((x for x in out if x[0]), key=lambda x: (-x[0], x[1]))


def charge_reward(world, p):
    d, rows = account(p), spenders(world)
    rank = next((n for n, (_, rid) in enumerate(rows, 1) if rid == p.eid), 0xFFF)
    earned = d['zen'] // PURSE_ZEN
    w = Writer(20505).u16(CHARGE_LIST).u16(rank).u32(0).u16(0).u32(d['zen']).u16(min(10, len(rows)))
    for n, (zen, _) in enumerate(rows[:10], 1):
        w.u16(n).u16(0).u32(zen)
    w.u32(PURSE_ZEN - d['zen'] % PURSE_ZEN).u32(earned - d['purses']).u32(d['purses']).u32(0).u32(earned - d['cards']).u32(d['cards']).u8(1 if rank == 1 else 0)
    p.send(w.build())


# -- exchanges
@on(23504)
def coupons(world, p, pkt):
    n, have = pkt.get('I', 0x0C), p.vars.get('coupons', 0)
    code = 14 if n < 100 or n % 100 else 2 if have < n else 0
    if not code:
        p.vars['coupons'] = have - n
        world.events.add(p, A.ZEN, n)
    p.send(Writer(23505).u32(code).u32(p.attrs.get(A.ZEN, 0)).build())


@on(1350)
def battle_coins(world, p, pkt):
    n = pkt.get('I', 0x0C)
    ok = 0 < n < 10 ** 7 and world.events.add(p, A.COINS, -n * BATTLE_COIN)
    if ok:
        world.events.add(p, BATTLE_COINS, n)
    p.send(Writer(1351).u16(0 if ok else 1).build())


@on(1352)
def battle_zen(world, p, pkt):
    n = pkt.get('I', 0x0C) * 100
    ok = 0 < n <= MOST_BATTLE_ZEN - p.attrs.get(BATTLE_ZEN, 0) and world.events.add(p, A.ZEN, -n)
    if ok:
        world.events.add(p, BATTLE_ZEN, n)
    p.send(Writer(1353).u16(0 if ok else 1).build())


def login(p):
    p.salary_at = time.monotonic()
    show_salary(p, True)
    show_gifts(p)


def tick(world, now):
    for p in world.players.values():
        if p.ready and now - getattr(p, 'salary_shown', 0) > 60:
            p.salary_shown = now
            show_salary(p)


def setup(world):
    ranking.OTHER[CHARGE_LIST] = charge_reward
    world.listen('login', login)
    world.listen('leave', online)
    world.listen('tick', lambda now: tick(world, now))
