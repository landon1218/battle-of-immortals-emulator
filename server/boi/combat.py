"""Skills, damage, status effects, death, experience and monster behaviour."""
import logging
import random
import time

from . import attrs as A
from . import packets as P
from . import technology
from . import stats
from .entities import Buff, Monster, Npc, Player
from .handlers import on
from .skills import BOOK, BOSS_BLOWS, BOSS_CURSES, CLASS_ATTACK, NORMAL_ATTACKS, TARGET_ENEMY
from .wire import Writer

log = logging.getLogger('combat')
# result codes of 11003, texts eEr_Skill_%d
OK, E_TARGET_GONE, E_NO_SKILL, E_MP, E_XP, E_COOLDOWN, E_SILENCE, E_STUN, E_RANGE, E_CANNOT, E_DEAD, E_IMMUNE, E_NEED_TARGET = \
    0, 6, 9, 100, 101, 103, 105, 113, 201, 205, 210, 220, 255
MISS, LUCKY, HOLY, CRIT = 1, 4, 8, 16          # hit type bits read by 0x57B9B0
INTERRUPTED = 2                                # with phase RESULT: hides the cast bar, has no text
CAST, RESULT, BOTH = 0, 1, 2                   # 11003 +0x21
NODE_REST = .4                                 # the client walks right up to a node after the click; wait until it stands
AGGRO, LEASH, MELEE = 9.0, 32.0, 2.6
HARDEST = .3                 # no blow of a monster takes more than this share of the life usual at its level. The table's strongest bosses
                             # (45000 attack at 125) were made for characters the original server let grow further than our formula
SPECIAL_EVERY = 8.0          # seconds between special attacks of a monster, the skill table says 10
HIT_FIELD = {'fire': (A.FIRE_ATK, A.FIRE_DEF), 'ice': (A.ICE_ATK, A.ICE_DEF), 'light': (A.LIGHT_ATK, A.LIGHT_DEF), 'dark': (A.DARK_ATK, A.DARK_DEF)}
ELEMENTS = (A.FIRE_ATK, A.ICE_ATK, A.LIGHT_ATK, A.DARK_ATK, A.FIRE_DEF, A.ICE_DEF, A.LIGHT_DEF, A.DARK_DEF, A.STUN_RES, A.SLEEP_RES, A.SILENCE_RES, A.FREEZE_RES)
PENETRATION = {A.FIRE_ATK: A.FIRE_SUB, A.ICE_ATK: A.ICE_SUB, A.LIGHT_ATK: A.LIGHT_SUB, A.DARK_ATK: A.DARK_SUB}


def skill_packet(caster, skill, phase, hits=(), x=None, y=None, error=OK, eid=None):
    """11003: caster vitals, skill, then 0x15 bytes per target {id, hp, mp, sp, damage, hit type}."""
    w = Writer(11003, caster.eid if eid is None else eid)
    w.u32(caster.eid).i32(caster.hp).i32(caster.mp).i32(caster.sp).u16(skill.id).u8(skill.level).u8(len(hits)).u8(error).u8(phase)
    w.f32(caster.x if x is None else x, caster.y if y is None else y)
    for t, dmg, kind in hits:
        w.u32(t.eid).i32(t.hp).i32(t.mp).i32(t.sp).i32(dmg).u8(kind)
    return w.build()


def cast_packet(p, s, t=None, x=None, y=None):
    """11003 at the start of a cast. The client shows the cast bar and the animation only when a target is named (0x6DD1A0 sends packets
    without one to 0x6D3E20, which knows neither); a skill without a target is cast on oneself, one on the ground names nobody."""
    on = t if t is not None else p if x is None else None
    return skill_packet(p, s, CAST, [(on, 0, 0)] if on is not None else (), x, y)


def status_packet(target, source, status_id, level, kind, amount=0, duration=0):
    """11004: kind 0/1 add, 2 remove; amount > 0 floats as damage, < 0 as healing."""
    return Writer(11004, target.eid).u32(target.eid).u32(source).i32(target.hp).i32(target.mp).i32(target.sp).u16(status_id) \
        .u8(level).u8(kind).i32(amount).u32(duration).build()

SHADOW_WARD = 10222                          # status "Evades all Skills."
PERFECT_REVIVE = range(59, 65)               # item ids
DAMAGE = []            # fn(attacker, target) -> factor on every blow, of other systems
FREE_REVIVE = []       # fn(world, player) -> True when this perfect revival costs nothing
FOES = []                                   # fn(player, player) -> True when another system lets them fight (guild wars)
SOAK = []              # fn(target, damage) -> damage that is left, after everything else
SPECIAL = {}           # skill id -> fn(world, caster, target, skill): skills no tooltip rule covers (systems/class_skills.py)
ACTIONS = {}                                # skill id -> fn(world, player, go), see Combat.act


SAFE_MAPS = {475, 128, 147, 148, 208}        # Atlantis, Expedition Camps, Garden of Gentleness (no open-world PK)
PROTECT_WHITE, PROTECT_GUILD, PROTECT_PARTY, PROTECT_RED, PROTECT_ALLY = 1, 2, 4, 8, 16   # PKState_Protect1-5 (17603)


def pk_flag(p):
    """True when p has PK infamy / red-yellow name (kills in open-world PK)."""
    return p.vars.get('pk_value', 0) > 0


class Combat:
    def __init__(self, world):
        self.world = world
        self.pending = []                  # (time, function) results of skills with a cast bar

    # -- numbers
    def stat(self, e, k):
        """An attribute of any fighter, buffs included."""
        if isinstance(e, Player):
            return e.attrs.get(k, 0)
        if hasattr(e, 'stats'):            # pets
            v = e.stats.get(k, 0)
        else:
            r = e.row
            v = {A.ATK_MIN: r.atk_min, A.ATK_MAX: max(r.atk_max, r.atk_min), A.MAGIC_ATK: r.magic_atk, A.DEF: r.defence, A.MAGIC_DEF: r.magic_def,
                 A.HIT: r.hit, A.DODGE: r.dodge, A.CRIT: r.crit, A.SPEED: r.run_speed * 100, **dict(zip(ELEMENTS, r.element_atk + r.element_def + r.resist))}.get(k, 0)
        for b in e.buffs.values():
            if k in b.mods:
                pct, flat = b.mods[k]
                v = (v + flat) * max(0, 1 + pct / 100)
        return v

    def flag(self, e, name):
        return any(getattr(BOOK.status(b.id, b.level), name, False) for b in e.buffs.values())

    def hit(self, a, t, s):
        """-> (damage, hit type). The formulas of the original Line.exe (0x899530, 0x764F20); percentages and bonuses come from the skill tooltip."""
        if self.flag(t, 'immune') or SHADOW_WARD in t.buffs and s.id not in NORMAL_ATTACKS:
            return 0, MISS
        if isinstance(t, Monster):
            n = a.map.game.damage(a, t) if hasattr(a.map.game, 'damage') else None         # siege targets of a private map
            if n is not None or t.row.kind == 'onedamage':
                return (1, 0) if n is None else (n, 0) if n else (0, MISS)
        for k, b in list(t.buffs.items()):
            if b.charges:
                b.charges -= 1
                if not b.charges and not BOOK.status(b.id, b.level).reduce:
                    self.remove_status(t, k)
                return 0, MISS
        chance = 100 * .8 ** (max(0, self.stat(t, A.DODGE)) / max(1, self.stat(a, A.HIT))) + (a.level - t.level) / 100 + .5
        if random.random() * 100 > max(10, chance):
            return 0, MISS
        resist = lambda res, sub: max(0, min(100, self.stat(t, res) - self.stat(a, sub) / 100)) / 100      # "Physical Resistance Reduction" works for the attacker
        dmg, least = 0.0, 1.0
        for share, low, high, guard, res, less in ((s.phys, A.ATK_MIN, A.ATK_MAX, A.DEF, A.PHYS_RES, A.PHYS_SUB),
                                                   (s.magic, A.MAGIC_ATK, A.MAGIC_ATK, A.MAGIC_DEF, A.MAGIC_RES, A.MAGIC_SUB)):
            if share:
                low, high = self.stat(a, low) * share / 100, self.stat(a, high) * share / 100
                dmg += max(0, random.uniform(low, max(low, high)) - (0 if s.ignore_def and guard == A.DEF else self.stat(t, guard))) * (1 - resist(res, less))
                least = max(least, high * .05)                       # armour never stops everything
        if s.curhp_pct:
            dmg += min(t.hp * s.curhp_pct / 100, s.flat or 1e9)
        else:
            dmg += s.flat
        dmg += a.max_hp * s.maxhp_pct / 100 + a.max_mp * s.maxmp_pct / 100
        for el, (atk, df) in HIT_FIELD.items():
            n = self.stat(a, atk)
            if n > 0:                                                    # much of it wears off, beyond that only the resistance counts
                dmg += n * (max(.5, .5 ** (n / 4000)) + min(1, max(0, 1 - (self.stat(t, df) - self.stat(a, PENETRATION[atk])) / 10000)))
        dmg = max(dmg, least)
        for b in t.buffs.values():
            dmg *= 1 - BOOK.status(b.id, b.level).reduce / 100
        for factor in DAMAGE:
            dmg *= factor(a, t)
        kind = 0
        roll = random.random() * 100
        if roll < self.stat(a, A.CRIT) - self.stat(t, A.CRIT_ODDS_SUB):
            kind, dmg = CRIT, dmg * max(1.1, 2 + (self.stat(a, A.CRIT_HURT_ADD) - self.stat(t, A.CRIT_HURT_SUB)) / 100)
        elif roll > 100 - max(0, self.stat(a, A.LUCKY_HIT) - self.stat(t, A.LUCKY_RES)):
            kind, dmg = LUCKY, dmg * 2.2
        elif random.random() * 100 < self.stat(a, A.HOLY_HIT) - self.stat(t, A.HOLY_DEF):
            kind, dmg = HOLY, dmg * 1.4
        if isinstance(a, Monster) and isinstance(t, Player):
            dmg = min(dmg, HARDEST * stats.usual_hp(a.level))
        for left in SOAK:
            dmg = left(t, dmg)
        dmg = max(1, int(dmg))
        for k, b in list(t.buffs.items()):
            if b.shield > 0 and dmg > 0:
                absorbed = min(b.shield, dmg)
                b.shield -= absorbed
                dmg -= absorbed
                if b.shield <= 0:
                    self.remove_status(t, k)
        return (0, MISS) if dmg <= 0 else (dmg, kind)

    # -- using skills
    def fail(self, p, s, code, skill_id=0):
        class Unknown:
            id, level = skill_id, 1
        p.send(skill_packet(p, s or Unknown, CAST, error=code))

    def cast(self, p, s, t, seconds, done, x=None, y=None):
        """Show the cast bar and call done() at its end unless something interrupts it."""
        p.casting = token = object()
        p.cast_skill, p.cast_on = s, t
        p.map.broadcast(p, cast_packet(p, s, t, x, y))
        self.pending.append((time.monotonic() + seconds, lambda: p.casting is token and done()))

    def interrupt(self, p):
        """The player walks off: 11003 with result 2 in the second phase takes the bar away and ends the animation (0x6E3E00)."""
        if p.casting:
            p.casting = None
            p.map.broadcast(p, skill_packet(p, p.cast_skill, RESULT, error=INTERRUPTED))

    def use(self, p, target_id, skill_id, x=None, y=None):
        now = time.monotonic()
        level = p.skills.get(skill_id, 0)
        if skill_id in NORMAL_ATTACKS or skill_id == 0:
            skill_id, level = skill_id or CLASS_ATTACK[p.profession], 1
        s = BOOK.get(skill_id, level) if level else None
        if p.dead or p.hp <= 0:
            return self.fail(p, s, E_DEAD, skill_id)
        t = p.map.entities.get(target_id)
        if isinstance(t, Monster) and t.row.kind == 'collection':
            return self.gather(p, t, skill_id, now)
        if skill_id in ACTIONS:
            return self.act(p, BOOK.get(skill_id, 1), ACTIONS[skill_id], now)
        if not s or s.passive:
            return self.fail(p, s, E_NO_SKILL, skill_id)
        if self.flag(p, 'stun') or self.flag(p, 'no_attack') and not s.friendly:
            return self.fail(p, s, E_STUN)
        normal = skill_id in NORMAL_ATTACKS
        if self.flag(p, 'silence') and not normal:
            return self.fail(p, s, E_SILENCE)
        if now < p.cooldowns.get(skill_id, 0) - .15:
            return self.fail(p, s, E_COOLDOWN)
        if p.mp < s.mp:
            return self.fail(p, s, E_MP)
        if s.xp and p.sp < p.max_sp:
            return self.fail(p, s, E_XP)
        if s.target == TARGET_ENEMY and s.damages or s.target == TARGET_ENEMY and s.status_id:
            if not t:
                return self.fail(p, s, E_NEED_TARGET)
            if t.dead or t.hp <= 0:
                return self.fail(p, s, E_TARGET_GONE)
            if not self.hostile(p, t):
                return self.fail(p, s, E_CANNOT)
            if p.distance(t) > s.range + 3.0:
                return self.fail(p, s, E_RANGE)
        p.mp -= s.mp
        if s.xp:
            p.sp = 0
        cd = s.cooldown / 1000 / (p.attack_speed if normal else 1) * p.cooldown_rate.get(skill_id, 1)
        p.cooldowns[skill_id] = now + cd
        if t is not None and t is not p:
            p.face(t.x, t.y)
            if s.damages or (s.target == TARGET_ENEMY and s.status_id):
                p.last_target = t
        if 10501 in p.buffs and skill_id != 8501:
            self.remove_status(p, 10501)
        if p.riding and (s.damages or (s.target == TARGET_ENEMY and s.status_id)):
            from .mounts import dismount
            dismount(self.world, p)
        if s.id in SPECIAL:
            def run():
                p.casting = None
                if not p.dead and p.map:
                    SPECIAL[s.id](self.world, p, t, s)
                    p.send(P.attributes(p.eid, {A.HP: p.hp, A.MP: p.mp, A.SP: p.sp}))
            if not s.cast_ms:
                return run()
            return self.cast(p, s, t, s.cast_ms / 1000, run, x, y)
        if s.dash and t is not None:
            d = max(.01, p.distance(t))
            k = max(0, d - 1.5) / d
            p.x, p.y = p.map.grid.nearest_free(p.x + (t.x - p.x) * k, p.y + (t.y - p.y) * k)
            p.map.moves[p.eid] = P.place(p)
            for pkt in P.positions([P.place(p)]):
                p.send(pkt)
        if s.cast_ms:
            self.cast(p, s, t, s.cast_ms / 1000, lambda: self.resolve(p, t, s, x, y, RESULT), x, y)
        else:
            self.resolve(p, t, s, x, y, BOTH)

    def act(self, p, s, fn, now):
        """Skills that are really commands (mounting, mount skills): cast bar if cast_ms > 0, else instant."""
        ready = fn(self.world, p, False)                  # False = only asking whether there is something to cast for
        if ready:
            if not s.cast_ms:
                p.map.broadcast(p, skill_packet(p, s, BOTH))
                fn(self.world, p, True)
                return

            def done():
                p.casting = None
                if not p.dead:
                    p.map.broadcast(p, skill_packet(p, s, RESULT))
                    fn(self.world, p, True)
            self.cast(p, s, None, s.cast_ms / 1000, done)

    def gather(self, p, t, skill_id, now):
        """Herbs, ores, chests: a cast bar with the skill the monster table names, then the node is used up."""
        s = BOOK.get(t.row.gather_skill or skill_id, 1) or BOOK.get(9914, 1)
        if p.casting and p.cast_on is t:
            return                                        # clicked again while the bar runs
        if t.dead:
            return self.fail(p, s, E_TARGET_GONE)
        if not technology.may_gather(p, t.row):
            return self.fail(p, s, E_TARGET_GONE)
        if p.distance(t) > 7:
            return self.fail(p, s, E_RANGE)
        game = t.map.game                                # private maps may use nodes for something else than loot
        if hasattr(game, 'may_gather') and not game.may_gather(p, t):
            return self.fail(p, s, E_CANNOT)
        p.face(t.x, t.y)

        def done():
            p.casting = None
            if not t.dead and p.map is t.map:
                t.hp = 0                                  # with life left the client would search it again at once
                p.map.broadcast(p, skill_packet(p, s, RESULT, [(t, 0, 0)]))
                if hasattr(game, 'gathered') and game.gathered(p, t):
                    t.hp = t.max_hp
                    return
                t.hate = {p.eid: 1}
                self.kill(p, t)
        self.cast(p, s, t, (s.cast_ms or 2000) / 1000, done)

    def auto_attack(self, p, now):
        """Normal attacks repeat until the target is gone, the player walks off or does something else."""
        t, attack = p.auto, CLASS_ATTACK[p.profession]
        if isinstance(t, Monster) and t.row.kind == 'collection':          # a node: gathered once when the player has walked up to it
            if p.dead or t.dead or t.map is not p.map:
                p.auto = None
            elif not p.moving and not p.casting and p.distance(t) <= 5 and now - max(p.move_time, p.auto_since) > NODE_REST:
                p.auto = None
                self.gather(p, t, 0, now)
            return
        if p.dead or t.dead or t.hp <= 0 or t.map is not p.map or not self.hostile(p, t) or p.distance(t) > 30:
            p.auto = None
        elif not p.moving and p.distance(t) <= BOOK.get(attack, 1).range + 1.5 and not p.casting and now >= p.cooldowns.get(attack, 0):
            self.use(p, t.eid, attack)

    def hostile(self, a, b):
        a, b = getattr(a, 'owner', None) or a, getattr(b, 'owner', None) or b      # pets side with their owner
        if a is b or isinstance(b, Npc) or not isinstance(b, (Player, Monster)):
            return False
        if a.map and a.map.game is not None and hasattr(a.map.game, 'hostile'):
            verdict = a.map.game.hostile(a, b)
            if verdict is not None:
                return verdict
        if isinstance(b, Monster):
            return b.row.fights and not isinstance(a, Monster) and not hasattr(b, 'escort_of')
        if isinstance(a, Monster):
            return True
        if any(foes(a, b) for foes in FOES):
            return True
        if a.duel == b.eid:
            return True
        if not self.world.config.get('pvp_enabled', True):
            return False
        if not a.pk_mode or a.map_id in SAFE_MAPS or (b.level < 30 and not b.pk_mode and not pk_flag(b)):
            return False
        prot = a.pk_protect
        if prot & PROTECT_PARTY and a.team and a.team is b.team:
            return False
        if not (prot & PROTECT_PARTY) and a.team and a.team is b.team and prot == 0:
            return False                      # default protects party until the player explicitly toggles it
        if prot & PROTECT_GUILD and a.guild and a.guild == b.guild:
            return False
        if prot & PROTECT_ALLY and a.guild and b.guild and b.guild in self.world.union.members(a.guild):
            return False
        if prot & PROTECT_WHITE and not pk_flag(b):
            return False
        if prot & PROTECT_RED and pk_flag(b):
            return False
        return True

    def resolve(self, a, t, s, x, y, phase):
        """Work out who is hit and tell everyone. Also used by monsters."""
        a.casting = None
        if a.dead or not a.map:
            return
        hits, m = [], a.map
        if s.heals:
            allies = [a] if not s.area and s.target == 1 else self.allies(a, t, s)
            amount = s.heal + a.max_hp * s.heal_max_pct / 100 + self.stat(a, A.LIGHT_ATK) * s.heal_attack_pct / 100 + self.stat(a, A.SPI) * .6
            for f in allies:
                k = max(0, 1 + (self.stat(a, A.HEAL_ADD) + self.stat(f, A.BE_HEALED_ADD)) / 10000)       # both are percent x 100
                gain = min(int(amount * k), f.max_hp - f.hp)
                f.hp += gain
                hits.append((f, -gain, 0))
        elif s.damages:
            centre = t if s.target == TARGET_ENEMY and t is not None else a
            targets = [t] if t is not None and not s.area else []
            if s.area:
                cx, cy = (x, y) if x and t is None else (centre.x, centre.y)
                near = [e for e in [*m.monsters.values(), *m.players.values(), *m.pets.values()] if not e.dead and e.hp > 0 and self.hostile(a, e)
                        and (e.x - cx) ** 2 + (e.y - cy) ** 2 <= s.area ** 2]
                near.sort(key=lambda e: (e is not t, (e.x - cx) ** 2 + (e.y - cy) ** 2))
                targets = near[:s.max_targets]
            for e in targets[:32]:
                if e.dead or e.hp <= 0:
                    continue
                dmg, kind = self.hit(a, e, s)
                e.hp = max(self.floor(a, e), e.hp - dmg)
                hits.append((e, dmg, kind))
        m.broadcast(a, skill_packet(a, s, phase, hits, x, y))
        st = BOOK.status(s.status_id, s.level) if s.status_id else None
        if st and (st.duration or st.dot or st.hot):
            debuff = s.target == TARGET_ENEMY or s.damages
            who = [e for e, _, k in hits if not k & MISS and e.hp > 0] if s.damages else [t] if debuff and t is not None else self.allies(a, t, s) if s.max_targets > 1 or s.target in (27, 11) else [a]
            for e in who:
                if e is not None and random.random() * 100 < s.chance:
                    self.add_status(e, a, st)
        for e, dmg, kind in hits:
            if dmg > 0 or kind & MISS:
                self.world.emit('blow', a, e, dmg)
                self.provoke(a, e, max(dmg, 1))
                if dmg > 0 and isinstance(a, Player) and not a.dead:
                    a.sp = min(a.max_sp, a.sp + 12)
                if e.hp <= 0:
                    self.kill(a, e)
                elif self.floor(a, e) == e.hp:
                    self.world.events.duel_won(e)
        if isinstance(a, Player):
            a.send(P.attributes(a.eid, {A.HP: a.hp, A.MP: a.mp, A.SP: a.sp}))

    @staticmethod
    def floor(a, e):
        """A duel ends at 1 HP; nobody dies in it."""
        a = getattr(a, 'owner', None) or a
        return 1 if isinstance(e, Player) and e.duel and e.duel == a.eid else 0

    def allies(self, a, t, s):
        if not isinstance(a, Player):
            return [a]
        mates = set(a.team.members) if a.team else {a}
        if t is not None and isinstance(t, Player) and not self.hostile(a, t) and s.max_targets == 1:
            return [t] if not t.dead else [a]
        out = [q for q in a.map.players.values() if q in mates and not q.dead and a.distance(q) <= max(s.area, s.range)]
        return ([a] + [q for q in out if q is not a])[:max(1, s.max_targets)]

    # -- statuses
    def add_status(self, e, source, st, duration=None):
        ms = st.duration if duration is None else duration
        if ms <= 0:
            return
        now = time.monotonic()
        res = {True: A.STUN_RES}.get(st.stun) or (A.SILENCE_RES if st.silence else None)
        if res and e is not source and random.random() * 100 < self.stat(e, res):
            return
        b = Buff(st.id, st.level, now + ms / 1000, source.eid, st.mods, (st.dot or st.hot or st.mot or (0, 0, 0))[2])
        b.charges, b.shield, b.next_tick = st.absorb, st.shield, now + b.tick
        e.buffs[st.id] = b
        if isinstance(e, Monster) and st.root:
            e.map.halt(e)
        e.map.broadcast(e, status_packet(e, source.eid, st.id, st.level, 0, 0, ms))
        self.changed(e)
        if isinstance(e, Player):
            self.world.emit('status', e, st.id)

    def remove_status(self, e, sid):
        b = e.buffs.pop(sid, None)
        if b:
            e.map.broadcast(e, status_packet(e, b.source, sid, b.level, 2))
            self.changed(e)

    def changed(self, e):
        """Buffs moved the numbers of e."""
        if isinstance(e, Player):
            diff = stats.recompute(e)
            if diff:
                e.send(P.attributes(e.eid, diff))
            if A.SPEED in diff:
                e.map.broadcast(e, P.attributes(e.eid, {A.SPEED: diff[A.SPEED]}), include_self=False)

    def tick_statuses(self, e, now):
        for sid, b in list(e.buffs.items()):
            st = BOOK.status(b.id, b.level)
            if b.tick and now >= b.next_tick and e.hp > 0:
                b.next_tick += b.tick
                if st.dot:
                    n, pct, _ = st.dot
                    dmg = min(e.hp, max(1, int(e.hp * n / 100 if pct else n)))
                    e.hp -= dmg
                    src = e.map.entities.get(b.source)
                    e.map.broadcast(e, status_packet(e, b.source, b.id, b.level, 3, dmg))
                    if src:
                        self.provoke(src, e, dmg)
                    if e.hp <= 0:
                        self.kill(src or e, e)
                        return
                elif st.hot or st.mot:
                    if st.hot:
                        n, pct, _ = st.hot
                        gain = min(e.max_hp - e.hp, int(e.max_hp * n / 100 if pct else n))
                        if gain > 0:
                            e.hp += gain
                            e.map.broadcast(e, status_packet(e, b.source, b.id, b.level, 3, -gain))
                    if st.mot:
                        n, pct, _ = st.mot
                        gain = min(e.max_mp - e.mp, int(e.max_mp * n / 100 if pct else n))
                        if gain > 0:
                            e.mp += gain
                            if isinstance(e, Player):
                                e.send(P.attributes(e.eid, {A.MP: e.mp}))
                            elif hasattr(e, 'owner') and e.owner:
                                e.map.broadcast(e, P.attributes(e.eid, {A.MP: e.mp}))
            if now >= b.ends:
                self.remove_status(e, sid)

    # -- death
    def provoke(self, a, e, dmg):
        if isinstance(e, Monster) and a is not e:
            e.hate[a.eid] = e.hate.get(a.eid, 0) + dmg
            e.next_think = 0

    def kill(self, killer, e):
        if e.dead:
            return
        e.dead, e.hp = True, 0
        if isinstance(e, Monster):
            e.path_to = None
        m = e.map
        for sid in list(e.buffs):
            del e.buffs[sid]
        m.broadcast(e, Writer(1145, e.eid).u8(0).build())
        if isinstance(e, Monster):
            e.respawn_at = time.monotonic() + max(3, e.respawn_ms / 1000)
            damage = {}
            for i, d in e.hate.items():
                q = m.fighter(i)
                q = getattr(q, 'owner', None) or q
                if isinstance(q, Player):
                    damage[q] = damage.get(q, 0) + d
            m.monsters.pop(e.eid, None)
            m.dead.append(e)
            self.pending.append((time.monotonic() + 3.0, lambda: m.remove(e)))      # leave time for the death animation
            self.world.emit('fallen', e)
            if damage:
                self.world.events.monster_killed(max(damage, key=damage.get), e, damage)
        elif isinstance(e, Player):
            e.casting = None
            for mo in m.monsters.values():
                mo.hate.pop(e.eid, None)
            self.world.events.player_killed(killer, e)
        else:
            self.world.pets.died(e)

    def revive(self, p, x, y, share=1.0):
        p.dead, p.moving = False, False
        p.hp, p.mp = max(1, int(p.max_hp * share)), max(p.mp, int(p.max_mp * share))
        p.x, p.y = p.map.grid.nearest_free(x, y)
        p.map.broadcast(p, Writer(12511, p.eid).f32(p.x, p.y).build())
        p.send(P.attributes(p.eid, {A.HP: p.hp, A.MP: p.mp}))

    # -- monsters
    @staticmethod
    def monster_attack(mo):
        ids = mo.row.attacks
        sid = random.choices([i for i, _ in ids], [w for _, w in ids])[0] if len(ids) > 1 else ids[0][0] if ids else 9502
        return BOOK.get(sid, 1) or BOOK.get(9502, 1)

    @staticmethod
    def special(mo):
        """The table names one for some monsters; bosses without one use two of the common ones, always the same two (our choice)."""
        ids = mo.row.specials
        if not ids and (mo.row.rank >= 5 or mo.row.kind == 'boss'):
            ids = [BOSS_BLOWS[mo.monster_id % len(BOSS_BLOWS)], BOSS_CURSES[mo.monster_id % len(BOSS_CURSES)]]
        return BOOK.get(random.choice(ids), 1) if ids else None

    def think(self, m, mo, now):
        """Idle wandering, aggro, chase, attack, leash."""
        if mo.dead or mo.still or not mo.row.fights:
            return
        self.tick_statuses(mo, now) if mo.buffs else None
        if mo.dead or self.flag(mo, 'stun'):
            return
        target = None
        if mo.hate:
            alive = {i: h for i, h in mo.hate.items() if (f := m.fighter(i)) and not f.dead and getattr(f, 'ready', True)}
            mo.hate = alive
            if alive:
                target = m.fighter(max(alive, key=alive.get))
        if now < mo.next_think and not target:
            return
        if target:
            if ((mo.x - mo.home[0]) ** 2 + (mo.y - mo.home[1]) ** 2) ** .5 > LEASH:
                mo.hate, mo.returning = {}, True
                mo.hp = mo.max_hp
                m.walk(mo, *mo.home, max(2.0, mo.row.run_speed))
                m.broadcast(mo, P.attributes(mo.eid, {A.HP: mo.hp}))
                mo.next_think = now + 3
                return
            s = self.monster_attack(mo)
            reach = max(MELEE, s.range - 1.0)
            d = mo.distance(target)
            if d <= reach:
                if mo.path_to:
                    m.halt(mo)
                if now >= mo.next_attack and not self.flag(mo, 'no_attack'):
                    if now >= mo.next_special and (special := self.special(mo)):
                        s, mo.next_special = special, now + max(SPECIAL_EVERY, special.cooldown / 1000)
                    mo.next_attack = now + max(1.2, 1.2 if s.cooldown > 5000 else s.cooldown / 1000)
                    mo.face(target.x, target.y)
                    self.resolve(mo, target, s, None, None, BOTH)
            elif now >= mo.next_step and not self.flag(mo, 'root'):
                mo.next_step = now + .4
                speed = max(2.0, self.stat(mo, A.SPEED) / 100)
                if m.grid.line_free(mo.x, mo.y, target.x, target.y):
                    k = (d - MELEE * .7) / d
                    m.walk(mo, mo.x + (target.x - mo.x) * k, mo.y + (target.y - mo.y) * k, speed)
                elif step := m.grid.step_towards(mo.x, mo.y, target.x, target.y):
                    m.walk(mo, *step, speed)
                else:                                          # no way to get there
                    m.halt(mo)
                    mo.next_step = now + 1.5
            return
        mo.returning = False
        if mo.aggressive:
            near = [p for p in m.players.values() if p.ready and not p.dead and mo.distance(p) < (mo.row.sight or AGGRO) and p.level <= mo.level + 10]
            if near:
                mo.hate[min(near, key=mo.distance).eid] = 1
                return
        mo.next_think = now + random.uniform(5, 14)
        if mo.path_to is None and mo.strolls and mo.row.walk_speed > 0:
            x, y = mo.home[0] + random.uniform(-6, 6), mo.home[1] + random.uniform(-6, 6)
            if m.grid.line_free(mo.x, mo.y, x, y):
                m.walk(mo, x, y, mo.row.walk_speed)

    def tick(self, now):
        due = [f for t, f in self.pending if t <= now]
        self.pending = [(t, f) for t, f in self.pending if t > now]
        for f in due:
            f()
        for p in list(self.world.players.values()):
            if p.auto:
                self.auto_attack(p, now)
            if p.buffs:
                self.tick_statuses(p, now)
            if p.ready and not p.dead and now >= p.next_regen:
                p.next_regen = now + 5
                hp, mp = min(p.max_hp, p.hp + p.attrs[A.HP_REGEN]), min(p.max_mp, p.mp + p.attrs[A.MP_REGEN])
                if (hp, mp) != (p.hp, p.mp):
                    p.hp, p.mp = hp, mp
                    p.send(P.attributes(p.eid, {A.HP: hp, A.MP: mp}))


@on(11002)
def use_skill(world, p, pkt):
    caster, target, skill = pkt.get('IIH', 0x0C)      # caster is the player or their pet (0x533B40)
    x, y = pkt.get('ff', 0x16)
    if p.vehicle:
        from .systems.guild_domain import fire
        return fire(world, p, target, skill, x or None, y or None)
    if caster != p.eid:
        if p.pet and caster == p.pet.eid:
            world.pets.cast_manual(p, target, skill, x or None, y or None)
        return
    if p.pet and skill not in p.skills:
        from . import pets
        if skill in pets.all_skills(p.pet.data):
            return world.pets.cast_manual(p, target, skill, x or None, y or None)
    world.combat.use(p, target, skill, x or None, y or None)


@on(11011)
def target(world, p, pkt):
    """u32 target, u16 1 = selected, 2 = attack it (0x517290; repeated while the client wants to keep hitting)"""
    eid, what = pkt.get('IH', 0x0C)
    e = p.map.entities.get(eid)
    node = isinstance(e, Monster) and e.row.kind == 'collection'            # seen live: clicking a node sends only this, no skill
    p.auto = e if what == 2 and e is not None and not p.vehicle and (node or world.combat.hostile(p, e)) else None
    p.auto_gap = p.distance(e) if p.auto else 0.0
    p.auto_since = time.monotonic() + p.auto_gap / max(1.0, p.speed)          # when the player can have walked there


@on(11006)
def level_up(world, p, pkt):
    """The character sheet's level-up button: levels are bought with the collected experience."""
    world.events.level_up(p)


@on(18603)
def revive_choice(world, p, pkt):
    if not p.dead:
        return
    mode = pkt.get('B', 0x0C)                                    # buttons of ID_FRAME_Relive: 1 perfect, 2 graveyard, 3 quick
    if hasattr(p.map.game, 'may_revive') and not p.map.game.may_revive(p):
        return
    if getattr(p.map.game, 'camp_only', False):
        mode = 2                                                 # battlefields only know their camp
    if mode == 1 and not any(f(world, p) for f in FREE_REVIVE) and not any(world.bags.take(p, i, 1) for i in PERFECT_REVIVE) or mode == 3:
        if not world.events.add(p, A.COINS, -(p.level + p.field_level) * 500):
            mode = 2                                             # own rule: coins instead of the revive item
    p.send(Writer(18604, p.eid).u32(p.eid).build())
    if mode in (1, 3):
        world.combat.revive(p, p.x, p.y, 1.0 if mode == 1 else .5)
    else:
        world.events.graveyard(p)
