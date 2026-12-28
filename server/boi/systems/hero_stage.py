"""Hero statues: the best of the realm stand in Atlantis with their own look.

S>C 1046 with flags NPC | 0x80 | 0x100 (0x6FF2F0): npc block, 4 x u32 look, equipment block, u16 class, u8 sex, u8 pose, u8 effect, u8 1 = set up by
         the hero: shows the look instead of the crystal (0x57B1E0) and costs coins from now on, u8 kind 30-44, str second line
C>S 23302 (13) u8 kind @0C: clicked statue (0x74E3A0) -> 23309 (0x78E3B0): u16 level @0C, u8 class @0E, name[15] @0F, motto[128] @1E, u8 own statue @9E,
         u8 kind @A3, u32 role @A5, u32 @A9, u32 clan rank @AD, clan name @B1. Kind 43 shows the clan instead of level and class
C>S 23303 (143) u8 pose 0-4 @0C, u8 effect 0-2 @0D, motto[128] @0E, u8 kind @8E: the hero changes the statue (0x78E930)
         -> 23310 stream (0x6B68A0): u16 level, u8 class, u32 role, u8 kind, u32, u32, u8 changed before, u8 sex, 4 x u32 look, u8 pose, u8 effect,
         name[15], motto[128], equipment block, u32 title, str second line

The first change is free, later ones cost 50,000 coins (texts eUI_HeroStage_Set_*). Nine NPC rows of Atlantis are the pedestals ("Hero Altar"); empty ones
show a crystal. Their names and the texts eUI_HeroStage_History_0-14 say whom they honour. The kinds 35-37 (riches), 41-43 (guilds, clans) have no
pedestal in this client. How often the heroes are chosen, and that nobody below MIN_LEVEL is, are our own values."""
import logging
import time

from .. import attrs as A
from .. import packets as P
from ..handlers import on
from ..social import fixed, text
from ..wire import Writer

log = logging.getLogger('heroes')
MAP = 475
# kind -> (npc, class or place in the level ranking)
ALTARS = {30: (2175, 'class', 1), 31: (2179, 'class', 5), 32: (2177, 'class', 3), 33: (2178, 'class', 4), 34: (2176, 'class', 2), 44: (714, 'class', 6),
          38: (2172, 'level', 1), 39: (2173, 'level', 2), 40: (2174, 'level', 3)}
PRICE, REFRESH = 50000, 1800.0
MIN_LEVEL = 30


def snapshot(e):
    """1046 of a pedestal with a hero on it."""
    h = e.hero
    w = P._base(Writer(1046, e.eid), P.F_NPC | P.F_CUSTOM_NPC | P.F_STATUE, e).u32(e.npc_id).u8(0).u8(0)
    look_block(w, h)
    s = h['stage']
    return w.u16(h['prof']).u8(h['sex']).u8(s.get('pose', 0)).u8(s.get('effect', 0)).u8(1 if s.get('changed') else 0).u8(e.kind).string(h['line']).build()


def look_block(w, h):
    for v in h['looks']:
        w.u32(v)
    equipment(w, h)


class _Wearer:
    """What packets._equipment needs from a player."""

    def __init__(self, h):
        self.equipment, self.vars = h['equipment'], {}


def equipment(w, h):
    return P._equipment(w, _Wearer(h))


class Stage:
    def __init__(self, world):
        self.world, self.statues, self.next = world, {}, 0.0
        world.listen('tick', self.tick)

    def tick(self, now):
        if now >= self.next and MAP in self.world.maps:
            self.refresh()

    def roles(self):
        w, seen = self.world, set(self.world.players)
        out = [p.to_role() for p in w.players.values()]
        return out + [r for r in w.db.all_roles() if r['id'] not in seen and not r['delete_at']]

    def choose(self):
        """kind -> role (database row)"""
        val = lambda r, k: int((r['state']['attrs'].get(k) if k in r['state']['attrs'] else r['state']['attrs'].get(str(k), 0)) or 0)
        roles = sorted((r for r in self.roles() if r['level'] >= MIN_LEVEL), key=lambda r: (-val(r, A.FIELD_LEVEL), -r['level'], -val(r, A.EXP), r['id']))
        out = {}
        for kind, (_, what, n) in ALTARS.items():
            found = [r for r in roles if r['profession'] == n][:1] if what == 'class' else roles[n - 1:n]
            if found:
                out[kind] = found[0]
        return out

    @staticmethod
    def hero(r, kind):
        s = r['state']
        stage = s.get('vars', {}).get('stage', {}).get(str(kind), {})
        return {'id': r['id'], 'name': r['name'], 'level': r['level'], 'prof': r['profession'], 'sex': r['sex'], 'looks': list(s['looks'])[:4],
                'equipment': {int(k): v for k, v in s.get('equipment', {}).items()}, 'stage': stage, 'line': s.get('guild_name', '')}

    def refresh(self):
        self.next = time.monotonic() + REFRESH
        m, now = self.world.map(MAP), self.choose()
        for e in m.npcs.values():
            kind = next((k for k, (npc, _, _) in ALTARS.items() if npc == e.npc_id), None)
            if kind is None:
                continue
            old, hero = getattr(e, 'hero', None), self.hero(now[kind], kind) if kind in now else None
            if hero:
                e.kind, e.hero, e.snapshot = kind, hero, lambda e=e: snapshot(e)
                self.statues[kind] = e
            elif old:
                del e.snapshot
                e.hero = self.statues.pop(kind).hero = None
            if hero != old:
                self.show_again(e)

    @staticmethod
    def show_again(e):
        for p in list(e.map.watchers(e)):
            p.send(P.remove_entities([e.eid]))
            p.send(P.spawn_npc(e))

    def change(self, p, kind, pose, effect, motto):
        st = self.statues.get(kind)
        if not st or st.hero['id'] != p.eid:
            return
        s = p.vars.setdefault('stage', {}).setdefault(str(kind), {})
        if s.get('changed') and not self.world.events.add(p, A.COINS, -PRICE):
            return text(p, 'This costs %d coins.' % PRICE)
        s.update(pose=min(4, pose), effect=min(2, effect), motto=motto, changed=1)
        st.hero['stage'] = s
        pkt = self.look(st)
        for q in st.map.watchers(st):
            q.send(pkt)
        self.show(p, st)

    @staticmethod
    def look(st):
        h, s = st.hero, st.hero['stage']
        w = Writer(23310).u16(h['level']).u8(h['prof']).u32(h['id']).u8(st.kind).u32(0).u32(0).u8(1 if s.get('changed') else 0).u8(h['sex'])
        for v in h['looks']:
            w.u32(v)
        w.u8(s.get('pose', 0)).u8(s.get('effect', 0)).raw(fixed(h['name'], 15)).raw(fixed(s.get('motto', ''), 128))
        return equipment(w, h).u32(0).string(h['line']).build()

    def show(self, p, st):
        h, s = st.hero, st.hero['stage']
        w = Writer(23309).u16(h['level']).u8(h['prof']).raw(fixed(h['name'], 15)).raw(fixed(s.get('motto', ''), 128)).u8(1 if h['id'] == p.eid else 0)
        w.raw(bytes(4)).u8(st.kind).u8(0).u32(h['id']).u32(0).u32(0).raw(bytes(21))
        p.send(w.build())


def setup(world):
    world.stage = Stage(world)


@on(23302)
def look_at(world, p, pkt):
    st = world.stage.statues.get(pkt.get('B', 0x0C))
    if st and st.map is p.map:
        world.stage.show(p, st)


@on(23303)
def change(world, p, pkt):
    pose, effect = pkt.get('BB', 0x0C)
    world.stage.change(p, pkt.get('B', 0x8E), pose, effect, pkt.cstr(0x0E, 128))


