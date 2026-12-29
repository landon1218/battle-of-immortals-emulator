"""The original server's own scripts: NPCs, items, dungeons."""
import time
import unittest

from fake_client import ServerTest, give_levels
from boi.data import DATA
from boi.entities import Npc
from boi.real import REAL
from boi.script import Realm, Script
from boi.systems import scripts as S

FREE = lambda *rows: 'function OnUseItem(){\n' + '\n'.join(rows) + '\n}'


class Language(unittest.TestCase):
    def answers(self, *rows):
        said = []
        Script('x', FREE(*rows)).run('OnUseItem', lambda w, a: said.append((w, a)) or (Realm() if w == 'GetServerLineID' else 0))
        return [a[0] for w, a in said if w == 'Say']

    def test_any_realm_will_do(self):
        for n in range(1, 9):
            self.assertEqual(self.answers('$L = GetServerLineID()', 'if $L != %d' % n, 'Say(1)', 'endif'), [])
        self.assertEqual(self.answers('$L = GetServerLineID()', 'if $L == 1', 'Say(1)', 'endif', '$o = $L % 2', 'if $o != 0', 'Say(2)', 'endif',
                                      'if $L > 8', 'Say(3)', 'endif', 'if $L == 100', 'Say(4)', 'endif', 'if $L == 6', 'Say(5)', 'endif'), [5])


@unittest.skipUnless(REAL.scripts['files'], 'no server scripts')
class Scripts(ServerTest):
    async def ask(self, c, npc, words):
        """Talk to an NPC and click a line."""
        c.p.ready = True
        c.forget()
        c.send(11504, 'IB', npc.eid, 0)
        r = await c.expect(11505)
        lines = [r.raw[0x16 + 0x42 * i:][:0x42] for i in range(r.get('B', 0x15))]
        line = next(x for x in lines if x[0] == 1 and words in x[1:65].split(b'\0')[0].decode('gbk'))
        c.send(18702, 'IB', npc.eid, line[65])
        await c.quiet()

    def stand(self, p, npc_id):
        n = next(n for n in p.map.npcs.values() if n.npc_id == npc_id)
        p.x, p.y = n.x + 1, n.y
        return n

    def clear(self, p, *ids):
        for mo in list(p.map.monsters.values()):
            if not ids or mo.monster_id in ids:
                p.x, p.y, mo.hate, p.hp = mo.x, mo.y, {p.eid: 1}, p.max_hp
                self.world.combat.kill(p, mo)

    async def test_specter_island(self):
        """From the entrance to the captain, by nothing but the original scripts."""
        c = await self.player('Ann')
        p = give_levels(self.srv, c, 60)
        row = DATA.npcs[1908]
        self.world.teleport(p, row.map, row.x, row.y)
        await self.ask(c, self.stand(p, 1908), 'Easy')
        run = p.map.game
        self.assertIsInstance(run, S.Copy)
        self.assertEqual((p.map.id, run.map.key is not None, p.vars['script']['3400'] > 0), (222, True, True))
        p.ready, inside, seen = True, p.map, set()
        for _ in range(60):
            for n in list(run.running):
                run.running[n] = 0                         # no waiting
            run.tick(time.monotonic())
            seen |= {mo.monster_id for mo in inside.monsters.values()}
            self.clear(p)
            for npc, words in ((1900, 'Challenge'), (1904, 'send me'), (1901, 'send me')):
                for n in [n for n in inside.npcs.values() if n.npc_id == npc]:
                    p.x, p.y = n.x, n.y
                    self.world.scripts.talk(p, n)
                    for text, fn in self.world.scripts.options(p, n):
                        fn()
            if 'Pirate Captain Barbert' in {DATA.monsters[i].name.strip() for i in seen}:
                break
        else:
            self.fail('the captain never came: %s' % {DATA.monsters[i].name for i in seen})
        self.assertGreater(len(seen), 5)
        c2 = await self.player('Bob')                      # a stranger gets a copy of their own
        q = give_levels(self.srv, c2, 60)
        self.world.teleport(q, row.map, row.x, row.y)
        await self.ask(c2, self.stand(q, 1908), 'Easy')
        self.assertIsNot(q.map, inside)
        copies = len(self.world.scripts.copies)
        run.ends = 0
        run.tick(time.monotonic())                         # time is up
        self.assertEqual((len(self.world.scripts.copies), p.map.key), (copies - 1, None))

    async def test_gates(self):
        c = await self.player('Ann')
        p = give_levels(self.srv, c, 100)
        S.WORDS['flytoectype'](S.Call(self.world.scripts, p, p.map), -1, 250, 52, 35)
        c.forget()
        await c.loaded()
        self.assertTrue((await c.expect(S.MASKS)).get('I', 0x0E))
        g = p.map.grid
        cell = next(i for i, v in enumerate(g.raw) if v & 4 and not v & 1)
        self.assertFalse(g.cell_free(cell % 512, cell // 512))
        S.WORDS['openmapmask'](S.Call(self.world.scripts, p, p.map), 2)
        self.assertEqual((await c.expect(S.MASK)).get('BB', 12), (2, 1))
        self.assertTrue(g.cell_free(cell % 512, cell // 512))
        self.assertIsNot(DATA.walk(250), g)

    async def test_world_tree_garden(self):
        """Penance opens it: refilled by the keeper once a day, 60 for an entry."""
        c = await self.player('Ann')
        p, row = give_levels(self.srv, c, 80), DATA.npcs[468]
        self.world.teleport(p, row.map, row.x, row.y)
        p.titles.add(21)
        n = self.stand(p, 468)
        enter = 'Enter Garden of the World Tree'
        await self.ask(c, n, enter)
        self.assertEqual(p.map.id, row.map)
        await self.ask(c, n, 'Fill up Penance')
        self.assertEqual(p.vars['penance'], 100)
        await self.ask(c, n, enter)
        self.assertEqual((p.map.id, p.map.key is not None, p.vars['penance']), (250, True, 40))

    async def test_grown_monsters(self):
        a, b = S.grown(51242, 12, 40), S.grown(51242, 12, 80)
        self.assertEqual((a.level, a.hp), (40, int(REAL.growth[40][0] * REAL.kinds[12][0])))
        self.assertGreater(b.hp, a.hp)
        self.assertNotEqual(DATA.monsters[51242].hp, a.hp)

    async def test_items(self):
        c = await self.player('Ann')
        p = give_levels(self.srv, c, 60)
        bags = self.world.bags
        bags.give_new(p, 61075, 1)                         # taken by its script
        bags.use(p, next(k for k, i in p.bags.items() if i['id'] == 61075), 0)
        self.assertEqual((bags.count(p, 61075), bags.count(p, 61073)), (0, 3))
        bags.give_new(p, 61003, 2)                         # fireworks, taken by the server
        c.forget()
        bags.use(p, next(k for k, i in p.bags.items() if i['id'] == 61003), 0)
        self.assertIn(b'tx_xuanli1.ini', bytes((await c.expect(1177)).raw))
        self.assertEqual(bags.count(p, 61003), 1)

    async def test_words(self):
        c, d = await self.player('Ann'), await self.player('Bob')
        p, q, h = c.p, d.p, self.world.scripts
        call = S.Call(h, p, p.map)
        w = lambda name, *a: call(name, a)
        self.assertEqual((w('GetTeamMemberID', -1, 0), w('GetTeamMemberID', -1, 1), w('GetTeamHeaderID', -1), w('IsPlayerInTeam', -1)), (p.eid, -1, p.eid, -1))
        t = self.world.teams.create(p)
        self.world.teams.add(t, q)
        self.assertEqual((w('GetTeamMemberCount', -1), w('GetTeamHeaderID', q.eid), w('IsPlayerInTeam', q.eid)), (2, p.eid, 0))
        w('SetPlayerVar', q.eid, 7, 5)
        self.assertEqual((w('GetPlayerVar', q.eid, 7), w('GetPlayerVar', -1, 7)), (5, 0))
        coins = p.attrs[50]
        self.assertEqual((w('SubPlayerInfo', -1, 'money', coins + 1), w('SubPlayerInfo', -1, 'money', 1)), (-1, 0))
        self.assertEqual((w('SubPlayerInfo', -1, 'item', 6019, 1), w('AddPlayerInfo', -1, 'item', 6019, 2), w('SubPlayerInfo', -1, 'item', 6019, 1)), (-1, 0, 0))
        w('SetGlobalVar', 9, 3)
        h.tick(time.monotonic() + 100)
        self.assertEqual(self.world.db.load('script_vars'), {'9': 3})
        c.forget()
        w('BC', 'dialogbox', 'player', -1, 'You have ', 3, ' left.')
        self.assertIn(b'You have 3 left.', bytes((await c.expect(1080)).raw))
        self.assertEqual(w('FlyToMap', -1, 111, 60, 60), 0)
        self.assertEqual(p.map.id, 475)

    async def test_everything_translates(self):
        """All but a handful of scripts are understood, and hardly any NPC line asks for something unknown."""
        rows = [(n, v) for n, v in REAL.scripts['npc'].items() if n in DATA.npcs]
        lines = [S.able(v[0], 'OnOption%d' % k) for n, v in rows for k, t in enumerate(v[1:]) if t]
        self.assertGreater(sum(lines) / len(lines), .9)

    async def test_lines_only_while_offered(self):
        c = await self.player('Ann')
        p = c.p
        n = p.map.add(Npc(DATA.npcs[199]))
        n.x, n.y = p.x, p.y
        self.world.scripts.talk(p, n)
        self.assertNotIn('Receive Collection Tool', [t for t, _ in self.world.scripts.options(p, n)])          # level 15
        give_levels(self.srv, c, 20)
        self.world.scripts.talk(p, n)
        dict(self.world.scripts.options(p, n))['Receive Collection Tool']()
        self.assertEqual(self.world.bags.count(p, 19912), 1)


if __name__ == '__main__':
    unittest.main()
