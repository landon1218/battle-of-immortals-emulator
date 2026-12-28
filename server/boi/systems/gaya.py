"""Deluxe Purse and Gaya, the Mysterious Merchant. The Charge Reward window: "Open to get bound Diamond, Platinum, Silver and Bronze Coins.
They can be used to buy items from Gaya." What each coin is for stands in the coin's text; which piece one gets is drawn here.
Own values: the odds of the purse, one coin for each draw."""
import random
import re
from functools import cache

from .. import npcs, pets
from ..bags import uses
from ..data import DATA
from ..social import text

PURSE, GAYA = 64297, 1574
DIAMOND, PLATINUM, SILVER, BRONZE = 64386, 64387, 64388, 64389
ODDS = {BRONZE: 60, SILVER: 27, PLATINUM: 11, DIAMOND: 2}


@cache
def goods(kind, sex=0):
    def match(rx):
        return [i.id for i in DATA.item_infos.values() if i.type == 4 and i.name and re.match(rx, i.name.strip())]
    if kind == 'zodiac pet':
        return match(r'\[Zodiac Pet\]')
    if kind == 'ancient pet':
        return match(r'\[Ancient Pet Egg\]')
    if kind == 'common pet':
        return match(r'\[Common Pet Egg\]')
    if kind == 'fate card':
        return match(r'Zodiac \w+ Fate Card$')
    if kind == 'fashion':
        from .. import mall
        place = mall.FEMALE if sex else mall.MALE
        return [o.item.id for o in mall.offers().values() if (o.tab, o.sub) == place]
    return [i for i in pets.books() if DATA.item(i).name.startswith(kind)]


OFFERS = [(DIAMOND, 'zodiac pet', 'A Zodiac Pet'), (PLATINUM, 'ancient pet', 'An Ancient Pet Egg'), (PLATINUM, 'Advanced', 'An Advanced Pet Skillbook'),
          (SILVER, 'common pet', 'A Common Pet Egg'), (SILVER, 'Basic', 'A Basic Pet Skillbook'), (BRONZE, 'fashion', 'Fashion'), (BRONZE, 'fate card', 'A Zodiac Fate Card')]


@uses
def purse(world, p, it, info, target):
    if info.id != PURSE:
        return False
    coin = random.choices(list(ODDS), ODDS.values())[0]
    if not world.bags.fits(p, [(coin, 1)]) or not world.bags.take_slot(p, world.bags.by_guid(p, it['guid'])[0]):
        return False
    return world.bags.give_new(p, coin, 1, bound=1)


def options(world, p, npc):
    if npc.npc_id != GAYA:
        return []
    return [('%s for 1 %s' % (label, DATA.item(coin).name.strip()), lambda c=coin, k=kind: exchange(world, p, c, k)) for coin, kind, label in OFFERS if goods(kind, p.sex)]


def exchange(world, p, coin, kind):
    item = random.choice(goods(kind, p.sex))
    if not world.bags.count(p, coin):
        return text(p, 'You need a %s.' % DATA.item(coin).name.strip())
    if world.bags.fits(p, [(item, 1)]) and world.bags.take(p, coin, 1):
        world.bags.give_new(p, item, 1, bound=1)


def setup(world):
    if options not in npcs.OPTIONS:
        npcs.OPTIONS.append(options)
