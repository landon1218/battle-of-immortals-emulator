"""Tests for GM commands & testing kits, Premium Shop overhaul, consumable buff/MP potions,
PK protection/safe zones, pet trading, paired emotes, and NPC functions 44 & 73."""
import asyncio
import struct
import time
import unittest

from fake_client import A, ServerTest, give_levels
from boi import combat, mall, pets
from boi.data import DATA
from boi.systems import gm_kits
from boi.wire import Writer


def say(c, text):
    w = Writer(12002, c.eid).u8(0).u32(0).u32(0).string('').string('').raw(bytes(10)).string(text).raw(bytes(2)).u16(0).u16(0).u8(0).u8(0)
    c.writer.write(c.tx.encode(w.build()))


class EverythingChecks(ServerTest):
    async def test_consumable_buffs_and_quest_potions(self):
        c = await self.player('Alch')
        p = c.p
        give_levels(self.srv, c, 45)
        hp_before = p.max_hp
        # Blood of Deities (6034 -> skill 9651 -> status 11651: +10% Max HP)
        self.world.bags.give_new(p, 6034, 1)
        key = next(k for k, it in p.bags.items() if it['id'] == 6034)
        c.send(17002, 'BBI', *key, c.eid)
        await c.quiet(.3)
        self.assertIn(11651, p.buffs)
        self.assertGreater(p.max_hp, hp_before)

        # Pineapple (6024 -> skill 9706 -> status 11706: MP recovery over time)
        p.mp = 10
        self.world.bags.give_new(p, 6024, 1)
        key = next(k for k, it in p.bags.items() if it['id'] == 6024)
        c.send(17002, 'BBI', *key, c.eid)
        await c.quiet(.3)
        self.assertIn(11706, p.buffs)
        p.buffs[11706].next_tick = time.monotonic() - 1
        self.world.combat.tick_statuses(p, time.monotonic())
        self.assertGreater(p.mp, 10)

        # Mermaid Potion LV1 (6212 -> status 11564, required by Q84)
        self.world.bags.give_new(p, 6212, 1)
        key = next(k for k, it in p.bags.items() if it['id'] == 6212)
        c.send(17002, 'BBI', *key, c.eid)
        await c.quiet(.3)
        self.assertIn(11564, p.buffs)

        # Q1405 (Look for Crystal Sphere) auto-grants Metamorphosis buff 10590 on accept
        q1405 = self.world.quests.all[1405]
        if q1405.before:
            p.quests_done[q1405.before] = [1, int(time.time()), 1]
        self.assertEqual(self.world.quests.accept(p, q1405), 0)
        self.assertIn(10590, p.buffs)

    async def test_pvp_pk_protect_and_safe_zones(self):
        a, b = await self.player('Red'), await self.player('Blue', 3)
        give_levels(self.srv, a, 50)
        give_levels(self.srv, b, 50)
        await a.quiet(.3)
        a.send(17602, 'B', 1)          # PK mode ON
        await a.quiet(.2)
        # Safe zone (Expedition Camp 128) blocks open-world PK
        self.assertFalse(self.world.combat.hostile(a.p, b.p))
        # Move both to an open-world map (map 21 Nordic Lands)
        await self.go(a, 150, 150, 21)
        await self.go(b, 152, 150, 21)
        self.assertTrue(self.world.combat.hostile(a.p, b.p))
        # White-name protection (bit 1) blocks attacking white-name b
        a.send(17603, 'B', combat.PROTECT_WHITE)
        await a.quiet(.2)
        self.assertFalse(self.world.combat.hostile(a.p, b.p))
        # Marking b as red-name allows attacking with PROTECT_WHITE, blocked by PROTECT_RED
        b.p.vars['pk_value'] = 2
        self.assertTrue(self.world.combat.hostile(a.p, b.p))
        a.send(17603, 'B', combat.PROTECT_RED)
        await a.quiet(.2)
        self.assertFalse(self.world.combat.hostile(a.p, b.p))
        # Newbie (<30) protection
        b.p.vars['pk_value'] = 0
        b.p.attrs[A.LEVEL] = 15
        a.send(17603, 'B', 0)
        await a.quiet(.2)
        self.assertFalse(self.world.combat.hostile(a.p, b.p))

    async def test_pet_trade(self):
        a, b = await self.player('Tamer'), await self.player('Buyer', 2)
        give_levels(self.srv, a, 40)
        give_levels(self.srv, b, 40)
        pet = pets.make(next(iter(pets.kinds().values())), 20, 3)
        self.world.pets.add(a.p, pet)
        await a.quiet(.3)
        a.forget(), b.forget()

        a.send(16502, 'I', b.eid)
        await b.expect(16507)
        b.send(16503, 'HI', 1, a.eid)
        await a.expect(16508)
        # a locks pet + 0 items + 0 coins; b locks 0 items + 0 pets + 500 coins
        body_a = bytes(61) + struct.pack('<B3QI', 1, pet['guid'], 0, 0, 0)
        body_b = bytes(61) + struct.pack('<B3QI', 0, 0, 0, 0, 500)
        self.assertEqual((len(body_a), len(body_b)), (0x5A, 0x5A))
        a.send(16504, raw=body_a)
        await a.expect(16509)
        offer = await b.expect(16510)
        self.assertEqual((len(offer), offer.raw[0x3C7], offer.get('Q', 0x3C8)), (0x411, 1, pet['guid']))
        b.send(16504, raw=body_b)
        await b.expect(16509)
        a.send(16506)
        b.send(16506)
        self.assertEqual((await a.expect(16513)).get('H', 12), 0)
        self.assertEqual(len(a.p.pets), 0)
        self.assertEqual(len(b.p.pets), 1)
        self.assertEqual(b.p.pets[0]['guid'], pet['guid'])
        self.assertEqual(a.p.attrs[A.COINS], 1500)

    async def test_paired_emotes(self):
        a, b = await self.player('EmoA'), await self.player('EmoB', 2)
        await a.quiet(.4)
        a.forget(), b.forget()
        # Solo emote (57003 Sit) broadcasts 22007 directly
        a.send(22006, 'HIfffB', 57003, 0, 0.0, 0.0, 0.0, 0)
        self.assertEqual((await b.expect(22007)).get('H', 22), 57003)
        # Paired emote (57036 Embrace) sends 22010 invite -> decline sends 22011 -> accept broadcasts 22007
        a.send(22006, 'HIfffB', 57036, b.eid, 10.0, 20.0, 1.5, 0)
        inv = await b.expect(22010)
        self.assertEqual(inv.get('IH', 12), (a.eid, 57036))
        b.send(22011, 'BIHfff', 0, a.eid, 57036, 10.0, 20.0, 1.5)
        self.assertEqual((await a.expect(22011)).get('B', 12), 0)
        a.send(22006, 'HIfffB', 57036, b.eid, 10.0, 20.0, 1.5, 0)
        await b.expect(22010)
        b.send(22011, 'BIHfff', 1, a.eid, 57036, 10.0, 20.0, 1.5)
        play = await a.expect(22007)
        self.assertEqual(play.get('HIIH', 12), (0, a.eid, b.eid, 57036))

    async def test_npc_functions_44_and_73(self):
        c = await self.player('Shopper')
        # NPC 184 Warren (Expedition Union Member) offers function 44 and stocks Expedition goods
        eid = await self.beside(c, 184)
        npc = c.p.map.npcs[eid]
        self.assertIn(44, self.world.shops.functions(npc))
        self.assertTrue(self.world.shops.stock(npc))
        c.send(16602, 'I', eid)
        self.assertGreater((await c.expect(16605)).get('H', 18), 0)
        # NPC 1526 Kardanny (General Merchant) offers function 73 (Check vending list)
        eid2 = await self.beside(c, 1526)
        self.assertIn(73, self.world.shops.functions(c.p.map.npcs[eid2]))

    async def test_premium_shop_complete(self):
        c = await self.player('Vip')
        offers = mall.offers()
        self.assertLessEqual(len(offers), mall.SLOTS)
        # Every tab & sub-tab populated
        for money, tab in ((A.ZEN, mall.NEW_TAB), (A.ZEN, mall.POPULAR), (A.ZEN, mall.HOT_PACKS),
                           (A.ZEN, mall.UTILITY), (A.ZEN, mall.SPECIAL), (A.ZEN, mall.FORTIFY),
                           (A.ZEN, mall.GEMS), (A.ZEN, mall.MALE), (A.ZEN, mall.FEMALE),
                           (A.ZEN, mall.MISC), (A.ZEN, mall.RIDES), (A.ZEN, mall.MOUNT_GEMS),
                           (A.ZEN, mall.EGGS), (A.ZEN, mall.BOOKS), (A.ZEN, mall.REMEDIES),
                           (A.ZEN, mall.BUFFS), (A.ZEN, mall.PACKS), (A.CREDIT, mall.CREDIT),
                           (A.SALARY, mall.SALARY), (A.BONUS, mall.BONUS)):
            self.assertTrue(any((o.tab, o.sub) == tab and o.money == money for o in offers.values()), f'Empty tab {money} {tab}')
        # All 11 in-window shop strips populated
        for bit in (mall.IN_BAG, mall.IN_COMBINE, mall.IN_GLOW, mall.IN_BLESS, mall.IN_EMBED, mall.IN_UPGEM,
                    mall.IN_ASTEROID, mall.IN_APPRAISE, mall.IN_INHERIT, mall.IN_PET_SEAL, mall.IN_GEAR_SEAL):
            self.assertTrue(any(o.flags & bit for o in offers.values()), f'Empty shop strip 0x{bit:x}')
        # Buy a Platinum Noble Card (63752) with ZEN and activate it
        c.p.attrs[A.ZEN] = 10000
        noble_offer = next(o for o in offers.values() if o.item.id == 63752 and o.money == A.ZEN)
        c.send(16803, 'IHI', noble_offer.slot, 1, noble_offer.cost)
        self.assertEqual((await c.expect(16805)).get('H', 12), 0)
        key = next(k for k, it in c.p.bags.items() if it['id'] == 63752)
        c.send(17002, 'BBI', *key, c.eid)
        await c.expect(11038)
        from boi.systems import noble
        self.assertTrue(noble.active(c.p))

    async def test_gm_commands_and_all_kits(self):
        a, b = await self.player('GameMaster'), await self.player('Buddy', 2)
        a.p.gm = 1
        await a.quiet(.3)
        # Test utility GM commands
        for cmd in ('.gmhelp kit', '.bagexpand', '.god on', '.speed 150', '.currency all 5000',
                    '.noble 30', '.title 21', '.mount 1', '.buff 11651 1 60', '.unbuff',
                    '.amity Buddy 15000', '.respec', '.nocd', '.gearset 60 5', '.class 4',
                    '.pk 3', '.pk clear', '.code', '.searchnpc Gaya', '.searchmob Scorpion',
                    '.searchmap Olympus', '.searchquest Mortal', '.raffle wheel', '.mallbuy 1 2', '.verify'):
            say(a, cmd)
        await a.quiet(.5)
        self.assertTrue(a.p.vars.get('gm_god'))
        self.assertEqual(a.p.vars.get('gm_speed'), 150)
        self.assertEqual(a.p.profession, 4)
        self.assertEqual(a.p.bag_sizes[0], 70)
        self.assertIn(21, a.p.titles)
        self.assertIn(1, a.p.mounts)
        self.assertGreaterEqual(self.world.friends.amity(a.eid, b.eid), 15000)
        # Verify god mode blocks all damage
        self.assertEqual(gm_kits._gm_soak(a.p, 9999), 0)
        # Teleport shortcuts (verify Olympus=44 & Sunken=537 & Trials=116)
        for place, expected_map in (('olympus', 44), ('sunken', 537), ('trials', 116)):
            say(a, '.tp ' + place)
            self.assertEqual((await a.expect(1020)).get('I', 12), expected_map)
            await a.loaded()

        # Run EVERY single testing kit and verify no exceptions
        for kit_name in gm_kits.KITS:
            say(a, '.clean')
            await a.quiet(.05)
            say(a, '.kit ' + kit_name)
            await a.quiet(.15)
        self.assertEqual(a.p.level, 120)
        self.assertGreaterEqual(a.p.field_level, 30)
        self.assertGreater(len(a.p.equipment), 5)
        self.assertGreater(len(a.p.pets), 0)
        self.assertGreater(len(a.p.mounts), 0)

    async def test_mall_cleanliness_gaya_raffle_rename_and_title_quest(self):
        c = await self.player('Renamer')
        p = c.p
        give_levels(self.srv, c, 80)
        # 1. Zero N/A or non-ASCII items in Marketplace, and every pack in Mall opens cleanly
        offers = mall.offers()
        for o in offers.values():
            nm = o.item.name.strip()
            self.assertTrue(nm and nm.isascii() and not nm.startswith('N/A'), f'Bad mall item {o.item.id} {nm!r}')
            self.assertGreater(o.cost, 0)
        p.bag_sizes = [70, 70, 70, 70]
        from boi.systems import packs, gaya
        opened = 0
        for o in offers.values():
            if o.tab == 1024:
                p.bags.clear()
                self.world.bags.give_new(p, o.item.id, 1)
                key = next(k for k, it in p.bags.items() if it['id'] == o.item.id)
                self.assertTrue(packs.open_pack(self.world, p, p.bags[key], o.item, p.eid), f'Mall pack {o.item.id} {o.item.name!r} failed to open')
                opened += 1
        self.assertGreater(opened, 20)

        # 2. Deluxe Purse -> Gaya coin -> Gaya exchange (NPC 1574)
        p.bags.clear()
        self.world.bags.give_new(p, gaya.PURSE, 1)
        key = next(k for k, it in p.bags.items() if it['id'] == gaya.PURSE)
        c.send(17002, 'BBI', *key, c.eid)
        await c.quiet(.2)
        coin = next((cid for cid in (gaya.DIAMOND, gaya.PLATINUM, gaya.SILVER, gaya.BRONZE) if self.world.bags.count(p, cid)), 0)
        self.assertTrue(coin)
        kind = next(k for cid, k, _ in gaya.OFFERS if cid == coin)
        gaya.exchange(self.world, p, coin, kind)
        self.assertEqual(self.world.bags.count(p, coin), 0)
        self.assertGreater(len(p.bags), 0)

        # 3. Raffle card (Noble Box 63753, 12-cover raffle)
        self.world.bags.give_new(p, 63753, 1)
        key = next(k for k, it in p.bags.items() if it['id'] == 63753)
        c.send(17002, 'BBI', *key, c.eid)
        await c.expect(22110)
        c.send(22102)
        await c.expect(22103)
        c.send(22104)
        await c.expect(22105)
        c.send(22106)
        await c.quiet(.2)

        # 4. Name-Changing Elixir (3501) -> 18703 -> 1358 rename -> 1359
        self.world.bags.give_new(p, 3501, 1)
        key = next(k for k, it in p.bags.items() if it['id'] == 3501)
        c.send(17002, 'BBI', *key, c.eid)
        await c.expect(18703)
        c.send(1358, raw=b'NewHeroName'.ljust(15, b'\0'))
        await c.expect(1359)
        self.assertEqual(p.name, 'NewHeroName')

        # 5. Eating Pure Devil Fruit (12260) grants Title 21 AND auto-starts Q173 (The World Tree)
        self.world.bags.give_new(p, 12260, 1)
        key = next(k for k, it in p.bags.items() if it['id'] == 12260)
        c.send(17002, 'BBI', *key, c.eid)
        await c.quiet(.2)
        self.assertIn(21, p.titles)
        self.assertIn(173, p.quests)

    async def test_full_kit_persistence_relogin(self):
        from fake_client import FakeClient
        c = await self.player('PersistHero', 1)
        c.p.gm = 1
        say(c, '.class 5')
        say(c, '.kit full')
        await c.quiet(.3)
        rid = c.eid
        lvl, flvl, prof = c.p.level, c.p.field_level, c.p.profession
        n_eq, n_pets, n_mounts, zen = len(c.p.equipment), len(c.p.pets), len(c.p.mounts), c.p.attrs[A.ZEN]
        c.close()
        await asyncio.sleep(.3)
        c2 = FakeClient(c.name)
        await c2.login(self.srv.port)
        await c2.enter(rid)
        p2 = self.world.players[rid]
        self.assertEqual((p2.level, p2.field_level, p2.profession), (lvl, flvl, prof))
        self.assertEqual((len(p2.equipment), len(p2.pets), len(p2.mounts), p2.attrs[A.ZEN]), (n_eq, n_pets, n_mounts, zen))
        from boi.systems import noble
        self.assertTrue(noble.active(p2))
        self.assertIn(21, p2.titles)
        c2.close()


if __name__ == '__main__':
    unittest.main()
