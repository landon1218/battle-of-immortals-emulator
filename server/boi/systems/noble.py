"""Nobles. noble.slk of this client gives every character the same rank (all rows read "Noble VIII"), so the bonuses of that row are for everyone:
4 a number (600) that no text explains (the free double EXP is 300 minutes a week, balloon_ActiveDoubleExperience), 5 HP and MP every ten seconds, 6 percent more EXP from monsters, 7-15 yes/no: less energy for Combat Aid, less damage
from monsters, more damage to monsters, salary, shop from everywhere, double coin limit, portable stash, free repair, unused.
The meaning of the columns is the order in which 0x807E10 lights the pictures, their texts are in tip_controls.xml.

Platinum Noble is a time bought with cards (item type 25): 11038 S>C u64 end, u64 now (seconds), u16 free perfect revivals (0x7E8880).
From the card and window texts: 7 or 30 days, 2 or 8 revivals, at most 90 days and 24 revivals; every day a letter with the Daily Gift."""
import datetime
import re
import time

from .. import attrs as A
from .. import doubling, stats
from ..bags import uses
from ..combat import DAMAGE, FREE_REVIVE
from ..data import DATA
from ..entities import Monster, Player
from ..handlers import on
from ..social import text
from ..wire import Writer

CARD_TYPE, DAILY_GIFT = 25, 44715
MAX_DAYS, MAX_REVIVES = 90, 24
REGEN_SECONDS, REGEN_TICK = 10, 5                    # text "every 10 sec"; combat adds the regeneration every 5 seconds
TITLE = 39                                           # designation.slk: "Noble of the Atlantis", for VIP cards
FREE_LEVEL = 30                                      # below it the revive window asks for nothing (0x86E5D0)
BLOW = .05                                           # own value: the texts only say reduced and increased


def rank():
    return next(iter(DATA.rows('noble')))


def flag(n):
    return rank()[7 + n] == '1'


REDUCED, BOOSTED = 1, 2


def bonuses(p):
    n = int(rank()[5]) * REGEN_TICK // REGEN_SECONDS
    return [(A.HP_REGEN, 0, n), (A.MP_REGEN, 0, n)]


stats.SOURCES.append(bonuses)
doubling.BONUS.append(lambda p: int(rank()[6]) / 100)


def damage(a, t):
    """Factor on a blow, asked by combat.hit."""
    if isinstance(a, Player) and isinstance(t, Monster) and flag(BOOSTED):
        return 1 + BLOW
    if isinstance(a, Monster) and isinstance(t, Player) and flag(REDUCED):
        return 1 - BLOW
    return 1


DAMAGE.append(damage)


# -- Platinum Noble
def platinum(p):
    return p.vars.setdefault('platinum', {'ends': 0, 'revives': 0, 'gift': ''})


def active(p):
    return p.vars.get('platinum', {}).get('ends', 0) > time.time()


def show(p):
    s = platinum(p)
    p.send(Writer(11038).u64(int(s['ends'])).u64(int(time.time())).u16(s['revives']).build())


@uses
def card(world, p, it, info, target):
    if info.type != CARD_TYPE:
        return False
    days = int(re.search(r'(\d+) Day', info.name)[1])
    s, now = platinum(p), time.time()
    if s['ends'] - now > (MAX_DAYS - 1) * 86400:
        text(p, 'You can store at most %d days of Platinum Noble.' % MAX_DAYS)
        return False
    if not world.bags.take_slot(p, world.bags.by_guid(p, it['guid'])[0]):
        return False
    s['ends'] = min(max(s['ends'], now) + days * 86400, now + MAX_DAYS * 86400)
    s['revives'] = min(MAX_REVIVES, s['revives'] + (8 if days >= 30 else 2))
    if TITLE not in p.titles:
        world.emit('title', p, TITLE)
    show(p)
    gift(world, p)
    return True


def gift(world, p):
    s, today = platinum(p), datetime.date.today().isoformat()
    if active(p) and s['gift'] != today:
        s['gift'] = today
        world.mail.deliver(p.eid, 'Siv', 0, 'Platinum Noble', 'Your daily gift. Thank you!', item=world.new_item(DAILY_GIFT, 1))


def free_revive(world, p):
    if p.level < FREE_LEVEL:
        return True
    s = platinum(p)
    if s['revives'] > 0:                              # "can be used even after Platinum Noble has expired"
        s['revives'] -= 1
        show(p)
        return True
    return False


FREE_REVIVE.append(free_revive)


def tick(world, now):
    if now - world.noble_day > 60:
        world.noble_day = now
        for p in list(world.players.values()):
            if p.greeted:
                gift(world, p)


def begin(world, p):
    show(p)
    gift(world, p)


def setup(world):
    world.noble_day = 0
    world.listen('login', lambda p: begin(world, p))
    world.listen('tick', lambda now: tick(world, now))
