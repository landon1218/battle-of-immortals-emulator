"""Bringing friends (Spread_Main.UI) and activation cards (Fans_Card.UI).

1334 C>S 2 x u32, the two numbers inside a 24 letter introduction id (0x4EF4F0, 0x4EE900) -> 1335 S>C u32 recruiter (0 = none) (0x4F9600)
1337 S>C u32 n, n x {name[15], u32 player, u8 level, u16 class, u32 what the recruiter got}: whom I brought
1314 C>S u16 kind, char code[33] -> 1315 S>C u16, u16 code eUI_Fans_CardResMsg: 0 activated, 1 wrong or used, 2 already a card user, 3 later

SpreadUpLevel.slk: level of a recruiter, experience for it, [10], title. The numbers of an id are the player and something of the realm;
the one that names a character counts. From the window: "Once your inductee reaches LV45 you'll receive Bonus every time they make a purchase
in the Marketplace", 10 % of it from level 45, 20 % from 60, 30 % from 70, 40 % from 80, 45 % from 90, 50 % from 100. The button to name a
recruiter is there below level 30 (0x4F9600). Own values: the Bonus counts as experience of the recruiter, a card gives CARD_GIFT.
Codes are made with the GM command .card."""
import secrets

from .. import attrs as A
from ..chat import command_
from ..handlers import on
from ..social import NAME, fixed, text
from ..wire import Writer

RECRUIT_LEVEL, CARD_GIFT = 30, (44505, 1)
INTRODUCTION_EXP = 104                             # character attribute (0x6E98B2)
SHARES = ((100, 50), (90, 45), (80, 40), (70, 30), (60, 20), (45, 10))       # level of the recruited, percent of the purchase
ACTIVATED, WRONG, ALREADY = 0, 1, 2


class Invites:
    def __init__(self, world):
        self.world = world
        d = world.db.load('invites', {'by': {}, 'cards': {}})
        self.by = {int(k): v for k, v in d['by'].items()}              # recruited -> {'who', 'name', 'level', 'prof', 'gave'}
        self.cards = d['cards']                                        # code -> account that used it, or 0

    def save(self):
        self.world.db.store('invites', {'by': self.by, 'cards': self.cards})

    def show(self, p):
        p.send(Writer(1335).u32(self.by.get(p.eid, {}).get('who', 0)).build())
        mine = [(rid, d) for rid, d in self.by.items() if d['who'] == p.eid]
        w = Writer(1337).u32(len(mine))
        for rid, d in mine:
            w.raw(fixed(d['name'], NAME)).u32(rid).u8(d['level']).u16(d['prof']).u32(d['gave'])
        p.send(w.build())

    def set(self, p, numbers):
        rid = next((n for n in numbers if n != p.eid and self.world.db.role(n)), 0)
        if p.eid in self.by or p.level >= RECRUIT_LEVEL or not rid or self.by.get(rid, {}).get('who') == p.eid:
            return text(p, 'Invalid Introduction ID')
        self.by[p.eid] = {'who': rid, 'name': p.name, 'level': p.level, 'prof': p.profession, 'gave': 0}
        self.save()
        self.show(p)
        if rid in self.world.players:
            self.show(self.world.players[rid])

    def level(self, p):
        d = self.by.get(p.eid)
        if not d or p.level <= d['level']:
            return
        d['level'] = p.level
        self.save()
        if d['who'] in self.world.players:
            self.show(self.world.players[d['who']])

    def purchase(self, p, zen):
        """p spent ZEN in the marketplace."""
        d = self.by.get(p.eid)
        bonus = zen * next((s for lv, s in SHARES if p.level >= lv), 0) // 100
        if not d or not bonus:
            return
        d['gave'] += bonus
        q = self.world.players.get(d['who'])
        if q:
            self.reward(q, bonus)
            self.show(q)
        else:
            d['owed'] = d.get('owed', 0) + bonus
        self.save()

    def reward(self, q, points):
        self.world.events.add(q, INTRODUCTION_EXP, points)
        self.world.events.add(q, A.BONUS, points)

    def login(self, p):
        if not p.attrs.get(INTRODUCTION_EXP):
            self.world.events.add(p, INTRODUCTION_EXP, 1)          # the table starts at 1
        for d in self.by.values():
            if d['who'] == p.eid and d.get('owed'):
                self.reward(p, d.pop('owed'))
                self.save()
        self.level(p)
        self.show(p)

    def card(self, p, code):
        account = p.session.account['id']
        if account in self.cards.values():
            return ALREADY
        if self.cards.get(code) != 0:
            return WRONG
        if not self.world.bags.give_new(p, *CARD_GIFT):
            return 3
        self.cards[code] = account
        self.save()
        return ACTIVATED


def setup(world):
    world.invites = Invites(world)
    world.listen('login', world.invites.login)
    world.listen('level', world.invites.level)


@on(1334)
def recruiter(world, p, pkt):
    world.invites.set(p, pkt.get('II', 0x0C))


@on(1314)
def activate(world, p, pkt):
    p.send(Writer(1315).u16(0).u16(world.invites.card(p, pkt.cstr(0x0E, 33).strip())).build())


@command_('code', 'code   (makes an activation code)')
def _card(world, p, args, say):
    code = secrets.token_hex(8)
    world.invites.cards[code] = 0
    world.invites.save()
    say('Activation code: %s' % code)
