"""What happens around fights: experience, levels, loot, death and revival."""
import logging
import random
import re
import time

from . import attrs as A
from . import doubling
from . import packets as P
from . import stats
from .data import DATA
from .handlers import on
from .items import pack
from .real import REAL
from .wire import Writer
from .world import HOME

log = logging.getLogger('events')
PACK_LIFE = 60.0


CONTAINER = re.compile(r'\b(pots?|chests?|treasure|crate|barrel|urn|jar|vases?|casket|box)\b', re.I)
NODE_LOOT = {}             # monster id of a chest or node -> fn(world, player) -> [(item id, count)], of other systems
EXTRA_LOOT = []            # fn(monster, party) -> [(item id, count)] on top of the usual loot


def share(n):
    """Part of the usual chances each of n hunters has: every one finds loot of their own."""
    return (n * .2 + .8) / n


def stale(gap):
    """How far a level gap (either way) has worn the chance of a drop pack."""
    return 0 if gap < 10 else (gap - 10) * .05 if gap < 20 else (gap - 20) * .025 + .5 if gap < 30 else .9


class DropPack:
    def __init__(self, pid, x, y, items, owners):
        self.id, self.x, self.y, self.items, self.owners = pid, x, y, items, owners
        self.ends = time.monotonic() + PACK_LIFE


class Events:
    def __init__(self, world):
        self.world = world
        self.packs = {}                # pack id -> (map, DropPack)
        self.next_pack = 1
        self.limited = (None, {})      # day, item -> how many of a limited item have dropped

    # -- experience
    def gain_exp(self, p, amount):
        amount = int(amount * self.world.config['exp_rate'])
        if amount <= 0:
            return
        p.attrs[A.EXP] = p.attrs.get(A.EXP, 0) + amount
        p.send(Writer(11023, p.eid).u64(amount).u64(p.attrs[A.EXP]).build())
        self.free_levels(p)

    def free_levels(self, p):
        """Low levels are given automatically, later ones by the button of the character sheet."""
        while p.level < 30 and p.attrs.get(A.EXP, 0) >= stats.exp_to_next(p.level):
            self.level_up(p)

    def level_up(self, p):
        need = stats.exp_to_next(p.level)
        if p.level >= stats.MAX_LEVEL or p.attrs.get(A.EXP, 0) < need:
            return False
        p.attrs[A.EXP] -= need
        p.attrs[A.LEVEL] += 1
        p.attrs[A.FREE_POINTS] = p.attrs.get(A.FREE_POINTS, 0) + stats.free_points(p.level)
        diff = stats.recompute(p)
        p.hp, p.mp = p.max_hp, p.max_mp
        diff.update({A.LEVEL: p.level, A.EXP: p.attrs[A.EXP], A.FREE_POINTS: p.attrs[A.FREE_POINTS], A.HP: p.hp, A.MP: p.mp, A.NEXT_EXP: p.attrs[A.NEXT_EXP]})
        p.send(P.attributes(p.eid, diff))
        p.send(Writer(1142, p.eid).put('5i', 2, 2, 2, 2, 2).build())     # strength .. spirit gained
        p.map.broadcast(p, P.attributes(p.eid, {A.LEVEL: p.level, A.MAX_HP: p.max_hp, A.HP: p.hp}), include_self=False)
        self.world.emit('level', p)
        return True

    def add(self, p, attr, amount):
        """Change a currency; refuses to go below zero."""
        n = p.attrs.get(attr, 0) + int(amount)
        if n < 0:
            return False
        p.attrs[attr] = n
        p.send(P.attributes(p.eid, {attr: n}))
        return True

    @staticmethod
    def add_reputation(p, rid, n):
        rep = p.vars.setdefault('prestige', {})
        if rep.get(str(rid), 0) + n < 0:
            return False
        rep[str(rid)] = rep.get(str(rid), 0) + int(n)
        p.send(Writer(14008).u16(rid).u32(rep[str(rid)]).build())
        return True

    # -- monsters
    def monster_killed(self, killer, mo, damage):
        self.world.emit('slain', killer, mo)
        if mo.row.kind == 'collection':
            self.world.emit('kill', killer, mo)
            own = NODE_LOOT.get(mo.monster_id)
            found = own(self.world, killer) if own else self.gathered(mo, killer.level)
            if not own and mo.monster_id in REAL.drops['monsters']:
                found = self.table(mo.monster_id, mo.level, killer.level)
            items = self.world.quests.drops(killer, mo) or [it for i, n in found if (it := self.world.new_item(i, n))]
            for it in items:
                self.world.bags.give(killer, it, 6)
            return
        party = [q for q in (killer.team.members if killer.team else [killer]) if q.map is mo.map and not q.dead and q.distance(mo) < 60] or [killer]
        base = mo.row.exp or stats.mob_exp(mo.level) * {4: 2, 5: 5, 6: 30}.get(mo.row.rank, 1)
        for q in party:
            gap = q.level - mo.level
            scale = 1.0 if abs(gap) <= 5 else max(.05, 1 - (abs(gap) - 5) * .08)
            self.gain_exp(q, max(1, base * scale * (1 + .1 * (len(party) - 1)) / len(party)) * doubling.factor(q))
            q.attrs[A.KILLS] = q.attrs.get(A.KILLS, 0) + 1
            self.world.emit('kill', q, mo)
        self.drop(killer, mo, party)

    def gathered(self, mo, level):
        """A node gives the material it is named after ("Copper Ore"); pots and chests give a potion."""
        same = [i for i in DATA.item_infos.values() if i.type in (9, 12) and i.name and i.name.lower() == mo.name.strip().lower()]
        if same:
            return [(same[0].id, random.randint(1, 3))]
        if CONTAINER.search(mo.name):
            return [(self.world.item_pool.potion(level, random.random() < .5), random.randint(1, 2))]
        return []

    def table(self, monster_id, level, player_level, hunters=1):
        """Loot by the original tables, one hunter's share. Single items ignore level and party; packs do not."""
        out, rate = [], max(0.0, float(self.world.config.get('drop_rate', 1.0)))
        for item, chance, tries, pack_chance, wear, packs in REAL.drops['monsters'].get(monster_id, ()):
            if item > 0:
                out += [self.scarce(item) for _ in range(tries) if random.randrange(10000) < chance * rate]
            left = max(0, 1 - wear / 100 * stale(abs(player_level - level)))
            if packs and random.randrange(10000) < pack_chance * rate * share(hunters) * left:
                for p in packs:
                    out += self.from_pack(p)
        return [(i, 1) for i in out if DATA.item(i)]

    def from_pack(self, pack_id):
        """Draws by weight; a drawn item leaves the pack unless the pack repeats."""
        rows = [r for r in REAL.drops['packs'].get(pack_id, ()) if r[1] > 0]
        if not rows:
            return []
        _, _, least, most, repeat = REAL.drops['packs'][pack_id][0]
        if most < least or least < 1 and random.randrange(10000) > sum(r[1] for r in rows):
            return []
        out = []
        for _ in range(random.randint(least, most)):
            if not rows:
                break
            r = random.choices(rows, [r[1] for r in rows])[0]
            out.append(self.scarce(r[0]))
            if not repeat:
                rows.remove(r)
        return out

    def scarce(self, item):
        """Some items drop only so many times a day in the whole world, then something else takes their place."""
        limit = REAL.drops['limits'].get(item)
        if not limit:
            return item
        today = time.localtime().tm_yday
        if self.limited[0] != today:
            self.limited = (today, {})
        n = self.limited[1][item] = self.limited[1].get(item, 0) + 1
        return item if n <= limit[0] else limit[1]

    def roll(self, mo, party):
        """Loot without the original tables: draws items by level from item.dat."""
        out, lvl = [], mo.level
        boss = mo.row.rank >= 5 or mo.row.kind == 'boss'
        rate = max(0.0, float(self.world.config.get('drop_rate', 1.0)))
        pool = self.world.item_pool
        if random.random() < min(1.0, .30 * rate):
            out.append((pool.potion(lvl, random.random() < .5), random.randint(1, 3)))
        for _ in range(3 if boss else 1):
            if random.random() < min(1.0, (.8 if boss else .06) * rate):
                i = pool.equipment(lvl)
                if i:
                    out.append((i, 1))
        if random.random() < min(1.0, (.6 if boss else .05) * rate):
            out.append((1, 1))         # Fortify Crystal
        return [(i, n) for i, n in out if i]

    def drop(self, killer, mo, party):
        coin_rate = max(0.0, float(self.world.config.get('coin_rate', 1.0)))
        coins = int(random.uniform(.6, 1.4) * (4 + mo.level * 2.2) * (12 if mo.row.rank >= 5 else 1) * coin_rate)
        for q in party:
            self.add(q, A.COINS, max(1, coins // len(party)))
        extra = [x for fn in EXTRA_LOOT for x in fn(mo, party)]
        if mo.monster_id in REAL.monsters:                 # each finds a pack of their own
            for q in party:
                self.leave(mo, [q], self.table(mo.monster_id, mo.level, q.level, len(party)) + (extra if q is killer else []))
        else:
            self.leave(mo, party, self.roll(mo, party) + extra)

    def leave(self, mo, owners, found):
        """Put a loot pack on the ground for its owners."""
        self.scatter(owners, mo.map, mo.x, mo.y, [it for i, n in found if (it := self.world.new_item(i, n))] + [it for q in owners for it in self.world.quests.drops(q, mo)])

    def scatter(self, owners, m, x, y, items):
        if items:
            d = DropPack(self.next_pack, x, y, {it['guid']: it for it in items}, {q.eid for q in owners})
            self.next_pack += 1
            self.packs[d.id] = (m, d)
            for q in owners:
                q.send(Writer(12504).u32(d.id).f32(d.x, d.y).build())

    def tick(self, now):
        for pid, (m, d) in list(self.packs.items()):
            if now >= d.ends or not d.items:
                del self.packs[pid]
                for q in m.players.values():
                    if q.eid in d.owners:
                        q.send(Writer(12507).u32(pid).build())

    def take(self, p, pid, guid=None):
        """Move one item, or all, from a loot pack to the bag."""
        m, d = self.packs.get(pid, (None, None))
        if not d or p.eid not in d.owners or m is not p.map or (p.x - d.x) ** 2 + (p.y - d.y) ** 2 > 100:
            return
        for g in [guid] if guid is not None else list(d.items):
            it = d.items.get(g)
            if it and self.world.bags.give(p, it, 7):
                del d.items[g]
                for q in m.players.values():
                    if q.eid in d.owners:
                        q.send(Writer(12508).u32(pid).u64(g).build())

    # -- players
    def duel_won(self, loser):
        from .social import duel_end
        winner = self.world.players.get(loser.duel)
        duel_end(self.world, loser)
        for q in (loser, winner):
            if q:
                q.auto = None
        loser.hp = max(1, loser.max_hp // 3)
        loser.map.broadcast(loser, P.attributes(loser.eid, {A.HP: loser.hp}))

    def player_killed(self, killer, p):
        if p.duel:                     # killed by somebody else meanwhile
            from .social import duel_end
            duel_end(self.world, p)
        if hasattr(killer, 'session') and killer is not p:
            killer.vars['pk_kills'] = killer.vars.get('pk_kills', 0) + 1
            if p.map.game is None and not p.vars.get('pk_value', 0):
                killer.vars['pk_value'] = killer.vars.get('pk_value', 0) + 1
                killer.map.broadcast(killer, P.pk_color_packet(killer))
        lost = 0
        if killer is not p and not hasattr(killer, 'session') and p.level > 10:
            lost = min(p.attrs.get(A.EXP, 0), int(stats.exp_to_next(p.level) * .02))
            p.attrs[A.EXP] -= lost
            p.send(P.attributes(p.eid, {A.EXP: p.attrs[A.EXP]}))
        # death dialog 18602, parser 0x822A10: item count, coins lost, exp lost, killer, cause, u8, items
        p.send(Writer(18602, p.eid).u32(0).u32(0).u32(lost).string(getattr(p.map.game, 'alias', lambda e: e.name)(killer)).u8(0).u8(0).build())
        self.world.emit('death', p, killer)

    def graveyard(self, p):
        """Nearest NPC of the map stands in for the graveyard positions, which only the server knew."""
        spot = p.map.game.revive_at(p) if p.map.game is not None and hasattr(p.map.game, 'revive_at') else None
        if spot:                       # private maps name their own place
            self.world.combat.revive(p, *spot)
            for pkt in P.positions([P.place(p)]):
                p.send(pkt)
            return
        near = min(p.map.npcs.values(), key=p.distance, default=None)
        if near:
            self.world.combat.revive(p, near.x, near.y + 2, .5)
            for pkt in P.positions([P.place(p)]):
                p.send(pkt)
        else:
            p.dead = False
            p.hp = p.max_hp // 2
            self.world.teleport(p, *(p.vars.get('rebirth') or HOME))
            p.send(P.attributes(p.eid, {A.HP: p.hp}))


@on(12505)
def open_pack(world, p, pkt):
    pid = pkt.get('I', 0x0C)
    m, d = world.events.packs.get(pid, (None, None))
    if d and p.eid in d.owners and m is p.map:
        w = Writer(12506).u32(pid).u16(len(d.items))
        for it in d.items.values():
            w.raw(pack(it, 0xFF, 0xFF))
        p.send(w.build())


@on(12509)
def pick_one(world, p, pkt):
    world.events.take(p, *pkt.get('IQ', 0x0C))


@on(12510)
def pick_all(world, p, pkt):
    world.events.take(p, pkt.get('I', 0x0C))
