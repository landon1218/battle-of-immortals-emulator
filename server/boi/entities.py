"""Things that exist on a map."""
import itertools
import math
import random
import time

from . import attrs as A

_npc_ids = itertools.count(0x20000000)
_monster_ids = itertools.count(0x30000000)
K_SKILL, K_EMPTY = 2, (7, 0xFFFF, 0)          # hot key kinds


class Buff:
    __slots__ = ('id', 'level', 'ends', 'tick', 'next_tick', 'source', 'mods', 'charges', 'shield')

    def __init__(self, sid, level, ends, source=0, mods=None, tick=0):
        self.id, self.level, self.ends, self.source, self.mods, self.tick, self.next_tick = sid, level, ends, source, mods or {}, tick, 0.0
        self.charges = 0               # hits absorbed before the shield breaks
        self.shield = 0                # total damage absorbed before the shield breaks


class Entity:
    name = ''
    level = 1
    hp = max_hp = 1
    mp = max_mp = sp = max_sp = 0
    speed = 1.0
    dx, dy = 0.0, -1.0
    dead = False
    casting = None                     # token of the skill whose cast bar is running
    cast_skill = cast_on = None        # the skill itself and its target

    def __init__(self, eid, x, y):
        self.eid, self.x, self.y = eid, float(x), float(y)
        self.map = None
        self.buffs = {}

    def face(self, x, y):
        d = math.hypot(x - self.x, y - self.y)
        if d > 1e-3:
            self.dx, self.dy = (x - self.x) / d, (y - self.y) / d

    def distance(self, other):
        return math.hypot(other.x - self.x, other.y - self.y)


class Npc(Entity):
    def __init__(self, row):
        super().__init__(next(_npc_ids), row.x, row.y)
        self.npc_id, self.name, self.row_title = row.id, row.name, row.title.strip()


class Monster(Entity):
    def __init__(self, row, x, y):
        super().__init__(next(_monster_ids), x, y)
        self.row, self.monster_id, self.name, self.level = row, row.id, row.name, row.level
        self.home = (self.x, self.y)
        self.hp = self.max_hp = row.hp
        self.mp = self.max_mp = row.mp
        self.speed = row.walk_speed or 0.5
        self.hate = {}                 # entity id -> damage dealt
        self.path_to = None            # (x, y) currently walking to
        self.next_think = random.uniform(0, 8)
        self.next_attack = self.next_step = 0.0
        self.next_special = time.monotonic() + random.uniform(4, 10)
        self.aggressive = row.aggressive
        self.respawn_at, self.respawn_ms = 0.0, row.respawn_ms
        self.strolls = True            # walks around its place while nothing happens
        self.returning = False
        self.summoned = False          # does not respawn
        self.still = False             # a building: never walks or attacks


def default_hotkeys(profession):
    """What the client itself would set: normal attack and the first class skills."""
    from .skills import CLASS_ATTACK, DEFAULT_KEYS
    keys = [(K_SKILL, i, 1) for i in (CLASS_ATTACK[profession], *DEFAULT_KEYS[profession])]
    return keys + [K_EMPTY] * (34 - len(keys))


class Player(Entity):
    """The live side of a role. `role` is the database row; to_role() writes live state back."""
    def __init__(self, session, role):
        s = role['state']
        super().__init__(role['id'], s['x'], s['y'])
        self.session, self.role = session, role
        self.name, self.profession, self.sex = role['name'], role['profession'], role['sex']
        self.looks, self.map_id = s['looks'], s['map']
        self.attrs = {int(k): v for k, v in s['attrs'].items()}
        self.skills = {int(k): v for k, v in s.get('skills', {}).items()}
        self.hotkeys = [tuple(h) for h in s.get('hotkeys', [])]
        if all(h == K_EMPTY for h in self.hotkeys):
            self.hotkeys = default_hotkeys(self.profession)
        self.equipment = {int(k): v for k, v in s.get('equipment', {}).items()}
        self.bags = {tuple(map(int, k.split(':'))): v for k, v in s.get('bags', {}).items()}
        self.bag_sizes = s.get('bag_sizes', [20, 20, 20, 40])
        self.title, self.titles = s.get('title', 0), set(s.get('titles', []))
        self.title_name, self.prefix = '', (0, 0, 0)      # name inside the title; (prefix id, end, shown)
        self.guild_id, self.guild_name = 0, ''
        self.speed = 4.6
        self.visible = {}              # entity id -> entity the client currently knows
        self.ready = False             # client finished loading the map
        self.moving = False
        self.reported = False          # it sent a 1184 and waits for the 1304 that allows the next
        self.points = {int(k): v for k, v in s.get('points', {}).items()}      # spent free attribute points
        self.auto, self.auto_gap, self.moving = None, 0.0, False       # whom the client asked to keep hitting, distance at the last step
        self.auto_since = 0.0          # when the client asked for it
        self.cooldowns = {}            # skill id -> monotonic time it is ready again
        self.relic = self.relic_level = 0      # what it wears (systems/relics.py)
        self.cooldown_rate = {}        # skill id -> factor on its cooldown (systems/cosmos.py)
        self.attack_speed, self.next_regen = 1.0, 0.0
        self.sitting = False
        self.led_by = 0                # party leader this player walks behind (systems/team_extras.py)
        self.team, self.duel, self.pk_mode, self.pk_protect, self.trade = None, 0, 0, 0, None
        self.pets, self.pet, self.last_target = s.get('pets', []), None, None      # owned records, the one outside, what it helps against
        self.mounts, self.riding, self.ride_speed = s.get('mounts', []), 0, 0
        self.invites = {}              # open questions: kind -> entity id of who asked
        self.friends = {int(k): v for k, v in s.get('friends', {}).items()}     # role id -> relation bits
        self.blocked = {int(k): v for k, v in s.get('blocked', {}).items()}     # role id -> name
        self.gm, self.next_world_chat, self.guild, self.sent = 0, 0.0, None, 0
        self.item_cooldowns = {}       # cooldown group -> monotonic time
        self.greeted, self.move_credit, self.move_time = False, 6.0, time.monotonic()
        self.quests = {int(k): v for k, v in s.get('quests', {}).items()}      # active: {'state', 'counts', 'started'}
        self.quests_done = {int(k): v for k, v in s.get('quests_done', {}).items()}     # id -> [times, last finished]
        self.stall = None              # stall.Stall while vending
        self.vehicle = None            # guild_domain.Vehicle being driven
        self.buyback = []              # items sold in this session
        self.npc_marks = {}            # npc entity -> quest mark last sent
        self.vars = s.get('vars', {})  # small persistent values of other systems
        self.in_portal = True          # so arriving inside a portal does not bounce back

    # the fighter fields are views on the attribute table
    level = property(lambda s: s.attrs.get(A.LEVEL, 1))
    field_level = property(lambda s: s.attrs.get(A.FIELD_LEVEL, 0))
    hp = property(lambda s: s.attrs.get(A.HP, 1), lambda s, v: s.attrs.__setitem__(A.HP, v))
    mp = property(lambda s: s.attrs.get(A.MP, 0), lambda s, v: s.attrs.__setitem__(A.MP, v))
    sp = property(lambda s: s.attrs.get(A.SP, 0), lambda s, v: s.attrs.__setitem__(A.SP, v))
    max_hp = property(lambda s: s.attrs.get(A.MAX_HP, 1))
    max_mp = property(lambda s: s.attrs.get(A.MAX_MP, 1))
    max_sp = property(lambda s: s.attrs.get(A.MAX_SP, 0))

    def to_role(self):
        s = self.role['state']
        s.update(x=self.x, y=self.y, map=self.map_id, attrs=self.attrs, skills=self.skills, hotkeys=self.hotkeys, equipment=self.equipment,
                 bags={'%d:%d' % k: v for k, v in self.bags.items()}, bag_sizes=self.bag_sizes, title=self.title, titles=sorted(self.titles), points=self.points,
                 pets=self.pets, mounts=self.mounts, friends=self.friends, blocked=self.blocked, quests=self.quests, quests_done=self.quests_done, vars=self.vars)
        self.role['profession'], self.role['sex'], self.role['level'] = self.profession, self.sex, self.level
        return self.role

    def blocked_names(self):
        return self.blocked.values()

    def send(self, pkt):
        self.sent += 1
        self.session.send(pkt)
