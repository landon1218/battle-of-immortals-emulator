"""Quests, driven by the client's own quest files (re/quests.json, 2551 records).

Conditions, targets and rewards are the original data. Where an item or summoned boss came from was decided by
server scripts we do not have, so Sources works it out from the hint text: linked monsters drop the item, NPCs
named in "buy ... from" sell it, and "(x, y)" is the place where it is found or the boss appears."""
import datetime
import logging
import random
import re
import time
from functools import cache, cached_property

from . import attrs as A
from . import dungeon_data
from . import packets as P
from . import stats
from .data import DATA
from .real import REAL
from .entities import Monster, Npc
from .bags import uses
from .handlers import on
from .quest_starts import ATLAS, BY_ITSELF, Starts
from .wire import Writer

log = logging.getLogger('quests')
CAN_ACCEPT, CAN_FINISH, ACTIVE, FAILED = 0, 1, 2, 3
NOWHERE, CITIES = (0, 2), (475,)          # quests of map 2, the closed Atlantis Ruins, count wherever the player hunts
MARK_FINISH, MARK_ACCEPT, MARK_ACTIVE = 1, 4, 16           # bits of 11514 (renderer 0x5627A0)
MAX_ACTIVE = 40
BOARD = set()                  # quests taken from a window of their own (guild tavern), whoever is near
GATES = []                     # fn(world, player, quest) -> 0 or a result code: conditions of other systems
TALK_RANGE = 16.0
# 11507 / 11509 result codes, texts TaskAcceptResult%d and TaskFinishResult%d
OK, LIST_FULL, FAIL, NEED_QUEST, WRONG_TIME, NEEDS, NO_ITEMS, NO_COINS, WRONG_CLASS, WRONG_SEX, BAG_FULL = 0, 1, 2, 3, 4, 5, 6, 7, 16, 21, 22
_LINK = re.compile(r'\{\w[^{}\[\]]*\[(\d+)\]')
_PLACE = re.compile(r'\((\d{1,3}), ?(\d{1,3})\)')


SCRIPT_DUNGEONS = dict.fromkeys(range(1711, 1717), 'manor')          # "check out the truth of Okula's invitation"
SCRIPT_EXP, SCRIPT_COINS = .012, 120          # pay of quests whose window says "???" (Reward_Script): share of the next level, coins per level
HUNT = 30          # kills for "kill the target enemy until ..." quests whose count only the server knew


class Quest:
    """Read-only view of one record."""

    def __init__(self, qid, d):
        self.id, self.d, self.text = qid, d, d.get('Text') or {}
        self.name = self.text.get('Name') or 'Quest %d' % qid
        self.accept_npc, self.finish_npc = d.get('Accept_NpcID', 0), d.get('Complete_NpcID', 0)
        self.level, self.max_level = (list(d.get('Accept_Level') or [1, 200]) + [0, 0])[:2]
        self.profession, self.sex = d.get('Accept_Profession', 0), d.get('Accept_Sex', 0)
        self.before = (d.get('Accept_PreTask') or [0])[0]
        if self.before == qid:             # two records name themselves
            self.before = 0
        self.closed = bool(d.get('Base_Close')) or self.name.startswith('N/A')
        self.repeat, self.per_day = d.get('Base_CanBeRepeat', 0), d.get('Base_MaxComTimes', 0)
        self.weekdays = d.get('Accept_WeekDaily', 0)
        self.can_cancel = d.get('Base_CanBeCancel', 1)
        self.map = d.get('Base_BelongMapID', 0)
        self.targets = [tuple(d.get('Complete_Monster%d' % i) or (0, 0)) for i in (1, 2, 3)]
        self.needs = self.pairs('Complete_NeedItem%d', range(1, 6))
        self.given = [p for k in ('Base_Item', 'Base_Item2', 'Base_Item3', 'Base_Item4') for p in [d.get(k)] if p and p[0]]
        self.cost_items = [p for k in ('Accept_NeedItem', 'Accept_NeedItem2', 'Accept_NeedItem3', 'Accept_NeedItem4') for p in [d.get(k)] if p and p[0]]
        self.pet = d.get('Complete_PetSlkID', 0)
        self.area = d.get('Complete_Map') if (d.get('Complete_Map') or [0])[0] else None
        rl = d.get('Complete_RoleLevel', 0)
        self.reach_level = 0 if rl > stats.MAX_LEVEL else rl
        self.pay, self.wait = d.get('Complete_RoleMoney', 0), d.get('Complete_WaitSecond', 0)
        self.time_limit = d.get('Failed_TimeLimit', 0)
        self.exp, self.money = d.get('Reward_Success_Exp', 0), d.get('Reward_Success_Money', 0)
        self.rewards = self.pairs('Reward_Success_Item%d', range(1, 10))
        self.scripted = bool(d.get('Reward_Script')) and not self.exp and not self.money
        self.untold_coins = bool(d.get('Reward_Script')) and not self.money              # the window shows "Coins ???"
        self.next, self.title, self.prestige = d.get('Reward_Success_TaskID', 0), d.get('Reward_Success_Title', 0), d.get('Reward_Success_Prestige') or [0, 0]
        self.type, self.mode = d.get('Base_Type', 0), d.get('Accept_Mode', 0)
        self.hours = d.get('Accept_Time') or [0, 0]          # minutes of the day
        self.escort, self.escort_to = d.get('Complete_ProtectNpcID', 0), d.get('Complete_MonsMap') or [0] * 5
        self.need_buff, self.need_field = (d.get('Complete_Buff') or [0])[0], d.get('Complete_FieldLevel', 0)
        self.goto = d.get('Reward_Success_Map') or [0, 0, 0]
        self.failure = {'exp': d.get('Reward_Failed_Exp', 0), 'money': d.get('Reward_Failed_Money', 0), 'next': d.get('Reward_Failed_TaskID', 0),
                        'items': self.pairs('Reward_Failed_Item%d', range(1, 11)), 'title': d.get('Reward_Failed_Title', 0)}
        self.visits, self.hunt, self.dungeon = (), 0, SCRIPT_DUNGEONS.get(qid, '')
        if not self.has_goal and not self.finish_npc and not self.dungeon:          # a server script watched over these
            self.visits = tuple(dict.fromkeys(n for n in self.links if n in DATA.npcs))
            self.hunt = 0 if len(self.visits) > 1 else HUNT
        self.closed = self.closed or bool(self.accept_npc and self.accept_npc not in DATA.npcs or self.finish_npc and self.finish_npc not in DATA.npcs)
        self.field_exp, self.guild_offer = d.get('Reward_Success_FieldValue', 0), d.get('Reward_Success_GuildOffer', 0)

    def pairs(self, key, numbers):
        return [tuple(p) for i in numbers if (p := self.d.get(key % i)) and p[0] and p[1]]

    @property
    def has_goal(self):
        return bool(any(t[0] for t in self.targets) or self.pet or self.needs or self.area or self.reach_level or self.pay or self.wait
                    or self.escort or self.need_buff or self.need_field or self.visits or self.hunt or self.dungeon)

    @cached_property
    def words(self):
        return ' '.join(self.text.get(k) or '' for k in ('Hint', 'Direct', 'Undone', 'NpcDialog', 'Intro'))

    @cached_property
    def links(self):
        return list(dict.fromkeys(int(x) for x in _LINK.findall(self.words)))

    @cached_property
    def places(self):
        """[(map, x, y)] from the hint; the map is one the hint names, else the quest's own."""
        pts = [(float(x), float(y)) for x, y in _PLACE.findall(self.text.get('Hint') or '')]
        if not pts:
            return []
        hint = self.text.get('Hint') or ''
        named = max((i for i, n in DATA.maps.items() if n and len(n) > 4 and n in hint), key=lambda i: (i == self.map, len(DATA.maps[i])), default=self.map)
        return [(named, x, y) for x, y in pts]


class Sources:
    """Where quest items come from; see the module docstring."""

    def __init__(self, quests):
        self.drops = {}                # monster name -> {quest id: {item id}}
        self.sold = {}                 # npc id -> [item id]
        self.found = {}                # quest id -> [item id] found at Quest.places
        self.anywhere = {}             # quest id -> [item id] from any monster of the quest's map
        self.summons = {}              # quest id -> [monster id] that appear at Quest.places
        spawned = {DATA.monsters[m].name for v in DATA.monster_points.values() for m, _, _ in v if m in DATA.monsters}
        spawned |= {DATA.monsters[m].name for d in dungeon_data.ALL for _, g, b, _ in d.modes.values() for m in [*g, *b, *d.nodes]}
        rewards = {i for q in quests.values() for i, _ in q.rewards} | {i for q in quests.values() for i, _ in q.given}
        for q in quests.values():
            beasts = [m for m in q.links if m in DATA.monsters]
            shops = [n for n in q.links if n in DATA.npcs] if re.search(r'\b(buy|bought|purchase)', q.words, re.I) else []
            own = {i for i, _ in q.given}
            for item, _ in q.needs:
                if item in own:
                    continue
                if beasts:
                    for m in beasts:
                        self.drops.setdefault(DATA.monsters[m].name, {}).setdefault(q.id, set()).add(item)
                elif shops:
                    for n in shops:
                        self.sold.setdefault(n, []).append(item)
                elif item not in rewards:
                    (self.found if q.places else self.anywhere).setdefault(q.id, []).append(item)
            for m, _ in q.targets:
                if m in DATA.monsters and DATA.monsters[m].name not in spawned:
                    self.summons.setdefault(q.id, []).append(m)
            if beasts and q.needs and not any(DATA.monsters[m].name in spawned for m in beasts):
                self.summons.setdefault(q.id, []).extend(m for m in beasts[:1] if DATA.monsters[m].kind != 'building')


@cache
def catalogue():
    quests = {i: Quest(i, d) for i, d in DATA.quests.items()}
    sources, starts = Sources(quests), Starts(quests)
    sources.sold.setdefault(ATLAS, []).extend(starts.scrolls)              # "Players can buy quests" (Activity.slk 61)
    return quests, sources, starts


class Quests:
    def __init__(self, world):
        self.world = world
        self.all, self.sources, self.starts = catalogue()
        self.by_giver, self.by_taker = {}, {}
        for q in self.all.values():
            self.by_giver.setdefault(q.accept_npc, []).append(q)
            self.by_taker.setdefault(q.finish_npc, []).append(q)
        self.next_check = 0
        for name, fn in (('map', self.entered_map), ('kill', self.killed), ('item', self.item_changed), ('level', self.recheck), ('status', self.recheck), ('death', self.died), ('tick', self.tick), ('login', self.begin), ('dungeon', self.cleared), ('level', self.begin), ('leave', self.left)):
            world.listen(name, fn)

    @cache
    def sources_of_rewards(self):
        """Items another quest hands out, as start gift or reward."""
        return {i for q in self.all.values() if not q.closed for i, _ in q.rewards + q.given}

    # -- conditions
    @staticmethod
    def day():
        return datetime.date.today().isoformat()

    @staticmethod
    def today(p, ids):
        """How often any of these quests was finished today."""
        now = datetime.date.today()
        return sum(d[2] for i in ids if (d := p.quests_done.get(i)) and datetime.date.fromtimestamp(d[1]) == now)

    def begin(self, p, *_):
        """Accept_Mode 3: these start by themselves (every tenth level of the scenario, mostly)."""
        for q in self.starts.auto:
            if self.refusal(p, q) == OK:
                self.accept(p, q)

    def refusal(self, p, q):
        """0 when the quest may be accepted, else the result code."""
        if q.closed or q.id in p.quests:
            return FAIL
        done = p.quests_done.get(q.id)
        if done:
            today = datetime.date.fromtimestamp(done[1]) == datetime.date.today()
            if not q.repeat or today and done[2] >= max(1, q.per_day or 20):
                return FAIL
        if len(p.quests) >= MAX_ACTIVE:
            return LIST_FULL
        if p.level < q.level or q.max_level and p.level > q.max_level or q.d.get('Accept_FieldLevel', 0) > p.field_level:
            return NEEDS
        if q.before and q.before not in p.quests_done:
            return NEED_QUEST
        if q.profession and q.profession != p.profession:
            return WRONG_CLASS
        if q.sex and q.sex - 1 != p.sex:
            return WRONG_SEX
        if q.weekdays and not q.weekdays >> datetime.date.today().isoweekday() & 1:
            return WRONG_TIME
        if q.hours[1]:
            t = time.localtime()
            if not q.hours[0] <= t.tm_hour * 60 + t.tm_min <= q.hours[1]:
                return WRONG_TIME
        if q.d.get('Accept_Title') and q.d['Accept_Title'] not in p.titles:
            return NEEDS
        rep = q.d.get('Accept_Prestige') or [0, 0]
        if rep[0] and p.vars.get('prestige', {}).get(str(rep[0]), 0) < rep[1]:
            return NEEDS
        if any(self.world.bags.count(p, i) < n for i, n in q.cost_items):
            return NO_ITEMS
        return next((code for gate in GATES if (code := gate(self.world, p, q))), OK)

    def complete(self, p, q):
        s = p.quests.get(q.id)
        if not s or s['state'] == FAILED:
            return False
        return bool(s.get('forced')) or all(not t or s['counts'][i] >= n for i, (t, n) in enumerate(q.targets)) and all(self.world.bags.count(p, i) >= n for i, n in q.needs) \
            and (not q.area and not q.escort and not q.dungeon or s.get('there')) and len(s.get('seen', ())) >= len(q.visits) and s.get('hunted', 0) >= q.hunt and p.field_level >= q.need_field and (not q.need_buff or q.need_buff in p.buffs) and (not q.pet or any(d['type'] == q.pet for d in p.pets)) and p.level >= q.reach_level and p.attrs.get(A.COINS, 0) >= q.pay and time.time() >= s['started'] + q.wait

    def state_packet(self, p, ids, quiet=False):
        """11513: {quest, state, u16 seconds left, u8, u8, counters}"""
        w = Writer(11513).u8(1 if quiet else 0).u8(len(ids))
        for i in ids:
            s, q = p.quests[i], self.all[i]
            left = max(0, int(s['started'] + q.time_limit - time.time())) if q.time_limit else 0
            w.u16(i).u8(s['state']).u16(min(left, 0xFFFF)).u8(0).u8(0)
            for c in s['counts']:
                w.u8(min(c, 255))
        return w.build()

    def update(self, p, q, force=False):
        """Recompute one quest's state after something changed; tells the client when it did."""
        s = p.quests.get(q.id)
        if not s or s['state'] == FAILED:
            return
        new = CAN_FINISH if self.complete(p, q) else ACTIVE
        if new != s['state'] or force:
            changed, s['state'] = new != s['state'], new
            p.send(self.state_packet(p, [q.id]))
            if changed:
                self.marks(p)
                if new == CAN_FINISH and not q.finish_npc:
                    self.finish(p, q)

    # -- actions
    def accept(self, p, q, npc=0):
        code = self.refusal(p, q)
        if not code and q.given and not self.world.bags.fits(p, q.given):
            code = BAG_FULL
        if not code:
            for i, n in q.cost_items:
                self.world.bags.take(p, i, n)
            p.quests[q.id] = {'state': ACTIVE, 'counts': [0, 0, 0], 'started': int(time.time())}
            self.world.emit('quest accepted', p, q)
            for i, n in q.given:
                self.world.bags.give_new(p, i, n, 6)
            if q.need_buff and not any(DATA.item(i) and DATA.item(i).status[0] for i, _ in q.given):
                from .skills import BOOK
                st = BOOK.status(q.need_buff, 1)
                if st:
                    self.world.combat.add_status(p, p, st)
            if q.escort:
                self.bring(p, q)
        p.send(Writer(11507, p.eid).u16(q.id).u32(npc).u8(code).build())
        if not code:
            self.update(p, q, force=True)
            self.marks(p)
            self.arrive(p)
        return code

    def finish(self, p, q, npc=0):
        code = OK
        items = [(i, n) for i, n in q.rewards if (info := DATA.item(i)) and (not info.is_gear or info.class_mask >> p.profession & 1 and info.sex in (p.sex, 255))]
        if not self.complete(p, q):
            code = 2
        elif not self.world.bags.fits(p, items):
            code = 1
        p.send(Writer(11509, p.eid).u32(p.eid).u32(npc).u8(code).u16(q.id).raw(bytes(16)).build())
        if code:
            return code
        del p.quests[q.id]
        now, old = int(time.time()), p.quests_done.get(q.id, [0, 0, 0])
        today = datetime.date.fromtimestamp(old[1]) == datetime.date.today()
        p.quests_done[q.id] = [old[0] + 1, now, old[2] + 1 if today else 1]
        for i, n in q.needs + q.given:
            self.world.bags.take(p, i, min(n, self.world.bags.count(p, i)))
        if q.pay:
            self.world.events.add(p, A.COINS, -q.pay)
        if q.money:
            self.world.events.add(p, A.COINS, q.money)
        for i, n in items:
            self.world.bags.give_new(p, i, n)
        if q.prestige[0]:
            self.world.events.add_reputation(p, *q.prestige)
        if q.title:
            self.world.emit('title', p, q.title)
        self.world.emit('quest', p, q)
        if not self.world.scripts.reward(p, q) and q.scripted:
            self.world.events.gain_exp(p, int(stats.exp_to_next(p.level) * SCRIPT_EXP))
        if q.untold_coins:
            self.world.events.add(p, A.COINS, SCRIPT_COINS * p.level)
        self.world.events.gain_exp(p, q.exp)
        if q.next in self.all:
            self.accept(p, self.all[q.next])
        self.begin(p)
        self.dismiss(p, q)
        self.marks(p)
        if any(q.goto) and q.goto[0] in DATA.maps:                     # [0, 0, 0] means "stay here", although map 0 exists
            self.world.teleport(p, *map(float, q.goto))                # world units: 155, 106, 255 is beside the coffins there
        return OK

    def fail(self, p, q):
        """Out of time, dead or without the one to protect. Some quests pay even then, or go on with another one."""
        s = p.quests.get(q.id)
        if not s or s['state'] == FAILED:
            return
        s['state'] = FAILED
        p.send(self.state_packet(p, [q.id]))
        self.dismiss(p, q)
        f = q.failure
        if f['money']:
            self.world.events.add(p, A.COINS, f['money'])
        for i, n in f['items']:
            self.world.bags.give_new(p, i, n)
        if f['title']:
            self.world.emit('title', p, f['title'])
        self.world.events.gain_exp(p, f['exp'])
        if f['next'] in self.all:
            del p.quests[q.id]
            p.send(Writer(11511, p.eid).u8(0).u16(q.id).build())
            self.accept(p, self.all[f['next']])
        self.marks(p)

    # -- escorts
    def bring(self, p, q):
        row = DATA.monsters.get(q.escort)
        if row and p.map:
            e = p.map.spawn_group(row, p.x + 1.5, p.y + 1.5, 1)[0]
            e.summoned, e.escort_of, e.aggressive, e.next_think = True, p, False, float('inf')
            p.quests[q.id]['escort'] = e.eid

    def dismiss(self, p, q):
        p.quests.get(q.id, {}).pop('escort', None)
        keep = {s.get('escort') for s in p.quests.values()}
        for e in list(p.map.monsters.values()) if p.map else ():
            if getattr(e, 'escort_of', None) is p and e.eid not in keep:
                p.map.remove(e)

    def lead(self, p, q, s):
        """The protected one walks behind the player; the quest is done at the marked place and lost when it dies."""
        e = p.map.monsters.get(s.get('escort'))
        if not e:
            if s.get('escort') and s.get('on') == p.map_id:            # it was here and is gone
                return self.fail(p, q)
            self.bring(p, q)                                           # the player changed the map: it follows
            s['on'] = p.map_id
            return
        s['on'] = p.map_id
        if e.distance(p) > 3 and not e.path_to:
            k = 1 - 2 / e.distance(p)
            p.map.walk(e, e.x + (p.x - e.x) * k, e.y + (p.y - e.y) * k, max(4.0, p.speed))
        m, x0, y0, x1, y1 = q.escort_to
        if (not m or m == p.map_id) and min(x0, x1) - 1 <= e.x / 2.56 <= max(x0, x1) + 2 and min(y0, y1) - 1 <= e.y / 2.56 <= max(y0, y1) + 2:
            s['there'] = 1
            self.update(p, q)

    def left(self, p):
        for i in list(p.quests):
            if self.all[i].escort:
                self.dismiss(p, self.all[i])
            if self.all[i].d.get('Failed_PlayerOffline'):
                p.quests[i]['state'] = FAILED

    def cancel(self, p, q):
        ok = q.id in p.quests and q.can_cancel
        p.send(Writer(11511, p.eid).u8(0 if ok else 1).u16(q.id).build())
        if ok:
            del p.quests[q.id]
            for i, n in q.given:
                self.world.bags.take(p, i, min(n, self.world.bags.count(p, i)))
            self.marks(p)
            self.dismiss(p, q)

    # -- NPC side
    def offers(self, p, npc_id):
        """[(quest, state)] the dialogue of this NPC lists."""
        out = [(q, p.quests[q.id]['state']) for q in self.by_taker.get(npc_id, ()) if q.id in p.quests]
        out.sort(key=lambda e: e[1])
        return out + [(q, CAN_ACCEPT) for q in self.by_giver.get(npc_id, ()) if q.accept_npc and self.refusal(p, q) == OK] \
            + [(q, CAN_ACCEPT) for q in self.starts.offered(self.world, p, npc_id)]

    def mark(self, p, npc):
        states = [s for _, s in self.offers(p, npc.npc_id)]
        m = MARK_FINISH if CAN_FINISH in states else MARK_ACCEPT if CAN_ACCEPT in states else MARK_ACTIVE if ACTIVE in states else 0
        if p.npc_marks.get(npc.eid, 0) != m:
            p.npc_marks[npc.eid] = m
            p.send(Writer(11514).u32(npc.npc_id).u8(m).build())        # the table id, unlike every other NPC packet

    def marks(self, p):
        for e in list(p.visible.values()):
            if isinstance(e, Npc):
                self.mark(p, e)

    # -- progress
    def entered_map(self, p):
        for i in [i for i in p.quests if i not in self.all]:
            del p.quests[i]
        ids = list(p.quests)
        for k in range(0, len(ids), 100):
            p.send(self.state_packet(p, ids[k:k + 100], quiet=True))
        self.marks(p)

    def recheck(self, p, *_):
        for i in list(p.quests):
            if i in p.quests:
                self.update(p, self.all[i])
        self.marks(p)

    def item_changed(self, p, item_id):
        for i in list(p.quests):
            if i in p.quests and any(n == item_id for n, _ in self.all[i].needs):
                self.update(p, self.all[i])

    def cleared(self, p, key, mode):
        for i in list(p.quests):
            if self.all[i].dungeon == key:
                p.quests[i]['there'] = 1
                self.update(p, self.all[i])

    def killed(self, p, mo):
        for i in list(p.quests):
            q, s = self.all[i], p.quests.get(i)
            if s and q.hunt and abs(mo.level - p.level) <= 15 and s['state'] == ACTIVE:
                s['hunted'] = s.get('hunted', 0) + 1
                self.update(p, q)
                if s['hunted'] % 10 == 0:
                    p.send(P.system_text('%s: %d of %d' % (q.name.strip(), s['hunted'], q.hunt)))
            for k, (target, n) in enumerate(q.targets):
                if s and target and s['counts'][k] < n and (target == mo.monster_id or target in DATA.monsters and DATA.monsters[target].name.strip() == mo.name.strip()
                                                            or target < 0 and abs(mo.level - p.level) <= -target):       # -15: any within 15 levels
                    s['counts'][k] += 1
                    self.update(p, q, force=True)

    def died(self, p, killer):
        for i, s in list(p.quests.items()):
            if self.all[i].d.get('Failed_RoleDead') and s['state'] != FAILED:
                self.fail(p, self.all[i])

    def missing(self, p, q, item_id):
        return max(0, dict(q.needs).get(item_id, 0) - self.world.bags.count(p, item_id))

    def drops(self, p, mo):
        """Quest items a killed or gathered monster carries for this player."""
        out, sure = [], mo.row.kind in ('collection', 'boss') or mo.row.rank >= 5
        known = {}
        for qid, item, chance in REAL.drops['quests'].get(mo.monster_id, ()):      # the original chances
            if qid in p.quests:
                known[item] = max(chance, known.get(item, 0))
                if self.missing(p, self.all[qid], item) and random.randrange(10000) < chance:
                    out.append(item)
        for qid, items in self.sources.drops.get(mo.name, {}).items():
            if qid in p.quests:
                out += [i for i in items if i not in known and self.missing(p, self.all[qid], i) and (sure or random.random() < .6)]
        for qid in p.quests:
            q = self.all[qid]
            if q.id in self.sources.anywhere and q.map in (mo.map.id, 0, 475) and abs(mo.level - max(1, q.level)) <= 15:
                out += [i for i in self.sources.anywhere[qid] if i not in known and self.missing(p, q, i) and random.random() < .25]
        return [it for i in dict.fromkeys(out) if (it := self.world.new_item(i, 1))]

    def arrive(self, p):
        """Places: marked areas, found items and summoned targets."""
        for qid in list(p.quests):
            q, s = self.all[qid], p.quests.get(qid)
            if not s or s['state'] != ACTIVE:
                continue
            if q.area and not s.get('there') and q.area[0] == p.map_id:
                x0, x1 = sorted((q.area[1], q.area[3]))
                y0, y1 = sorted((q.area[2], q.area[4]))
                if x0 * 2.56 - 2 <= p.x <= (x1 + 1) * 2.56 + 2 and y0 * 2.56 - 2 <= p.y <= (y1 + 1) * 2.56 + 2:
                    s['there'] = 1
                    self.update(p, q)
            for n in q.visits:
                r = DATA.npcs[n]
                if r.map == p.map_id and (r.x - p.x) ** 2 + (r.y - p.y) ** 2 < 100 and n not in s.setdefault('seen', []):
                    s['seen'].append(n)
                    p.send(P.system_text('%s: %d of %d' % (q.name.strip(), len(s['seen']), len(q.visits))))
                    self.update(p, q)
            near = [(x, y) for m, x, y in q.places if m == p.map_id and (p.x - x) ** 2 + (p.y - y) ** 2 < 144]
            if near:
                for i in self.sources.found.get(qid, ()):
                    if self.missing(p, q, i) and time.time() >= s.get('found', 0):
                        s['found'] = int(time.time()) + 4
                        self.world.bags.give_new(p, i, 1, 6)
            self.summon(p, q, s, near)

    def summon(self, p, q, s, near):
        """Bring in a target that has no spawn point: at the hinted place, or near a player on the quest's map."""
        for m in self.sources.summons.get(q.id, ()):
            k = next((k for k, t in enumerate(q.targets) if t[0] == m), None)
            left = q.targets[k][1] - s['counts'][k] if k is not None else sum(self.missing(p, q, i) for i, _ in q.needs)
            home = q.map == p.map_id or q.map in NOWHERE and p.map.key is None and p.map_id not in CITIES
            if left <= 0 or not near and (q.places or not home):
                continue
            alive = sum(e.monster_id == m for e in p.map.monsters.values())
            want = min(4, left)
            if alive < want:
                x, y = near[0] if near else (p.x + random.uniform(-14, 14), p.y + random.uniform(-14, 14))
                for e in p.map.spawn_group(DATA.monsters[m], *p.map.grid.nearest_free(x, y), want - alive):
                    e.summoned = True

    def tick(self, now):
        if now < self.next_check:
            return
        self.next_check = now + 1
        for p in list(self.world.players.values()):
            if not p.ready or p.dead:
                continue
            self.arrive(p)
            for qid in list(p.quests):
                q, s = self.all[qid], p.quests.get(qid)
                if s and q.time_limit and s['state'] != FAILED and time.time() > s['started'] + q.time_limit:
                    self.fail(p, q)
                elif s and (q.wait or q.need_buff or q.need_field) and s['state'] == ACTIVE:
                    self.update(p, q)
                if s and q.escort and s['state'] == ACTIVE and qid in p.quests:
                    self.lead(p, q, s)


def near_npc(p, npc_id):
    """The NPC with this table id next to the player."""
    return next((n for n in p.map.npcs.values() if n.npc_id == npc_id and p.distance(n) <= TALK_RANGE), None)


@on(11502)
def acceptable(world, p, pkt):
    ids = [q.id for q in world.quests.all.values() if q.accept_npc and q.level >= p.level - 15 and world.quests.refusal(p, q) == OK][:100]
    p.send(Writer(11503).u8(0).u16(0).u8(len(ids)).put('%dH' % len(ids), *ids).build())


@on(11506)
def accept(world, p, pkt):
    q = world.quests.all.get(pkt.get('H', 0x0C))
    if not q:
        return
    giver = q.accept_npc or world.quests.starts.giver.get(q.id)
    npc = near_npc(p, giver) if giver else None
    if giver and (not npc or q.id not in [o.id for o, _ in world.quests.offers(p, giver)]) or not giver and q.id not in BOARD and (q.mode != BY_ITSELF or not q.has_goal):
        p.send(Writer(11507, p.eid).u16(q.id).u32(0).u8(FAIL).build())
        return
    world.quests.accept(p, q, npc.eid if npc else 0)


@on(11508)
def finish(world, p, pkt):
    q = world.quests.all.get(pkt.get('H', 0x0C))
    npc = q and near_npc(p, q.finish_npc)
    if q and q.id in p.quests and (npc or not q.finish_npc):
        world.quests.finish(p, q, npc.eid if npc else 0)


@on(11510)
def cancel(world, p, pkt):
    q = world.quests.all.get(pkt.get('H', 0x0C))
    if q:
        world.quests.cancel(p, q)


@uses
def scroll(world, p, it, info, target):
    """Items that say "Right-click to obtain the quest"."""
    q = world.quests.starts.scrolls.get(info.id)
    if not q or world.quests.accept(p, q) != OK:
        return False
    world.bags.take(p, info.id, 1)
    return True
