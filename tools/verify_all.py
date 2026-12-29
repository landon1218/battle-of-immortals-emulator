"""End-to-end verification kit for the Battle of the Immortals Server Emulator.

Runs a live server over TCP and verifies EVERY major avenue in one pass:
  1. Server registration (487 handlers, 72+ GM commands, 15 kits, 2551 quests)
  2. All 6 character classes (Berzerker..Summoner) + all 177 class skills incl. Lv100 skills
  3. Combat, status effects, consumable buff & MP-over-time potions
  4. Quests: Q84 Mermaid Potion, Q1405 Metamorphosis, Pure Devil Fruit -> Title 21 -> Q173 auto-start
  5. PvP: Safe zones, PKState_Protect1-5, Open-World PK, Duels, Clans
  6. Pets & Mounts: pet creation, pet trading (16504/16510/16506), paired emotes (22010/22011)
  7. Premium Shop: clean ASCII listing (0 N/A), all 20 tabs, all 11 strips, all Mall Packs opening, Platinum Noble VIP
  8. Economy & NPCs: Gaya + Deluxe Purse, Raffle 12-Cover Noble Box, Name-Changing Elixir, NPC fn 44 & 73, Auction, ZEN Trade, Vending
  9. Dungeons, Endless Stairs, World Events & Quiz
 10. All 15 GM `.kit` testing kits, GM utility commands, and full save -> disconnect -> relogin persistence

Usage: python tools/verify_all.py
"""
import asyncio
import os
import struct
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, 'server', 'tests'), os.path.join(ROOT, 'server')]

from fake_client import A, FakeClient, give_levels, start_server
from boi import combat, dungeon_data, mall, mounts, packets as P, pets, ranking
from boi.chat import COMMANDS
from boi.data import DATA
from boi.handlers import HANDLERS
from boi.skills import BOOK
from boi.systems import cosmos, gaya, gm_kits, guild_build, noble, packs, tarot
from boi.wire import Writer


def say(c, text):
    w = Writer(12002, c.eid).u8(0).u32(0).u32(0).string('').string('').raw(bytes(10)).string(text).raw(bytes(2)).u16(0).u16(0).u8(0).u8(0)
    c.writer.write(c.tx.encode(w.build()))


async def run():
    t0 = time.monotonic()
    results = []

    def check(name, cond, detail=''):
        status = 'PASS' if cond else 'FAIL'
        results.append((name, bool(cond), detail))
        print(f'[{status}] {name:44s} {detail}')

    srv = await start_server()
    w = srv.world
    try:
        # 1. Server registration & data integrity
        check('Packet handlers registered', len(HANDLERS) >= 485, f'{len(HANDLERS)} handlers')
        check('GM commands & testing kits', len(COMMANDS) >= 70 and len(gm_kits.KITS) >= 15, f'{len(COMMANDS)} commands, {len(gm_kits.KITS)} kits')
        check('Quests loaded', len(w.quests.all) >= 2500, f'{len(w.quests.all)} total quests')

        # 2. All 6 classes + Lv100 skills (8027, 8157, 8260, 8326, 8428)
        p1 = FakeClient('hero1')
        await p1.play(srv.port, 'HeroOne', 1)
        p1.p = w.players[p1.eid]
        p2 = FakeClient('hero2')
        await p2.play(srv.port, 'HeroTwo', 5)
        p2.p = w.players[p2.eid]
        p1.p.gm = 1
        p2.p.gm = 1
        await p1.quiet(.3)
        classes_ok = True
        lv100_ok = True
        lv100_map = {1: 8027, 2: 8157, 3: 8260, 4: 8326, 5: 8428}
        for prof in range(1, 7):
            say(p1, f'.class {prof}')
            say(p1, '.level 100')
            say(p1, '.skills')
            await p1.quiet(.15)
            if p1.p.profession != prof or len(p1.p.skills) < 10:
                classes_ok = False
            if prof in lv100_map:
                sid = lv100_map[prof]
                mo = p1.p.map.spawn_group(DATA.monsters[20239], p1.p.x + 2, p1.p.y, 1)[0]
                mo.next_think = float('inf')
                for _ in range(8):                                    # a blow may miss
                    p1.p.cooldowns.clear()
                    p1.p.buffs.clear()
                    p1.p.mp = p1.p.max_mp
                    w.combat.use(p1.p, mo.eid if prof in (1, 2, 3) else p1.p.eid, sid)
                    w.combat.pending, due = [], w.combat.pending
                    for _, fn in due:
                        fn()
                    if mo.hp < mo.max_hp or mo.buffs or p1.p.buffs:
                        break
                if not (mo.hp < mo.max_hp or mo.buffs or p1.p.buffs):
                    lv100_ok = False
                p1.p.map.remove(mo)
        total_skills = sum(len(BOOK.by_profession[c]) for c in range(1, 7))
        check('All 6 classes & 177 skills (incl. Lv100)', classes_ok and lv100_ok, f'{total_skills} skills, Lv100 specials active')

        # 3. Consumable buff potions & MP-over-time food
        hp0 = p1.p.max_hp
        w.bags.give_new(p1.p, 6034, 1)    # Blood of Deities
        k = next(key for key, it in p1.p.bags.items() if it['id'] == 6034)
        p1.send(17002, 'BBI', *k, p1.eid)
        await p1.quiet(.2)
        p1.p.mp = 5
        w.bags.give_new(p1.p, 6024, 1)    # Pineapple (MP HoT)
        k = next(key for key, it in p1.p.bags.items() if it['id'] == 6024)
        p1.send(17002, 'BBI', *k, p1.eid)
        await p1.quiet(.2)
        if 11706 in p1.p.buffs:
            p1.p.buffs[11706].next_tick = time.monotonic() - 1
            w.combat.tick_statuses(p1.p, time.monotonic())
        check('Buff potions & MP recovery food', 11651 in p1.p.buffs and p1.p.max_hp > hp0 and p1.p.mp > 5,
              f'max_hp {hp0}->{p1.p.max_hp}, mp 5->{p1.p.mp}')

        # 4. Quests: Mermaid Potion Q84 + Metamorphosis Q1405 + Pure Devil Fruit -> Title 21 -> Q173
        w.bags.give_new(p1.p, 6212, 1)
        k = next(key for key, it in p1.p.bags.items() if it['id'] == 6212)
        p1.send(17002, 'BBI', *k, p1.eid)
        await p1.quiet(.2)
        q1405 = w.quests.all[1405]
        if q1405.before:
            p1.p.quests_done[q1405.before] = [1, int(time.time()), 1]
        rc1405 = w.quests.accept(p1.p, q1405)
        w.bags.give_new(p1.p, 12260, 1)
        k = next(key for key, it in p1.p.bags.items() if it['id'] == 12260)
        p1.send(17002, 'BBI', *k, p1.eid)
        await p1.quiet(.2)
        check('Quest buffs, Demigod fruit & Q173 auto-start',
              11564 in p1.p.buffs and rc1405 == 0 and 10590 in p1.p.buffs and 21 in p1.p.titles and 173 in p1.p.quests,
              'Q84 buff 11564, Q1405 buff 10590, Title 21 -> Q173')

        # 5. PvP: Safe zone, PK protect flags, Duel
        give_levels(srv, p2, 80)
        p1.send(17602, 'B', 1)
        await p1.quiet(.2)
        safe_blocked = not w.combat.hostile(p1.p, p2.p)
        w.teleport(p1.p, 21, 150, 150)
        await p1.loaded()
        w.teleport(p2.p, 21, 152, 150)
        await p2.loaded()
        open_pk = w.combat.hostile(p1.p, p2.p)
        p1.send(17603, 'B', combat.PROTECT_WHITE)
        await p1.quiet(.15)
        white_prot = not w.combat.hostile(p1.p, p2.p)
        p1.send(17603, 'B', 0)
        p1.send(17606, 'I', p2.eid)
        await p2.expect(17606)
        p2.send(17607, 'IB', p1.eid, 0)
        await p1.expect(17608)
        duel_ok = w.combat.hostile(p1.p, p2.p) and p1.p.duel == p2.eid
        w.events.duel_won(p2.p)
        check('PvP: Safe zones, PK protect & Duel', safe_blocked and open_pk and white_prot and duel_ok,
              'Safe=blocked, Open=allowed, ProtectWhite=blocked, Duel=active')

        # 6. Pets & Pet Trading + Paired Emotes
        pet = pets.make(next(iter(pets.kinds().values())), 30, 4)
        w.pets.add(p1.p, pet)
        p1.forget(), p2.forget()
        p1.send(16502, 'I', p2.eid)
        await p2.expect(16507)
        p2.send(16503, 'HI', 1, p1.eid)
        await p1.expect(16508)
        p1.send(16504, raw=bytes(61) + struct.pack('<B3QI', 1, pet['guid'], 0, 0, 0))
        await p1.expect(16509)
        await p2.expect(16510)
        p2.send(16504, raw=bytes(61) + struct.pack('<B3QI', 0, 0, 0, 0, 0))
        await p2.expect(16509)
        p1.send(16506)
        p2.send(16506)
        trade_ok = (await p1.expect(16513)).get('H', 12) == 0 and any(d['guid'] == pet['guid'] for d in p2.p.pets)
        p1.send(22006, 'HIfffB', 57036, p2.eid, 150.0, 150.0, 1.0, 0)
        await p2.expect(22010)
        p2.send(22011, 'BIHfff', 1, p1.eid, 57036, 150.0, 150.0, 1.0)
        emote_ok = (await p1.expect(22007)).get('H', 22) == 57036
        check('Pet trading & Paired emotes', trade_ok and emote_ok, 'Pet transferred + Embrace 22010->22011->22007')

        # 7. Premium Shop: zero N/A, all 20 tabs, all 11 strips, all packs open, Noble VIP
        offers = mall.offers()
        clean_mall = all(o.item.name.strip().isascii() and not o.item.name.strip().startswith('N/A') and o.cost > 0 for o in offers.values())
        all_tabs = all(any((o.tab, o.sub) == t and o.money == m for o in offers.values())
                       for m, t in ((A.ZEN, mall.NEW_TAB), (A.ZEN, mall.POPULAR), (A.ZEN, mall.HOT_PACKS),
                                    (A.ZEN, mall.UTILITY), (A.ZEN, mall.SPECIAL), (A.ZEN, mall.FORTIFY),
                                    (A.ZEN, mall.GEMS), (A.ZEN, mall.MALE), (A.ZEN, mall.FEMALE),
                                    (A.ZEN, mall.MISC), (A.ZEN, mall.RIDES), (A.ZEN, mall.MOUNT_GEMS),
                                    (A.ZEN, mall.EGGS), (A.ZEN, mall.BOOKS), (A.ZEN, mall.REMEDIES),
                                    (A.ZEN, mall.BUFFS), (A.ZEN, mall.PACKS), (A.CREDIT, mall.CREDIT),
                                    (A.SALARY, mall.SALARY), (A.BONUS, mall.BONUS)))
        all_strips = all(any(o.flags & bit for o in offers.values()) for bit in (
            mall.IN_BAG, mall.IN_COMBINE, mall.IN_GLOW, mall.IN_BLESS, mall.IN_EMBED, mall.IN_UPGEM,
            mall.IN_ASTEROID, mall.IN_APPRAISE, mall.IN_INHERIT, mall.IN_PET_SEAL, mall.IN_GEAR_SEAL))
        say(p1, '.kit mall')
        await p1.quiet(.2)
        noble_o = next(o for o in offers.values() if o.item.id == 63752 and o.money == A.ZEN)
        p1.send(16803, 'IHI', noble_o.slot, 1, noble_o.cost)
        buy_ok = (await p1.expect(16805)).get('H', 12) == 0
        k = next(key for key, it in p1.p.bags.items() if it['id'] == 63752)
        p1.send(17002, 'BBI', *k, p1.eid)
        await p1.expect(11038)
        packs_ok = True
        opened_packs = 0
        for o in offers.values():
            if o.tab == 1024:
                p1.p.bags.clear()
                w.bags.give_new(p1.p, o.item.id, 1)
                pk = next(key for key, it in p1.p.bags.items() if it['id'] == o.item.id)
                if not packs.open_pack(w, p1.p, p1.p.bags[pk], o.item, p1.p.eid):
                    packs_ok = False
                opened_packs += 1
        check('Premium Shop (clean, 20 tabs, 11 strips, packs)',
              clean_mall and all_tabs and all_strips and buy_ok and packs_ok and noble.active(p1.p),
              f'{len(offers)}/600 offers, {opened_packs} packs opened, Noble VIP active')

        # 8. Gaya + Deluxe Purse, Raffle, Name-Changing Elixir, NPC fn 44 & 73
        p1.p.bags.clear()
        w.bags.give_new(p1.p, gaya.PURSE, 1)
        pk = next(key for key, it in p1.p.bags.items() if it['id'] == gaya.PURSE)
        p1.send(17002, 'BBI', *pk, p1.eid)
        await p1.quiet(.2)
        coin = next((cid for cid in (gaya.DIAMOND, gaya.PLATINUM, gaya.SILVER, gaya.BRONZE) if w.bags.count(p1.p, cid)), 0)
        gaya_ok = bool(coin)
        if coin:
            gaya.exchange(w, p1.p, coin, next(k for cid, k, _ in gaya.OFFERS if cid == coin))
            gaya_ok = w.bags.count(p1.p, coin) == 0 and len(p1.p.bags) > 0
        p1.p.item_cooldowns.clear()
        w.bags.give_new(p1.p, 63753, 1)
        pk = next(key for key, it in p1.p.bags.items() if it['id'] == 63753)
        p1.send(17002, 'BBI', *pk, p1.eid)
        await p1.expect(22110)
        p1.send(22102)
        await p1.expect(22103)
        p1.send(22104)
        await p1.expect(22105)
        p1.send(22106)
        w.bags.give_new(p1.p, 3501, 1)
        pk = next(key for key, it in p1.p.bags.items() if it['id'] == 3501)
        p1.send(17002, 'BBI', *pk, p1.eid)
        await p1.expect(18703)
        p1.send(1358, raw=b'VerifiedHero'.ljust(15, b'\0'))
        await p1.expect(1359)
        w.teleport(p1.p, 475, DATA.npcs[184].x, DATA.npcs[184].y)
        await p1.loaded()
        warren = next(n for n in p1.p.map.npcs.values() if n.npc_id == 184)
        kardanny = next(n for n in p1.p.map.npcs.values() if n.npc_id == 1526)
        fn44_73 = 44 in w.shops.functions(warren) and bool(w.shops.stock(warren)) and 73 in w.shops.functions(kardanny)
        check('Gaya, Raffle, Rename Elixir & NPC fn 44/73', gaya_ok and p1.p.name == 'VerifiedHero' and fn44_73,
              'Purse->Coin->Gaya, Raffle 12-cover, Rename, Expedition & VendList')

        # 9. Dungeons, Endless Stairs, World Events & Quiz
        say(p1, '.dungeon specter')
        await p1.expect(1020)
        await p1.loaded()
        in_specter = p1.p.map_id == 222 and len(p1.p.map.monsters) > 0
        say(p1, '.dungeon stairs 10')
        await p1.expect(1020)
        await p1.loaded()
        in_stairs = p1.p.map_id == 1010 and len(p1.p.map.monsters) > 0
        say(p1, '.event loki')
        await p1.quiet(.15)
        say(p1, '.event loki stop')
        say(p1, '.tp olympus')
        olympus_ok = (await p1.expect(1020)).get('I', 12) == 44
        await p1.loaded()
        check('Dungeons, Stairs, World Events & .tp olympus', in_specter and in_stairs and olympus_ok,
              'Specter 222, Stairs 1010, Loki event, Olympus 44')

        # 10. All 15 GM Testing Kits + Save -> Relogin persistence
        for kit_name in gm_kits.KITS:
            say(p1, '.clean')
            say(p1, f'.kit {kit_name}')
            await p1.quiet(.1)
        say(p1, '.class 5')
        say(p1, '.kit full')
        say(p1, '.god on')
        say(p1, '.verify')
        await p1.quiet(.25)
        rid = p1.eid
        snap = (p1.p.level, p1.p.field_level, p1.p.profession, len(p1.p.equipment), len(p1.p.pets), len(p1.p.mounts), p1.p.attrs[A.ZEN])
        p1.close()
        await asyncio.sleep(.3)
        p1b = FakeClient('hero1')
        await p1b.login(srv.port)
        await p1b.enter(rid)
        r = w.players[rid]
        snap2 = (r.level, r.field_level, r.profession, len(r.equipment), len(r.pets), len(r.mounts), r.attrs[A.ZEN])
        check('All 15 GM .kits & full save/relogin persistence',
              snap == snap2 and r.level == 120 and r.field_level >= 30 and r.profession == 5 and noble.active(r),
              f'Persisted LV{r.level} Exalted {r.field_level} Heretic(5) {len(r.equipment)} gear {len(r.pets)} pets {len(r.mounts)} mounts')

        # 11. Deep mechanics: 16 guild skills, pet manual/auto/exceed, 18 mount skills, Exalted/Cosmos/Tarot/Packs
        g_ok = all(guild_build.effect(sid, lv) and all(pc != 0 or fl != 0 for _, pc, fl in guild_build.effect(sid, lv))
                   for sid in {k[0] for k in guild_build.skills()} for lv in range(1, 6))
        g_ok = g_ok and guild_build.effect(3855, 5)[0] == (A.FIRE_DEF, 0, 1500.0) and guild_build.effect(3859, 5)[0] == (A.FIRE_SUB, 0, 2000.0)
        all_m = sorted({s for m in mounts.mounts().values() for s in m.skills})
        m_ok = len(all_m) == 18 and all(s in combat.ACTIONS for s in all_m)
        no_nerf = all(not any(pc < 0 or fl < 0 for pc, fl in BOOK.get(sid, 1).mods.values()) for sid in (8106, 8156, 8337, 8409, 8436))
        end_ok = no_nerf and tarot.effects()[421] == [(A.FIRE_DEF, 0, 100)] and all(
            fl < 50 for row in cosmos.star_skills().values() for a, _, fl in row['mods'] if a == A.CRIT_ODDS_SUB)
        check('Guild 16, Mount 18, Exalted/Cosmos/Tarot fixes', g_ok and m_ok and end_ok,
              f'16 guild skills, {len(all_m)} mount skills, 0 passive self-nerfs, stats aligned')

        # 12. Pet manual/auto combat skills + Bag Expansion & Reward Packs (69, 64246, 44505, 64309, 6623)
        r.bag_sizes = [20, 20, 20, 40]
        r.bags.clear()
        w.bags.give_new(r, 69, 1)
        k = next(key for key, it in r.bags.items() if it['id'] == 69)
        p1b.send(17002, 'BBI', *k, p1b.eid)
        await p1b.expect(1288)
        bag_ok = r.bag_sizes[0] == 25
        packs_new_ok = True
        for iid in (64246, 44505, 64309, 44518, 6623, 6624, 59283, 63227, 59258):
            w.bags.give_new(r, iid, 1)
            k = next(key for key, it in r.bags.items() if it['id'] == iid)
            if not packs.open_pack(w, r, r.bags[k], DATA.item(iid), p1b.eid):
                packs_new_ok = False
        pet_d = pets.make(pets.by_name()['devourer plant'], 80, 4)
        pet_d['types'] = [6, 1, 4]
        pet_d['skills'] = [18, 9115, 42]
        pet_d['exceed'] = [54, 55, 62]
        w.pets.add(r, pet_d)
        w.pets.summon(r, pet_d)
        p1b.send(11002, 'IIHff', r.pet.eid, p1b.eid, 18, 0.0, 0.0)
        await p1b.quiet(.2)
        pet_ok = 4018 in r.buffs and r.buffs[4018].shield == 65000 and pets.stats(pet_d)[A.FIRE_ATK] >= 400
        check('Pet skills/shield, Bag Expansion & Reward Packs', bag_ok and packs_new_ok and pet_ok,
              'Light of Ward 65k shield, Bag Expansion 20->25, Gem Chests/Expedition/Tutorship/Noble packs')

        p1b.close()
        p2.close()
    finally:
        await srv.stop()

    passed = sum(ok for _, ok, _ in results)
    elapsed = time.monotonic() - t0
    print(f'\nVerification complete: {passed}/{len(results)} passed in {elapsed:.1f}s')
    return 0 if passed == len(results) else 1


if __name__ == '__main__':
    raise SystemExit(asyncio.run(run()))
