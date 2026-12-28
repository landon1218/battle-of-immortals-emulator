"""How quests begin that name no NPC.

quests.json knows three ways (Accept_Mode): 0 an NPC, 3 by itself once the conditions fit, 5 by a server script. The scripts are
lost. Scrolls tell their quest by name ("Crusade-Giant Crab", "Giant Crab: Wanted"); for the others the NPC who takes the quest
back offers it, or the first one its text names, or the event NPCs below (our own choice). Quests that share a name are one
task with many versions: the NPC offers one at a time, PER_DAY a day."""
import random
import re
from collections import defaultdict

from .data import DATA

NPC, BY_ITSELF, SCRIPT = 0, 3, 5
GUILD_TYPE = 10                        # belong to the guild's quest list
STORY = (0, 2, 7, 8, 9)                # scenario, branch, exploration, help and beast quests; events are offered by NPCs
PER_DAY = 5
TIMES = {'Test Of Magic Academy': 10}             # "the Academy's 10 round trial every day" (Garcia's own text)
ATLAS, MISHA, TRIALS, ASSISTANT = 130, 24, 2049, 13       # Crusade for Poseidon, Event Agent, Trial Agent, New Player Assistant
DEFAULT = {4: ATLAS, 15: MISHA, 1: TRIALS}
ATLANTIS = 475
_SCROLL = re.compile(r'(obtain|get|accept|acquire|receive|start)\w* (the|a|an|this)?\s?(random )?(\w+ )?quest', re.I)


def norm(s):
    s = re.sub(r'\b(wanted|bounty|crusade|order|hunt|kill|invitation|the|of)\b|-?\bLV ?\d+|[^a-z0-9 ]', ' ', s.lower().replace("'s", ''))
    words = [re.sub(r'(ves|men)$', lambda m: {'ves': 'f', 'men': 'man'}[m[0]], w) for w in s.split()]
    return ' '.join(w[:-1] if len(w) > 3 and w.endswith('s') else w for w in words)


class Starts:
    def __init__(self, quests):
        self.quests = quests
        follow = {q.next for q in quests.values()}
        lone = [q for q in quests.values() if not q.closed and not q.accept_npc and q.id not in follow]
        self.scrolls, taken = self._scrolls(lone)
        same = defaultdict(list)
        for q in lone:
            same[re.sub(r'[\d(].*', '', q.name).strip()].append(q)
        self.auto, self.giver, self.group = [], {}, {}
        placed = {n.name.strip(): n.id for n in DATA.npcs.values() if len(n.name.strip()) > 4 and n.map == ATLANTIS}
        for name, group in same.items():
            for q in group:
                if q.id in taken or q.type == GUILD_TYPE:
                    continue
                if q.mode == BY_ITSELF and len(group) == 1 and q.type in STORY:
                    self.auto.append(q)
                    continue
                self.giver[q.id] = self._npc(q, placed)
                if len(group) > 1:
                    self.group[q.id] = name
        for q in quests.values():
            if not q.closed and q.accept_npc and q.mode == BY_ITSELF and q.type in STORY and q.id not in follow and q not in self.auto:
                self.auto.append(q)
        self.members = {n: [q for q in g if self.group.get(q.id) == n] for n, g in same.items()}

    @staticmethod
    def _npc(q, placed):
        if q.finish_npc in DATA.npcs:
            return q.finish_npc
        for i in q.links:
            if i in DATA.npcs and DATA.npcs[i].map == ATLANTIS:
                return i
        words = ' '.join(q.text.get(k) or '' for k in ('Intro', 'NpcDialog', 'Direct', 'Hint'))
        return next((i for n, i in placed.items() if n in words), DEFAULT.get(q.type, ASSISTANT))

    @staticmethod
    def _scrolls(lone):
        """item id -> quest, matched by name or by the monster the quest is about"""
        by_name = defaultdict(list)
        for q in lone:
            by_name[norm(q.name)].append(q)
            for t, _ in q.targets[:1]:
                if t in DATA.monsters:
                    by_name[norm(DATA.monsters[t].name)].append(q)
        out, taken = {}, set()
        for i in DATA.item_infos.values():
            if i.type == 4 and _SCROLL.search(i.desc):
                q = next((q for q in by_name.get(norm(i.name), ()) if q.id not in taken), None)
                if q:
                    out[i.id] = q
                    taken.add(q.id)
        return out, taken

    def offered(self, world, p, npc_id):
        """Quests this NPC hands out although their record names nobody."""
        out, seen = [], set()
        for q in self.by_npc().get(npc_id, ()):
            name = self.group.get(q.id)
            if not name:
                if not world.quests.refusal(p, q):
                    out.append(q)
            elif name not in seen:
                seen.add(name)
                pick = self.pick(world, p, name)
                if pick:
                    out.append(pick)
        return out

    def pick(self, world, p, name):
        """One of the versions of a task, the same one until it is done."""
        group = self.members[name]
        if any(q.id in p.quests for q in group):
            return None
        done = world.quests.today(p, [q.id for q in group])
        if done >= TIMES.get(name, PER_DAY):
            return None
        fit = [q for q in group if not world.quests.refusal(p, q)]
        return random.Random('%s %d %d %s' % (world.quests.day(), p.eid, done, name)).choice(fit) if fit else None

    def by_npc(self):
        if not hasattr(self, '_by_npc'):
            self._by_npc = defaultdict(list)
            for i, n in self.giver.items():
                self._by_npc[n].append(self.quests[i])
        return self._by_npc
