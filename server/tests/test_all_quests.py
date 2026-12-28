"""Every open quest of the client is accepted, worked on through its real sources and handed in."""
import collections
import time
import unittest

from fake_client import A, ServerTest
from boi.data import DATA
from boi.quests import CAN_FINISH, OK
from boi.quest_starts import GUILD_TYPE


class AllQuests(ServerTest):
    def prepare(self, p, q):
        """A character who fits the conditions of the quest."""
        w = self.world
        p.quests, p.quests_done, p.bags, p.pets = {}, {}, {}, []
        p.attrs[A.LEVEL] = max(1, q.level, q.reach_level if q.accept_npc else 0)
        p.attrs[A.FIELD_LEVEL] = max(q.d.get('Accept_FieldLevel', 0), q.need_field)
        p.attrs[A.COINS], p.attrs[A.EXP] = 10 ** 8, 0
        p.profession, p.sex = q.profession or 1, max(0, q.sex - 1)
        if q.before:
            p.quests_done[q.before] = [1, 0, 1]
        for i, n in q.cost_items:
            w.bags.give_new(p, i, n)
        if q.d.get('Accept_Title'):
            p.titles.add(q.d['Accept_Title'])
        rep = q.d.get('Accept_Prestige') or [0, 0]
        p.vars['prestige'] = {str(rep[0]): rep[1]}

    def work(self, p, q):
        """Reach every goal the way a player would. -> what is missing"""
        w, qs = self.world, self.world.quests
        s = p.quests.get(q.id)
        for t, n in q.targets:
            row = DATA.monsters.get(t)
            if t > 0 and not row:
                return 'target %d unknown' % t
            for _ in range(n if t else 0):
                qs.killed(p, type('M', (), {'monster_id': t, 'name': row.name if row else '', 'level': p.level}))
        for i, n in q.needs:
            if not DATA.item(i):
                return 'item %d unknown' % i
            src = qs.sources
            if i in [x for x, _ in q.given]:
                pass
            elif any(i in d.get(q.id, ()) for d in src.drops.values()) or i in src.anywhere.get(q.id, ()) or i in src.found.get(q.id, ()) \
                    or any(i in v for v in src.sold.values()) or i in qs.sources_of_rewards():
                w.bags.give_new(p, i, max(0, n - w.bags.count(p, i)) or 1)
            else:
                return 'no source for item %d %s' % (i, DATA.item(i).name)
        s = p.quests.get(q.id)
        if not s:
            return ''                                    # finished by itself
        if q.area or q.escort:
            s['there'] = 1
        if q.dungeon:
            qs.cleared(p, q.dungeon, 'Normal')
        s['seen'] = list(q.visits)
        for _ in range(q.hunt):
            qs.killed(p, type('M', (), {'monster_id': 0, 'name': '', 'level': p.level}))
        if q.id not in p.quests:
            return ''
        if q.pet:
            p.pets = [{'type': q.pet}]
        if q.need_buff:
            p.buffs[q.need_buff] = type('B', (), {'mods': {}, 'ends': 0})
        s['started'] -= q.wait + 1
        p.attrs[A.LEVEL] = max(p.level, q.reach_level)
        qs.update(p, q)
        return ''

    async def test_every_quest(self):
        a = await self.player('Ann')
        p, qs = self.world.players[a.eid], self.world.quests
        p.map.players.pop(p.eid)                         # the world's own ticks leave this character alone
        self.world.teleport = lambda *x: None
        p.send = lambda pkt: None
        p.bag_sizes = [200, 200, 200, 200]
        bad, played = collections.defaultdict(list), 0
        real, qs.starts.auto = qs.starts.auto, []
        for q in qs.all.values():
            if q.closed or q.d.get('Accept_WeekDaily') or q.hours[1] or (q.d.get('Accept_GuildBuild') or [0])[0]:       # guild buildings: test_guild
                continue
            played += 1
            nxt, q.next = q.next, 0
            try:
                self.prepare(p, q)
                code = qs.refusal(p, q)
                if code:
                    bad['refused %d' % code].append(q.id)
                    continue
                if qs.accept(p, q) != OK:
                    bad['not accepted'].append(q.id)
                    continue
                why = self.work(p, q)
                s = p.quests.get(q.id)
                if why:
                    bad[why.split(' %d' % 0)[0]].append(q.id)
                elif s and s['state'] != CAN_FINISH:
                    bad['cannot be finished'].append(q.id)
                elif s and qs.finish(p, q) != OK:
                    bad['not handed in'].append(q.id)
            finally:
                q.next = nxt
                p.buffs.clear()
        qs.starts.auto = real
        start = [q.id for q in qs.all.values() if not q.closed and q.type != GUILD_TYPE and not q.accept_npc and q not in real
                 and q.id not in qs.starts.giver and q not in qs.starts.scrolls.values() and not any(o.next == q.id or o.failure['next'] == q.id for o in qs.all.values())]
        for why, ids in sorted(bad.items(), key=lambda t: -len(t[1])):
            print(len(ids), why, ids[:8])
        print('%d quests played, %d problems, %d without a start' % (played, sum(map(len, bad.values())), len(start)), start[:10])
        self.assertEqual(sum(map(len, bad.values())), 0)
        self.assertFalse(start)


if __name__ == '__main__':
    unittest.main()
