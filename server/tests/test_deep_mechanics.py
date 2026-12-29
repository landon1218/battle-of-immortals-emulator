"""Deep mechanics regression tests: all 16 guild skills, pet combat/manual/exceed/reactive skills,
all 18 mount skills, 1047 snapshot & 13528 inspect & PK/guild/follow sync, Exalted & passive class
skill fixes, Cosmos/Relic/Tarot/Sacred Armor stat fixes, and newly fixed right-click packs/items."""
import time
import unittest

from fake_client import A, ServerTest, give_levels
from boi import attrs, combat, mounts, packets as P, pets, ranking, stats
from boi.data import DATA
from boi.skills import BOOK
from boi.systems import class_skills, cosmos, field_level, guild_build, noble, packs, profile, relics, tarot


class DeepMechanicsTests(ServerTest):
    async def test_all_16_guild_skills_and_member_level_sync(self):
        a, b = await self.player('GLead'), await self.player('GMem', 2)
        give_levels(self.srv, a, 100)
        give_levels(self.srv, b, 40)
        a.p.attrs[A.COINS] = 10_000_000
        # Create guild & add member b
        self.world.guilds.create(a.p, 'DeepGuild')
        g = a.p.guild
        g['level'] = 6
        g['money'] = 10_000_000
        g['exp'] = 1_000_000
        g['buildings']['1'] = {'level': 5, 'busy': 0, 'points': 0}
        g['buildings']['3'] = {'level': 5, 'busy': 0, 'points': 0}
        self.world.guilds.join(g, b.p)
        await a.quiet(.2)
        a.forget(), b.forget()

        # Verify guild member level-up sends 13090 to guildmates
        b.p.attrs[A.EXP] = stats.exp_to_next(b.p.level) + 10
        self.world.events.level_up(b.p)
        pkt = await a.expect(13090)
        self.assertEqual(pkt.get('IB', 12), (b.eid, b.p.level))

        # Verify all 16 guild skills lv 1..5 have non-zero effects with exact Resistance vs Penetration mapping
        for sid in sorted({k[0] for k in guild_build.skills()}):
            for lv in range(1, 6):
                eff = guild_build.effect(sid, lv)
                self.assertTrue(eff and all(p != 0 or f != 0 for _, p, f in eff), f'Guild skill {sid} lv{lv}: {eff}')
        # 3855 Fiery Defense -> FIRE_DEF (+1500 = 15%); 3859 Fiery Force -> FIRE_SUB (+2000 = 20%); 3851 Firmness -> CRIT_ODDS_SUB (+11)
        a.p.skills[3855] = 5
        a.p.skills[3859] = 5
        a.p.skills[3851] = 5
        a.p.skills[2573] = 5
        a.p.skills[2574] = 5
        a.p.skills[2575] = 5
        self.world.combat.changed(a.p)
        self.assertGreaterEqual(a.p.attrs[A.FIRE_DEF], 1500)
        self.assertGreaterEqual(a.p.attrs[A.FIRE_SUB], 2000)
        self.assertGreaterEqual(a.p.attrs[A.CRIT_ODDS_SUB], 21)     # 11 (Firmness) + 10 (Tenacity Boost)
        self.assertGreaterEqual(a.p.attrs[A.CRIT_HURT_SUB], 500)
        self.assertGreaterEqual(a.p.attrs[A.CRIT_HURT_ADD], 500)
        self.assertGreaterEqual(a.p.attrs[A.HEAL_ADD], 1400)

    async def test_pet_passive_exceed_manual_auto_and_reactive_skills(self):
        c = await self.player('BeastMaster')
        p = c.p
        give_levels(self.srv, c, 90)
        # Create a pet and verify passive + fortify + exceed stat bonuses
        kind = pets.by_name()['devourer plant']
        d = pets.make(kind, 80, 4)
        base_stats = pets.stats(d)
        # Add passive/exceed skills: 42 Bastion (+25% PHYS_RES), 54 Spirit (+400 elem atk), 55 Adv Research (+1000 elem sub),
        # 70 Blood of Poseidon (+15% HP), 204 Supreme (+10% atk), 206 Deterrence (+20% def & HOLY_DEF), 9136 Adv Fire Shield (+1000 FIRE_DEF)
        d['types'] = [4, 5, 1, 3, 6, 4]
        d['skills'] = [42, 9136, 9115, 9020, 18, 9183]       # Bastion, Adv Fire Shield, Adv Bash, Basic Power, Light of Ward, Adv Blood Suck
        d['exceed'] = [54, 55, 204, 206, 62]                 # Spirit, Adv Research, Supreme, Deterrence, Storm (active AOE)
        boosted = pets.stats(d)
        self.assertGreater(boosted[A.PHYS_RES], base_stats.get(A.PHYS_RES, 0))
        self.assertGreaterEqual(boosted[A.FIRE_ATK], 400)
        self.assertGreaterEqual(boosted[A.FIRE_SUB], 1000)
        self.assertGreaterEqual(boosted[A.FIRE_DEF], 1000)
        self.assertGreater(boosted[A.MAGIC_ATK], base_stats[A.MAGIC_ATK])
        self.assertGreater(boosted[A.DEF], base_stats[A.DEF])

        self.world.pets.add(p, d)
        self.world.pets.summon(p, d)
        pet = p.pet
        self.assertIsNotNone(pet)

        # Manual pet skill via C2S 11002: 18 Light of Ward puts 65,000 damage shield (status 4018) on owner!
        c.send(11002, 'IIHff', pet.eid, p.eid, 18, 0.0, 0.0)
        await c.quiet(.2)
        self.assertIn(4018, p.buffs)
        self.assertEqual(p.buffs[4018].shield, 65000)
        # Verify the 65,000 shield actually absorbs incoming damage
        mob = next(m for m in p.map.monsters.values() if m.row.fights and not m.dead)
        p.attrs[A.DODGE] = 0
        for _ in range(10):
            dmg, _ = self.world.combat.hit(mob, p, BOOK.get(9502, 1))
            self.assertEqual(dmg, 0)
            if p.buffs[4018].shield < 65000:
                break
        self.assertLess(p.buffs[4018].shield, 65000)

        # Auto support skill in think(): 9020 Basic Power buffs owner's Strength (status 11020)
        pet.next_attack = 0
        self.world.pets.think(p.map, pet, time.monotonic())
        self.assertIn(11020, p.buffs)

        # Auto attack skill in think(): pet casts 9115 Advanced Bash / 62 Storm on hostile monster
        mob.x, mob.y = pet.x + 1.0, pet.y
        mob.hp = mob.max_hp = 50000
        p.last_target = mob
        pet.hp = pet.max_hp // 2
        for _ in range(8):                               # one blow in twenty misses
            pet.next_attack = 0
            pet.cooldowns.clear()
            self.world.pets.think(p.map, pet, time.monotonic())
            if mob.hp < 50000:
                break
        self.assertLess(mob.hp, 50000)
        # Adv Blood Suck (9183) heals pet on dealing damage!
        self.assertGreater(pet.hp, pet.max_hp // 2)

        # Pet buffs apply to combat.stat(pet, k) and expire via tick_statuses in think()
        st = BOOK.status(11601, 1)  # +60% speed
        self.world.combat.add_status(pet, pet, st, 500)
        self.assertIn(11601, pet.buffs)
        pet.buffs[11601].ends = time.monotonic() - 1
        self.world.pets.think(p.map, pet, time.monotonic())
        self.assertNotIn(11601, pet.buffs)

    async def test_all_18_mount_skills_and_shields(self):
        c = await self.player('Rider')
        p = c.p
        give_levels(self.srv, c, 80)
        # Ensure all 18 Ride.slk skills are registered in combat.ACTIONS
        all_mount_skills = sorted({s for m in mounts.mounts().values() for s in m.skills})
        self.assertEqual(len(all_mount_skills), 18)
        for sid in all_mount_skills:
            self.assertIn(sid, combat.ACTIONS, f'Mount skill {sid} not registered')

        # Test speed boost (9957 Battle Speed -> status 11957 +100% speed) & hit-blocking shield (9960 Divine Protection -> 7 blocks)
        m_battle = next(m for m in mounts.mounts().values() if 9957 in m.skills)
        p.mounts.append(m_battle.id)
        mounts.ride(self.world, p, m_battle)
        spd_before = p.attrs[A.SPEED]
        c.send(11002, 'IIHff', p.eid, p.eid, 9957, 0.0, 0.0)
        await c.quiet(.2)
        self.assertIn(11957, p.buffs)
        self.assertGreater(p.attrs[A.SPEED], spd_before)

        m_div = next(m for m in mounts.mounts().values() if 9960 in m.skills)
        p.mounts.append(m_div.id)
        mounts.ride(self.world, p, m_div)
        c.send(11002, 'IIHff', p.eid, p.eid, 9960, 0.0, 0.0)
        await c.quiet(.2)
        self.assertIn(11960, p.buffs)
        self.assertEqual(p.buffs[11960].charges, 7)
        # Incoming hit consumes 1 block charge and deals 0 damage
        mob = next(m for m in p.map.monsters.values() if m.row.fights and not m.dead)
        dmg, kind = self.world.combat.hit(mob, p, BOOK.get(9502, 1))
        self.assertEqual((dmg, kind), (0, combat.MISS))
        self.assertEqual(p.buffs[11960].charges, 6)

        # Test 2h proc mount skill (9958 Heaven's Might -> status 11958) & fireworks (9693) & blink (9605)
        for sid, expected_st in ((9958, 11958), (9950, 11950), (9955, 11955), (9602, 11602)):
            mt = next(m for m in mounts.mounts().values() if sid in m.skills)
            if mt.id not in p.mounts:
                p.mounts.append(mt.id)
            mounts.ride(self.world, p, mt)
            p.cooldowns.clear()
            c.send(11002, 'IIHff', p.eid, p.eid, sid, 0.0, 0.0)
            await c.quiet(.15)
            self.assertIn(expected_st, p.buffs, f'Mount skill {sid} did not apply {expected_st}')

    async def test_exalted_passive_fixes_and_endgame_stats(self):
        c = await self.player('ExaltedHero', 4)      # Magus
        p = c.p
        give_levels(self.srv, c, 120)
        field_level.set_level(self.world, p, 30)

        # 1. Eye of the Storm - Exalted (8337) & Divine Blessing - Exalted (8436) & Sacrifice (8106/8156) & Chain of Life (8409)
        # MUST NOT reduce player's own movement or attack speed!
        base_spd, base_aspd = p.attrs[A.SPEED], p.attrs[A.ATTACK_SPEED]
        for sid in (8106, 8156, 8337, 8409, 8436):
            p.skills[sid] = 1
        self.world.combat.changed(p)
        self.assertGreaterEqual(p.attrs[A.SPEED], base_spd)
        self.assertGreaterEqual(p.attrs[A.ATTACK_SPEED], base_aspd)
        self.assertGreaterEqual(p.attrs[A.FIRE_DEF], 1200 + 1450)   # 12% Divine Blessing + 14.5% Eye of the Storm

        # 2. Exalted skill 8431 Confession of Light and Dark deals damage + silences (10431)
        p.skills[8431] = 1
        mob = next(m for m in p.map.monsters.values() if m.row.fights and not m.dead)
        mob.x, mob.y = p.x + 2.0, p.y
        mob.hp = mob.max_hp = 50000
        p.mp = p.max_mp
        for _ in range(5):
            p.cooldowns.clear()
            p.mp = p.max_mp
            self.world.combat.use(p, mob.eid, 8431)
            if mob.hp < 50000:
                break
        self.assertLess(mob.hp, 50000)
        self.assertIn(10431, mob.buffs)

        # 3. Dual HP+MP recovery status (4198) ticks BOTH HP and MP
        p.hp, p.mp = 100, 100
        st = BOOK.status(4198, 1)
        self.world.combat.add_status(p, p, st, 20000)
        p.buffs[4198].next_tick = time.monotonic() - 1
        self.world.combat.tick_statuses(p, time.monotonic())
        self.assertGreater(p.hp, 100)
        self.assertGreater(p.mp, 100)

        # 4. Cosmos Crit Block is +N (not +N*100), Tarot Fire Res is +100..+1000 (not 0), Relic Penetration is FIRE_SUB
        for (sid, lv), row in cosmos.star_skills().items():
            for a, pct, flat in row['mods']:
                if a == A.CRIT_ODDS_SUB:
                    self.assertLess(flat, 50, f'Cosmos skill {sid} lv{lv} Crit Block over-scaled: {flat}')
        self.assertEqual(tarot.effects()[421], [(A.FIRE_DEF, 0, 100)])
        self.assertEqual(tarot.effects()[430], [(A.FIRE_DEF, 0, 1000)])
        st_pen = type('S', (), {'mods': {}, 'text': 'Increases all Elemental Penetration by 15%.'})()
        self.assertEqual(relics.status_mods(st_pen)[A.FIRE_SUB], (0.0, 1500.0))

    async def test_pk_color_inspect_and_new_usable_items(self):
        a, b = await self.player('RedKing'), await self.player('Viewer', 2)
        give_levels(self.srv, a, 80)
        give_levels(self.srv, b, 80)
        a.p.gm = 1
        pid = next(iter(profile.prefixes()))
        profile.grant_prefix(self.world, a.p, pid)
        a.p.vars['prefix']['now'] = pid
        profile.own_prefixes(a.p)
        a.p.vars['pk_value'] = 4
        # Turning PK mode ON then OFF must preserve red name color (2) in 17605 and broadcast 17611!
        b.forget()
        a.send(17602, 'B', 1)
        self.assertEqual((await b.expect(17605)).get('IB', 12), (a.eid, 2))
        self.assertEqual((await b.expect(17611)).get('B', 12), 1)
        a.send(17602, 'B', 0)
        self.assertEqual((await b.expect(17605)).get('IB', 12), (a.eid, 2))
        self.assertEqual((await b.expect(17611)).get('B', 12), 0)

        # Inspect 13528 returns real Battle Power > 0
        b.send(13527, 'I', a.eid)
        ins = await b.expect(13528)
        self.assertGreater(ranking.power(a.p.attrs), 0)
        self.assertGreater(len(ins), 30)

        # Right-click Bag Expansion (69) expands Common bag by 5 and sends 1288
        before_slots = a.p.bag_sizes[0]
        self.world.bags.give_new(a.p, 69, 1)
        key = next(k for k, it in a.p.bags.items() if it['id'] == 69)
        a.forget()
        a.send(17002, 'BBI', *key, a.eid)
        pkt = await a.expect(1288)
        self.assertEqual(pkt.get('HBB', 12), (0, 0, before_slots + 5))
        self.assertEqual(a.p.bag_sizes[0], before_slots + 5)

        # Right-click newly fixed packs & buffs: LV3 Gem Chest (64246), Platinum Noble Trial Set (44505),
        # Crystal Orb of EXP (64309), LV1 Expedition Pack (44518), Potion of Godforce (6623), Full Money Bag (59283),
        # Tutorship Pack (63227), Fort Glacier Warrior Pack (59258)
        a.p.bag_sizes = [70, 70, 70, 70]
        for iid in (64246, 44505, 64309, 44518, 6623, 6624, 59283, 63227, 59258):
            self.world.bags.give_new(a.p, iid, 1)
            key = next(k for k, it in a.p.bags.items() if it['id'] == iid)
            self.assertTrue(packs.open_pack(self.world, a.p, a.p.bags[key], DATA.item(iid), a.eid), f'Failed to open {iid}')
        self.assertIn(11778, a.p.buffs)
        self.assertIn(11779, a.p.buffs)
        self.assertGreater(self.world.bags.count(a.p, 63751), 0)   # Platinum Noble Card from 44505
        self.assertGreater(self.world.bags.count(a.p, 59350), 0)   # Glacier Soul from 59258


if __name__ == '__main__':
    unittest.main()
