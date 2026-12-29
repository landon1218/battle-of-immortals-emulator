"""Round 3 deep system tests: Emblem carving, CC Talismans, Back/Soul gear upgrades, Pet Gear +10 skills,
22 fixed Pet Eggs, Pet Forge/Auction guards, Character Skillbooks & Stealth 8501, Action Books (22003 + 1013),
Odin's Blessing Exalted EXP, Energy Potions, Scroll of Binding, Impact Crystal, Fatecharms, Reward Packs,
timed item expiration, and new GM testing kits."""
import random
import struct
import time
import unittest
from unittest.mock import patch

from fake_client import A, ServerTest, give_levels
from boi import forge, gear, items, packets as P, pets, stats
from boi.data import DATA
from boi.skills import BOOK
from boi.systems import cosmos, activities, dungeons, field_level, pet_gear, tarot
from boi.wire import Packet, Writer


class Round3SystemsTests(ServerTest):
    async def test_cc_talismans_emblem_res_and_mount_speed(self):
        c = await self.player('GearAudit')
        p = c.p
        give_levels(self.srv, c, 100)

        # CC-duration Talisman (kind 59..62) on gear gives CC resistance
        self.assertEqual(gear.bonus(59, 10), [(A.FREEZE_RES, 0, 10)])
        self.assertEqual(gear.bonus(60, 12), [(A.STUN_RES, 0, 12)])
        self.assertEqual(gear.bonus(61, 8), [(A.SLEEP_RES, 0, 8)])
        self.assertEqual(gear.bonus(62, 15), [(A.SILENCE_RES, 0, 15)])
        # Emblem LV5 (20868, equip_slot 21) has bonus kind 164 (HurtResistance) -> PHYS_RES & MAGIC_RES
        base_pr, base_mr = p.attrs[A.PHYS_RES], p.attrs[A.MAGIC_RES]
        emb = self.world.new_item(20868, 1)
        p.equipment[21] = emb
        stats.recompute(p)
        self.assertGreater(p.attrs[A.PHYS_RES], base_pr)
        self.assertGreater(p.attrs[A.MAGIC_RES], base_mr)

        # Mantle of Haste (36578, kind 58 RiderMoveSpeed) adds speed only while riding
        p.equipment[13] = self.world.new_item(36578, 1)
        p.riding = False
        p.ride_speed = 0
        stats.recompute(p)
        walk_spd = p.attrs[A.SPEED]
        p.riding = True
        p.ride_speed = 60
        stats.recompute(p)
        ride_with_mantle = p.attrs[A.SPEED]
        del p.equipment[13]
        stats.recompute(p)
        ride_without_mantle = p.attrs[A.SPEED]
        self.assertGreater(ride_with_mantle, ride_without_mantle)
        self.assertGreater(ride_without_mantle, walk_spd)

    async def test_emblem_carving_wire_passive_and_active_procs(self):
        c = await self.player('Carver')
        p = c.p
        give_levels(self.srv, c, 100)
        p.attrs[A.COINS] = 5_000_000

        # Put Emblem LV5 (20868) + passive Engraving Blade 55028 (Critical Block III) in bag and carve via C2S 13519
        self.world.bags.give_new(p, 20868, 1)
        self.world.bags.give_new(p, 55028, 1)
        emb_key = next(k for k, it in p.bags.items() if it['id'] == 20868)
        blade_key = next(k for k, it in p.bags.items() if it['id'] == 55028)
        c.send(13519, 'HHI', emb_key[1], blade_key[1], 0)
        await c.quiet(.2)
        emb = p.bags[emb_key]
        self.assertEqual(emb.get('charm'), 55028)
        self.assertNotIn(blade_key, p.bags)

        # Wire layout at +0x5B must pack (2, 55028, 52, 10028)
        raw = items.pack(emb, 0, emb_key[1])
        self.assertEqual(struct.unpack_from('<BIBH', raw, 0x5B), (2, 55028, 52, 10028))

        # Equipping carved Emblem (slot 21) applies passive stats (55028: +5 CRIT_ODDS_SUB, 55031: +200 CRIT_HURT_SUB, 55034: +500 BE_HEALED_ADD)
        base_cb, base_cr, base_bh = p.attrs[A.CRIT_ODDS_SUB], p.attrs[A.CRIT_HURT_SUB], p.attrs[A.BE_HEALED_ADD]
        p.equipment[21] = emb
        stats.recompute(p)
        self.assertEqual(p.attrs[A.CRIT_ODDS_SUB], base_cb + 5)

        emb['charm'] = 55031
        stats.recompute(p)
        self.assertEqual(p.attrs[A.CRIT_HURT_SUB], base_cr + 200)

        emb['charm'] = 55034
        stats.recompute(p)
        self.assertEqual(p.attrs[A.BE_HEALED_ADD], base_bh + 500)

        # Active procs on combat blow: self-buff (55013 -> 12113), self-heal (55019), enemy AOE debuff (55001 -> 12101)
        mob = next(m for m in p.map.monsters.values() if m.row.fights and not m.dead)
        with patch.object(random, 'random', return_value=0.0):
            emb['charm'] = 55013
            p.cooldowns.clear()
            self.world.emit('blow', p, mob, 100)
            self.assertIn(12113, p.buffs)

            emb['charm'] = 55019
            p.cooldowns.clear()
            p.hp = max(1, p.max_hp - 15000)
            before_hp = p.hp
            self.world.emit('blow', p, mob, 100)
            self.assertGreater(p.hp, before_hp)

            emb['charm'] = 55001
            p.cooldowns.clear()
            self.world.emit('blow', p, mob, 100)
            self.assertIn(12101, mob.buffs)

    async def test_back_gear_and_soul_gear_upgrades(self):
        c = await self.player('Upgrader')
        p = c.p
        give_levels(self.srv, c, 90)
        p.attrs[A.COINS] = 5_000_000

        # Kind 1: Back Gear (36301) + Eternal Strength Essence (64040)
        self.world.bags.give_new(p, 36301, 1)
        self.world.bags.give_new(p, 64040, 1)
        bk_key = next(k for k, it in p.bags.items() if it['id'] == 36301)
        bk = p.bags[bk_key]
        c.send(13532, 'QHHBB', bk['guid'], 64040, 0, 0, 1)
        await c.quiet(.2)
        self.assertTrue(bk.get('rand'))
        self.assertEqual(self.world.bags.count(p, 64040), 0)

        # Non-upgradeable Back Gear (36102) must fail
        self.world.bags.give_new(p, 36102, 1)
        self.world.bags.give_new(p, 64040, 1)
        bad_bk = next(it for it in p.bags.values() if it['id'] == 36102)
        c.send(13532, 'QHHBB', bad_bk['guid'], 64040, 0, 0, 1)
        await c.quiet(.2)
        self.assertFalse(bad_bk.get('rand'))

        # Kind 2: LV45 purified Soul Gear (19601) + 20 Basic Soulcrystal (61074) -> LV60 purified (19606)
        self.world.bags.give_new(p, 19601, 1)
        self.world.bags.give_new(p, 61074, 20)
        axe = next(it for it in p.bags.values() if it['id'] == 19601)
        c.send(13532, 'QHHBB', axe['guid'], 61074, 0, 0, 2)
        await c.quiet(.2)
        self.assertEqual(axe['id'], 19606)
        self.assertEqual(self.world.bags.count(p, 61074), 0)

        # Kind 5: LV75 purified Soul Gear (19611) + 25 Medium Soulcrystal (61082) -> LV90 purified (19616)
        self.world.bags.give_new(p, 19611, 1)
        self.world.bags.give_new(p, 61082, 25)
        sw = next(it for it in p.bags.values() if it['id'] == 19611)
        c.send(13532, 'QHHBB', sw['guid'], 61082, 0, 0, 5)
        await c.quiet(.2)
        self.assertEqual(sw['id'], 19616)

        # Right-click Soulcrystal exchange (61075 -> 3x 61072) & fragment merge (5x 61076 -> 1x 61072)
        self.world.bags.give_new(p, 61075, 1)
        k = next(k for k, it in p.bags.items() if it['id'] == 61075)
        self.world.bags.use(p, k, 0)
        self.assertEqual(sum(self.world.bags.count(p, i) for i in (61072, 61073)), 3)
        self.world.bags.give_new(p, 61076, 5)
        k = next(k for k, it in p.bags.items() if it['id'] == 61076)
        self.world.bags.use(p, k, 0)
        self.assertEqual(sum(self.world.bags.count(p, i) for i in (61072, 61073)), 4)

    async def test_pet_gear_plus10_skills_removal_auction_and_22_eggs(self):
        c = await self.player('PetAuditor')
        p = c.p
        give_levels(self.srv, c, 130)
        p.attrs[A.COINS] = 10_000_000

        # Find Pet Gear pieces whose +10 reward is passive (141 +4000 HP, 153 +90 Atk) and active (197, 198, 190)
        piece_for = {}
        for iid in range(49505, 49569):
            inf = pet_gear.info(iid)
            if not inf:
                continue
            for rk, rv in inf.rewards:
                if rk == pet_gear.SKILL and rv in (141, 153, 197, 198, 190):
                    piece_for.setdefault(rv, iid)
        self.assertEqual(set(piece_for), {141, 153, 197, 198, 190})

        d = pets.make(pets.by_name()['devourer plant'], 130, 4)
        d['types'], d['skills'] = [1, 4], [9001, 0]
        self.world.pets.add(p, d)
        base_hp = pets.stats(d)[A.MAX_HP]

        # Equip +10 piece with 141 (+4000 HP) and verify stat boost & all_skills
        it_141 = self.world.new_item(piece_for[141], 1)
        pet_gear.state(it_141)['level'] = 10
        d['gear'] = {'2': it_141}
        self.assertIn(141, pet_gear.pet_skills(d))
        self.assertGreaterEqual(pets.stats(d)[A.MAX_HP], base_hp + 4000)

        # Equip +10 pieces with 197 (Advanced Defense) and 198 (Self-heal) and manually cast via 11002
        it_197 = self.world.new_item(piece_for[197], 1)
        pet_gear.state(it_197)['level'] = 10
        it_198 = self.world.new_item(piece_for[198], 1)
        pet_gear.state(it_198)['level'] = 10
        d['gear']['0'] = it_197
        d['gear']['1'] = it_198
        self.world.pets.summon(p, d)
        c.send(11002, 'IIHff', p.pet.eid, p.pet.eid, 197, 0.0, 0.0)
        c.send(11002, 'IIHff', p.pet.eid, p.pet.eid, 198, 0.0, 0.0)
        await c.quiet(.2)
        self.assertIn(4197, p.pet.buffs)
        self.assertIn(4198, p.pet.buffs)
        self.world.pets.recall(p)

        # Auction must reject fused pet, awakening pet, and pet wearing bound gear
        d['gear']['2']['bound'] = 1
        code, _ = self.world.auction.post(p, 3, d['guid'], 1, 100, 60, 1, '')
        self.assertEqual(code, 7)
        d['gear']['2'].pop('bound', None)
        p.vars['fusion'] = d['guid']
        code, _ = self.world.auction.post(p, 3, d['guid'], 1, 100, 60, 1, '')
        self.assertEqual(code, 7)
        p.vars.pop('fusion', None)

        # Pet Skill Removal Charm 64182 & 64183 work at pet NPC (1530 in Atlantis 475)
        self.world.teleport(p, 475, 175.0, 155.0)
        npc = next(n for n in p.map.npcs.values() if n.npc_id == 1530)
        p.x, p.y = npc.x, npc.y
        self.world.bags.give_new(p, 64182, 1)
        ch = next(it for it in p.bags.values() if it['id'] == 64182)
        c.send(17528, 'QQH', d['guid'], ch['guid'], 0)
        await c.quiet(.2)
        self.assertEqual(d['skills'][0], 0)

        # Every fixed egg in EGG_ALIASES resolves to a real Pet.slk kind and hatches cleanly
        p.vars['pet_room'] = 40
        for egg_id, expected_kind in pets.EGG_ALIASES.items():
            self.assertIn(expected_kind, pets.kinds())
            if egg_id in (62503, 62537, 62545, 62554, 62597, 62598):
                before = len(p.pets)
                self.world.bags.give_new(p, egg_id, 1)
                k = next(k for k, it in p.bags.items() if it['id'] == egg_id)
                self.world.bags.use(p, k, 0)
                self.assertEqual(len(p.pets), before + 1, f'Egg {egg_id} failed to hatch')
                self.assertEqual(p.pets[-1]['type'], expected_kind)

    async def test_character_skillbooks_pages_stealth_and_action_books(self):
        c = await self.player('Scholar', 1)
        p = c.p
        give_levels(self.srv, c, 115)
        # Remove learnable skillbook skills first so we can learn them cleanly from books
        for sid in (8034, 8026, 8022, 8025, 8021, 8501):
            p.skills.pop(sid, None)

        # 20 pages (64251) -> skillbook 64256 -> learns 8021
        self.world.bags.give_new(p, 64251, 20)
        k = next(k for k, it in p.bags.items() if it['id'] == 64251)
        self.world.bags.use(p, k, 0)
        self.assertEqual(self.world.bags.count(p, 64256), 1)

        for book_id, want_sid in ((44525, 8034), (59284, 8026), (59273, 8022), (59278, 8025), (64256, 8021), (64261, 8501)):
            if book_id != 64256:
                self.world.bags.give_new(p, book_id, 1)
            k = next(k for k, it in p.bags.items() if it['id'] == book_id)
            self.world.bags.use(p, k, 0)
            self.assertIn(want_sid, p.skills, f'Book {book_id} did not teach {want_sid}')

        # Force of the Creator (44705) adds +5 Exalted Skill Points
        before_pts = p.attrs.get(A.FIELD_POINTS, 0)
        self.world.bags.give_new(p, 44705, 1)
        k = next(k for k, it in p.bags.items() if it['id'] == 44705)
        self.world.bags.use(p, k, 0)
        self.assertEqual(p.attrs[A.FIELD_POINTS], before_pts + 5)

        # Stealth (8501): applies 10501 immunity, blocks hit, breaks on casting another skill
        self.world.combat.use(p, p.eid, 8501)
        self.assertIn(10501, p.buffs)
        mob = next(m for m in p.map.monsters.values() if m.row.fights and not m.dead)
        p.x, p.y = mob.x + 1, mob.y
        self.assertEqual(self.world.combat.hit(mob, p, BOOK.get(9502, 1))[0], 0)
        p.cooldowns.clear()
        self.world.combat.use(p, mob.eid, 9501)
        self.assertNotIn(10501, p.buffs)

        # Action Books (61101 -> 57004, 61106 -> 57001): send 22003 and persist in 1013 +0xEA85
        c.forget()
        self.world.bags.give_new(p, 61101, 1)
        k = next(k for k, it in p.bags.items() if it['id'] == 61101)
        self.world.bags.use(p, k, 0)
        pkt = await c.expect(22003)
        self.assertEqual(pkt.get('HH', 12), (0, 57004))
        self.assertIn(57004, p.vars['emotes'])
        rec = P.player_record(p.role, p, DATA.role_template, 1)
        self.assertEqual(struct.unpack_from('<H', rec, 0xEA85)[0], 57004)

    async def test_odins_blessing_energy_binding_impact_fatecharms_packs_and_expiry(self):
        c = await self.player('RewardTester')
        p = c.p
        give_levels(self.srv, c, 120)
        field_level.set_level(self.world, p, 5)
        p.attrs[A.COINS] = 10_000_000
        p.bag_sizes = [70, 70, 70, 70]

        # Odin's Blessing (24304) must award regular EXP and Exalted EXP separately!
        p.vars['blessing'] = {'exp': 20000, 'field': 10000, 'quests': []}
        before_exp, before_fexp = p.attrs.get(A.EXP, 0), p.attrs.get(A.FIELD_EXP, 0)
        c.send(24304, 'B', 1)                      # 100% for coins
        await c.quiet(.2)
        self.assertGreaterEqual(p.attrs[A.EXP], before_exp + 20000)
        self.assertGreaterEqual(p.attrs[A.FIELD_EXP], before_fexp + 10000)

        # Energy Potion (6064 +800, 6067 full) + 1013 offset 0xEA
        p.attrs[A.ENERGY] = 1000
        self.world.bags.give_new(p, 6064, 1)
        k = next(k for k, it in p.bags.items() if it['id'] == 6064)
        self.world.bags.use(p, k, 0)
        self.assertEqual(p.attrs[A.ENERGY], 1800)
        rec = P.player_record(p.role, p, DATA.role_template, 1)
        self.assertEqual(struct.unpack_from('<I', rec, 0xEA)[0], 1800)

        # Scroll of Binding (60001 -> 60002 with 10 uses, pack +0x14, teleport & decrement)
        orig_map, orig_x, orig_y = p.map_id, p.x, p.y
        self.world.bags.give_new(p, 60001, 1)
        k = next(k for k, it in p.bags.items() if it['id'] == 60001)
        self.world.bags.use(p, k, 0)
        k2, it2 = next((k, it) for k, it in p.bags.items() if it['id'] == 60002)
        self.assertEqual(it2['bind_pos'][0], orig_map)
        self.assertEqual(it2['bind_pos'][3], 10)
        raw = items.pack(it2, *k2)
        self.assertEqual(struct.unpack_from('<IB', raw, 0x14)[0], orig_map)
        self.assertEqual(raw[0x20], 10)
        self.world.teleport(p, 475, 175.0, 155.0)
        p.ready = True
        self.world.bags.use(p, k2, 0)
        self.assertEqual(p.map_id, orig_map)
        self.assertEqual(it2['bind_pos'][3], 9)

        # Impact Crystal (63299) stuns target in Outer Starway (186)
        self.world.teleport(p, 186, 164.0, 161.0)
        p.ready = True
        mob = next((m for m in p.map.monsters.values() if m.row.fights and not m.dead), None)
        if mob is None:
            row = next(m for m in DATA.monsters.values() if m.fights)
            mob = p.map.spawn_group(row, p.x + 2, p.y, 1)[0]
        p.x, p.y = mob.x + 2, mob.y
        self.world.bags.give_new(p, 63299, 1)
        k = next(k for k, it in p.bags.items() if it['id'] == 63299)
        self.world.bags.use(p, k, mob.eid)
        self.assertIn(10631, mob.buffs)

        # Fatecharms: Milla (54074 x6 -> 12516), Misha (54108 x6 -> 12517), Loki (54087), Arethusa (54054), Titan (54070), Constellation (54101)
        self.world.bags.give_new(p, 54074, 6)
        self.world.bags.use(p, next(k for k, it in p.bags.items() if it['id'] == 54074), 0)
        self.assertIn(12516, tarot.state(p)['cards'])
        self.world.bags.give_new(p, 54108, 6)
        self.world.bags.use(p, next(k for k, it in p.bags.items() if it['id'] == 54108), 0)
        self.assertIn(12517, tarot.state(p)['cards'])
        for fid in (54087, 54054, 54070, 54101):
            self.world.bags.give_new(p, fid, 1)
            k = next(k for k, it in p.bags.items() if it['id'] == fid)
            self.world.bags.use(p, k, 0)
            self.assertNotIn(k, p.bags)

        # Reward packs: Asteroid Fragment (20 -> 5627), 44533, 4972, 53863, 44250, 44713, 59227, 59555, 63425, 6070
        self.world.bags.give_new(p, 5702, 20)
        self.world.bags.use(p, next(k for k, it in p.bags.items() if it['id'] == 5702), 0)
        self.assertEqual(self.world.bags.count(p, 5627), 1)

        self.world.bags.give_new(p, 44533, 1)
        self.world.bags.use(p, next(k for k, it in p.bags.items() if it['id'] == 44533), 0)
        self.assertEqual(self.world.bags.count(p, 62610), 1)
        self.assertEqual(self.world.bags.count(p, 44386), 1)

        self.world.bags.give_new(p, 4972, 1)
        self.world.bags.use(p, next(k for k, it in p.bags.items() if it['id'] == 4972), 0)
        self.assertTrue(any(it['id'] in (43000, 43001, 43002, 43003) for it in p.bags.values()))

        self.world.bags.give_new(p, 53310, 1)
        self.world.bags.give_new(p, 53863, 1)
        self.world.bags.use(p, next(k for k, it in p.bags.items() if it['id'] == 53863), 0)
        self.assertEqual(self.world.bags.count(p, 53317), 1)

        self.world.bags.give_new(p, 4913, 5)
        self.world.bags.give_new(p, 44250, 1)
        self.world.bags.use(p, next(k for k, it in p.bags.items() if it['id'] == 44250), 0)
        self.assertEqual(self.world.bags.count(p, 4917), 1)

        self.world.bags.give_new(p, 44713, 3)
        self.world.bags.use(p, next(k for k, it in p.bags.items() if it['id'] == 44713), 0)
        self.assertEqual(self.world.bags.count(p, 20273), 1)

        p.titles.add(21)                                    # the original Soul Badge is for Demigods
        cosmos.state(p).update(rank=1, deity=0)
        dungeons.used(p, 'garden')[1] = 3
        self.world.bags.give_new(p, 59227, 1)
        self.world.bags.use(p, next(k for k, it in p.bags.items() if it['id'] == 59227), 0)
        self.assertEqual(dungeons.used(p, 'garden')[1], 2)

        for pack_id in (12827, 12880, 44138, 44702, 50026, 59226, 59130, 59155, 59269, 59221, 59259, 59555, 63425, 6070):
            self.world.bags.give_new(p, pack_id, 1)
            k = next(k for k, it in p.bags.items() if it['id'] == pack_id)
            self.world.bags.use(p, k, 0)
            self.assertEqual(self.world.bags.count(p, pack_id), 0, f'Pack {pack_id} was not consumed')

        # Timed item expiration sweep removes expired bag & equipped items
        self.world.bags.give_new(p, 6001, 1, expires=int(time.time()) - 10)
        exp_key = next(k for k, it in p.bags.items() if it['id'] == 6001 and it.get('expires'))
        p.equipment[16] = self.world.new_item(36301, 1, expires=int(time.time()) - 10)
        self.world.bags.expire_items(p)
        self.assertNotIn(exp_key, p.bags)
        self.assertNotIn(16, p.equipment)

    async def test_new_gm_kits_and_empty_arg_safety(self):
        c = await self.player('GMKitTest')
        p = c.p
        p.gm = 1
        from boi import chat
        for kit in ('engrave', 'books', 'petgear', 'events'):
            p.bags.clear()
            chat.command(self.world, p, 'kit ' + kit)
            self.assertTrue(p.bags, f'.kit {kit} gave no items')
        # Empty-arg GM commands must not crash
        for cmd in ('dungeon', 'war', 'fort', 'arena', 'warsoul'):
            chat.command(self.world, p, cmd)


if __name__ == '__main__':
    unittest.main()
