"""The three quizzes: Warning of Wisdom (one player, once a day), the couple test and the daily BOI Quiz for everyone.

Question stream (0x705900): str question, 4 x str answer, u8 number, u8 helps left, u8 kind, u8, u32.
One player and couples (0x730160, 0x77AD30): kind 1 one player, 3 couple
  18806 C>S u32 NPC / 18807 S>C question; its number counts down to 0
  18808 C>S strike out a wrong answer / 18809 S>C u8 ok, u8 answer 1-4
  18810 C>S u8 answer 1-4 (another one = I don't know)
  18811 S>C u32 result (one: 0 right, 1 wrong, 3 unknown, half the EXP; couple: 0 same, 1 different, 2 wait), u32 EXP, u8, u8 kind @16, u8 1 = partner still thinks
  18813 S>C u8 1 = reward time runs, u32 seconds;  18814 S>C u8 in time, u16 rating (couple: 50-100 in fives), 6 bytes, u8 kind @15, u32 EXP
  18815 C>S give up / 18816 S>C closed;  18819 S>C too many mistakes;  18820 C>S prize of the result window / 18821 S>C u8 1 closes it
Everyone (0x77A500), 30 questions of 5 s reading, 15 s answering, 5 s result; for level 45 and up:
  23102 S>C u32, u16 seconds to the start;  23110 C>S take part;  23104 S>C question;  23103 S>C u32 phase (3 read, 4 answer, 5 result), u8 right answer 1-4
  23112 C>S u8 answer 1-4;  23108 S>C u32 (1 right, 0 wrong, 2 none), u8 right so far, u8 best combo, u32 points;  23111 C>S Lucky Gem: double points for the next answer
  23107 S>C u16 n, n x {u32 id, str name, u32 points};  23105 S>C u8 right, u8 combo, u32 points, u16 rank (0 = not in the first 100), u32 EXP, 3 x u32 item, 3 x u8 count, u32 exalted EXP
  23113 C>S prize / 23109 S>C u8 1 closes the window;  23114 C>S leave

The questions were server data. These are made from the tables of the client, so every answer can be looked up in the game."""
import datetime
import random
import re
import time

from .. import attrs as A
from .. import npcs, stats
from ..chat import announce, command_
from ..data import DATA
from ..handlers import on
from ..skills import BOOK
from ..social import text
from ..wire import Writer
from . import activities
from .tarot import plain_name

SINGLE, COUPLE = 1, 3
RIGHT, WRONG, WAIT, UNKNOWN = 0, 1, 2, 3
WISDOM_LEVEL, QUESTIONS = 25, 10                   # "Players LV25+ ... 10 question quiz"
QUIZ_LEVEL, QUIZ_COUNT, START = 45, 30, (19, 30)   # "starts at 19:30 every day"; level and count are in the window's code
READ, ANSWER, RESULT = 5, 15, 5                    # the client counts these seconds itself
# our own values
HELPS, MISTAKES, REWARD_TIME = 2, 5, 120           # struck out answers, wrong answers allowed, seconds of the reward time
EXP_SHARE = .012                                   # of the EXP for the next level, per right answer
IN_TIME = 1.5
INVITE = 60                                        # seconds between the invitation and the first question
POINTS, COMBO_POINTS, SPEED_POINTS = 100, 10, 5    # right answer, per answer of the combo, per second left
TOP_COINS = (100000, 60000, 40000, 20000, 20000, 20000, 20000, 20000, 20000, 20000)       # "the top ten players will get a huge coin reward"
CLASS_NAMES = {1: 'Berzerker', 2: 'Champion', 3: 'Slayer', 4: 'Magus', 5: 'Heretic', 6: 'Summoner'}
FREYA, LOVE_LEVEL = 2029, 30                       # "Ladies and gentlemen LV30+ ... speak with Freya to find out how compatible you are"
COUPLE_QUESTIONS = (
    ('Where would you two like to watch the sunset?', 'On the beach of Atlantis', 'On a dune in the desert', 'In the northern snow', 'On top of Olympus'),
    ('Who of you should lead the way in a dungeon?', 'The one who gives the test', 'The other one', 'Both side by side', 'The pet'),
    ('What is the best present?', 'Flowers', 'A rare mount', 'Strong gear', 'Time together'),
    ('What do you do on a free evening?', 'Quests', 'Hunting bosses', 'Trading', 'Chatting in town'),
    ('Which pet suits the two of you?', 'A dragon', 'A bear', 'A bird', 'Something cute'),
    ('What matters most in a partner?', 'Courage', 'Kindness', 'Humor', 'Cleverness'),
    ('A boss is too strong. What now?', 'Try again at once', 'Ask friends for help', 'Get better gear first', 'Look for another one'),
    ('Which color do you both like?', 'Red', 'Blue', 'Gold', 'Black'),
    ('Who pays for the potions?', 'The richer one', 'Each for themselves', 'Always the same one', 'The guild'),
    ('Where should the wedding be?', 'In a palace', 'Under the sea', 'In a forest', 'Anywhere, quickly'),
    ('What do you do when you lose each other?', 'Wait there', 'Shout in chat', 'Go back to town', 'Follow the monsters'),
    ('What is worth more than all coins?', 'Friends', 'Glory', 'Adventure', 'Love'),
    ('How do you like to travel?', 'On one mount', 'Side by side', 'By teleporter', 'On foot'),
    ('What does the perfect day begin with?', 'Sleeping in', 'A big breakfast', 'A fight', 'A walk'),
)


# -- questions
class Pool:
    def __init__(self):
        towns = {}
        for mid, points in DATA.monster_points.items():
            for m, _, _ in points:
                towns.setdefault(m, set()).add(mid)
        self.monsters = [(DATA.monsters[m], ids) for m, ids in towns.items() if m in DATA.monsters and DATA.monsters[m].fights and '?' not in DATA.monsters[m].name]
        self.homes = {}
        for m, ids in self.monsters:
            self.homes.setdefault(plain_name(m.name), set()).update(DATA.maps.get(i, '') for i in ids)
        self.places = sorted({DATA.maps[i] for i in DATA.monster_points if DATA.maps.get(i)})
        self.npcs = [n for n in DATA.npcs.values() if n.title.strip() and len(n.name) < 24 and n.map in DATA.maps and n.map == 475]
        self.skills = [(BOOK.get(s, 1), c) for c in CLASS_NAMES for s in BOOK.by_profession.get(c, ()) if BOOK.get(s, 1)]
        self.gear = [i for i in DATA.item_infos.values() if i.is_gear and i.need_level > 1 and i.name and len(i.name) < 40]

    def make(self):
        """-> (question, [4 answers], index of the right one)"""
        wrong = ()
        while len(wrong) < 3:
            q, right, wrong = random.choice((self.where, self.level, self.who, self.skill, self.gear_level))()
            wrong = sorted({w for w in wrong if w and w != right})
        wrong = random.sample(wrong, 3)
        answers = [right, *wrong]
        random.shuffle(answers)
        return q, answers, answers.index(right)

    def where(self):
        m, _ = random.choice(self.monsters)
        homes = self.homes[plain_name(m.name)]
        return 'Where does the %s live?' % title(m.name), random.choice(sorted(filter(None, homes)) or ['Atlantis']), [p for p in self.places if p not in homes]

    def level(self):
        m, _ = random.choice(self.monsters)
        levels = {x.level for x, _ in self.monsters if plain_name(x.name) == plain_name(m.name)}
        others = [l for l in range(max(1, m.level - 20), m.level + 21) if l not in levels and (l - m.level) % 2 == 0]
        return 'What level is the %s?' % title(m.name), 'Level %d' % m.level, ['Level %d' % l for l in others]

    def who(self):
        n = random.choice(self.npcs)
        same = {x.name for x in self.npcs if x.title.strip() == n.title.strip()}
        return 'Who in Atlantis carries the title "%s"?' % n.title.strip(), n.name, [x.name for x in self.npcs if x.name not in same]

    def skill(self):
        s, c = random.choice(self.skills)
        owners = {k for x, k in self.skills if x.name == s.name}
        return 'Which class learns the skill "%s"?' % s.name.strip(), CLASS_NAMES[c], [v for k, v in CLASS_NAMES.items() if k not in owners]

    def gear_level(self):
        i = random.choice(self.gear)
        levels = {x.need_level for x in self.gear if x.name == i.name}
        others = [l for l in range(max(1, i.need_level - 30), i.need_level + 31, 5) if l not in levels]
        return 'Which level do you need to wear "%s"?' % i.name.strip(), 'Level %d' % i.need_level, ['Level %d' % l for l in others]


def title(name):
    return re.sub(r'\s*-?\s*LV ?\d+$', '', name.strip()).strip()


_pool = None


def make():
    global _pool
    _pool = _pool or Pool()
    return _pool.make()


def question(op, q, answers, number, kind, helps=0):
    w = Writer(op).string(q)
    for a in answers:
        w.string(a)
    return w.u8(number).u8(helps).u8(kind).u8(0).u32(0).build()


def share(p):
    return max(10, int(stats.exp_to_next(p.level) * EXP_SHARE))


def today():
    return datetime.date.today().isoformat()


# -- Warning of Wisdom
class Exam:
    def __init__(self, p):
        self.player, self.left, self.helps, self.wrong, self.right, self.exp = p, QUESTIONS, HELPS, 0, 0, 0
        self.began, self.next_at, self.struck = time.monotonic(), 0, set()

    def ask(self):
        self.left -= 1
        self.struck = set()
        self.now = make()
        self.next_at = 0
        self.player.send(question(18807, self.now[0], self.now[1], self.left, SINGLE, self.helps))
        rest = REWARD_TIME - int(time.monotonic() - self.began)
        self.player.send(Writer(18813).u8(rest > 0).u32(max(0, rest)).build())

    def answer(self, world, n):
        if self.next_at or n in self.struck:
            return
        p, gain = self.player, share(self.player)
        if n == self.now[2] + 1:
            self.right += 1
            result = RIGHT
        elif 1 <= n <= 4:
            self.wrong += 1
            result, gain = WRONG, 0
        else:
            result, gain = UNKNOWN, gain // 2
        self.exp += gain
        if gain:
            world.events.gain_exp(p, gain)
        p.send(Writer(18811).u32(result).u32(gain).u16(0).u8(SINGLE).u8(0).build())
        if self.wrong > MISTAKES:
            p.send(Writer(18819).build())
            p.exam = None
        else:
            self.next_at = time.monotonic() + 2.0

    def tick(self, world, now):
        if self.next_at and now >= self.next_at:
            if self.left:
                self.ask()
            else:
                self.finish(world)

    def finish(self, world):
        p = self.player
        p.exam = None
        activities.count(p, activities.WISDOM)
        in_time = time.monotonic() - self.began <= REWARD_TIME
        if in_time and self.exp:
            world.events.gain_exp(p, int(self.exp * (IN_TIME - 1)))
        p.send(Writer(18814).u8(in_time).u16(self.right * 10).raw(bytes(6)).u8(SINGLE).u32(self.exp).build())


# -- couple test
class Date:
    def __init__(self, a, b):
        self.pair, self.left, self.same, self.answers, self.next_at = (a, b), QUESTIONS, 0, {}, 0
        self.questions = random.sample(COUPLE_QUESTIONS, QUESTIONS)
        self.ends, self.claimed = 0, set()

    def ask(self):
        self.left -= 1
        self.answers, self.next_at, self.ends = {}, 0, time.monotonic() + 40
        q, *a = self.questions[self.left]
        for p in self.pair:
            p.send(question(18807, q, a, self.left, COUPLE))

    def answer(self, world, p, n):
        if p in self.answers or self.next_at:
            return
        self.answers[p] = n
        if len(self.answers) < 2:
            p.send(Writer(18811).u32(WAIT).u32(0).u16(0).u8(COUPLE).u8(1).build())
        else:
            self.compare()

    def compare(self):
        a, b = (self.answers.get(p, 0) for p in self.pair)
        same = a == b and a != 0
        self.same += same
        for p in self.pair:
            p.send(Writer(18811).u32(RIGHT if same else WRONG).u32(0).u16(0).u8(COUPLE).u8(0).build())
        self.next_at = time.monotonic() + 3.5

    def tick(self, world, now):
        p, q = self.pair
        if any(x.session.closing or x.exam is not self for x in self.pair):
            return self.stop()
        if not self.next_at and now >= self.ends:
            self.compare()
        elif self.next_at and now >= self.next_at:
            if self.left:
                self.ask()
            elif self.next_at != float('inf'):
                self.next_at = float('inf')
                self.rating = 50 + 5 * self.same
                for p in self.pair:
                    p.send(Writer(18814).u8(1).u16(self.rating).raw(bytes(6)).u8(COUPLE).u32(self.prize(p)).build())

    def prize(self, p):
        return share(p) * QUESTIONS * self.rating // 100

    def stop(self):
        for p in self.pair:
            if p.exam is self:
                p.exam = None
                if not p.session.closing:
                    p.send(Writer(18816).build())


def exam_of(p):
    return getattr(p, 'exam', None)


@on(18806)
def begin(world, p, pkt):
    if p.level < WISDOM_LEVEL:
        return text(p, 'You need to be level %d.' % WISDOM_LEVEL)
    if p.vars.get('wisdom') == today() and not p.gm:
        return text(p, 'You already took part today. Come back tomorrow.')
    p.vars['wisdom'] = today()
    p.exam = Exam(p)
    p.exam.ask()


@on(18808)
def strike(world, p, pkt):
    e = exam_of(p)
    if isinstance(e, Exam) and e.helps and not e.next_at:
        rest = [i for i in range(1, 5) if i != e.now[2] + 1 and i not in e.struck]
        if rest:
            e.helps -= 1
            n = random.choice(rest)
            e.struck.add(n)
            return p.send(Writer(18809).u8(1).u8(n).build())
    p.send(Writer(18809).u8(1).u8(0).build())                       # 0 shows an error box


@on(18810)
def answer(world, p, pkt):
    e, n = exam_of(p), pkt.get('B', 0x0C)
    if isinstance(e, Exam):
        e.answer(world, n)
    elif e:
        e.answer(world, p, n)


@on(18815)
def give_up(world, p, pkt):
    e = exam_of(p)
    p.exam = None
    if isinstance(e, Date):
        e.stop()
    p.send(Writer(18816).build())


@on(18820)
def prize(world, p, pkt):
    e = exam_of(p)
    if isinstance(e, Date) and hasattr(e, 'rating') and p not in e.claimed:
        e.claimed.add(p)
        world.events.gain_exp(p, e.prize(p))
        p.exam = None
    p.send(Writer(18821).u8(1).build())


def couple_option(world, p, npc):
    if npc.npc_id != FREYA:
        return []

    def start():
        mate = next((q for q in p.team.members if q is not p), None) if p.team and len(p.team.members) == 2 else None
        if not mate or mate.map is not p.map or p.distance(mate) > 30:
            return text(p, 'Come with one partner in your party.')
        if min(p.level, mate.level) < LOVE_LEVEL:
            return text(p, 'Both of you need level %d.' % LOVE_LEVEL)
        for q in (p, mate):
            if q.vars.get('couple') == today() and not q.gm:
                return text(p, '%s already took the test today.' % q.name)
        for q in (p, mate):
            q.vars['couple'] = today()
            activities.count(q, activities.LOVE_MATCH)
        p.exam = mate.exam = Date(p, mate)
        p.exam.ask()
    return [('Love Match (party of two)', start)]


npcs.OPTIONS.append(couple_option)


# -- BOI Quiz
class Quiz:
    """The event for everyone. Times are read from the class so that tests can shorten them."""
    read, answer_time, result = READ, ANSWER, RESULT

    def __init__(self, world, wait=INVITE, count=QUIZ_COUNT):
        self.world, self.count, self.number, self.phase, self.ends = world, count, 0, 0, time.monotonic() + wait
        self.players, self.asked, self.results = {}, set(), None

    def invite(self, now):
        for p in self.world.players.values():
            if p.greeted and p.level >= QUIZ_LEVEL and p.eid not in self.asked:
                self.asked.add(p.eid)
                p.send(Writer(23102).u32(0).u16(max(1, int(self.ends - now))).build())

    def join(self, p):
        self.players.setdefault(p.eid, {'player': p, 'right': 0, 'combo': 0, 'best': 0, 'points': 0, 'answer': None, 'gem': 0, 'exp': 0, 'got': False})

    def send(self, pkt):
        for s in self.players.values():
            if self.world.players.get(s['player'].eid) is s['player']:
                s['player'].send(pkt)

    def ranking(self):
        return sorted(self.players.values(), key=lambda s: -s['points'])

    def tick(self, now):
        if self.phase == 0:
            self.invite(now)
        if now < self.ends:
            return
        if self.phase in (0, 5) and self.number < self.count:
            self.number += 1
            self.now = make()
            self.phase, self.ends = 3, now + self.read
            for s in self.players.values():
                s['answer'] = None
            self.send(question(23104, self.now[0], self.now[1], self.number, 2))
            self.send(Writer(23103).u32(3).u8(0).build())
        elif self.phase == 3:
            self.phase, self.ends = 4, now + self.answer_time
            self.send(Writer(23103).u32(4).u8(0).build())
        elif self.phase == 4:
            self.phase, self.ends = 5, now + self.result
            self.send(Writer(23103).u32(5).u8(self.now[2] + 1).build())
            for s in self.players.values():
                if s['answer'] is None:
                    s['combo'] = 0
                    s['player'].send(Writer(23108).u32(2).u8(s['right']).u8(s['best']).u32(0).build())
            best = self.ranking()[:10]
            w = Writer(23107).u16(len(best))
            for s in best:
                w.u32(s['player'].eid).string(s['player'].name).u32(s['points'])
            self.send(w.build())
        else:
            self.finish()

    def answer(self, p, n):
        s = self.players.get(p.eid)
        if not s or self.phase != 4 or s['answer'] is not None:
            return
        s['answer'], gain = n, 0
        right = n == self.now[2] + 1
        if right:
            s['right'] += 1
            s['combo'] += 1
            s['best'] = max(s['best'], s['combo'])
            gain = POINTS + COMBO_POINTS * (s['combo'] - 1) + SPEED_POINTS * max(0, int(self.ends - time.monotonic()))
            if s['gem'] == self.number:
                gain *= 2
            s['points'] += gain
        else:
            s['combo'] = 0
        p.send(Writer(23108).u32(right).u8(s['right']).u8(s['best']).u32(gain).build())

    def finish(self):
        self.phase = 9
        for rank, s in enumerate(self.ranking(), 1):
            p = s['player']
            s['exp'] = int(share(p) * s['right'] / 2)
            s['coins'] = TOP_COINS[rank - 1] if rank <= len(TOP_COINS) and s['points'] else 0
            if self.world.players.get(p.eid) is p:
                p.send(Writer(23105).u8(s['right']).u8(s['best']).u32(s['points']).u16(rank if rank <= 100 else 0).u32(s['exp']).raw(bytes(15)).u32(0).build())
        self.results = time.monotonic() + 600

    def claim(self, p):
        s = self.players.get(p.eid)
        if s and self.phase == 9 and not s['got']:
            s['got'] = True
            activities.count(p, activities.BOI_QUIZ)
            self.world.events.gain_exp(p, s['exp'])
            if s['coins']:
                self.world.events.add(p, A.COINS, s['coins'])
                text(p, 'You are among the first ten: %d coins.' % s['coins'])
        p.send(Writer(23109).u8(1).build())


@on(23110)
def join(world, p, pkt):
    if world.quiz and world.quiz.phase == 0 and p.level >= QUIZ_LEVEL:
        world.quiz.join(p)


@on(23112)
def quiz_answer(world, p, pkt):
    if world.quiz:
        world.quiz.answer(p, pkt.get('B', 0x0C))


@on(23111)
def lucky_gem(world, p, pkt):
    """One of the three gem buttons: the points of this question count twice. Each press is allowed three times per quiz."""
    s = world.quiz and world.quiz.players.get(p.eid)
    if s and s['gem'] != world.quiz.number and s.setdefault('gems', 0) < 3:
        s['gems'] += 1
        s['gem'] = world.quiz.number + (world.quiz.phase == 5)


@on(23113)
def quiz_prize(world, p, pkt):
    if world.quiz:
        world.quiz.claim(p)


@on(23114)
def quiz_leave(world, p, pkt):
    if world.quiz and world.quiz.phase != 9:
        world.quiz.players.pop(p.eid, None)


def tick(world, now):
    for p in list(world.players.values()):
        e = exam_of(p)
        if e and (isinstance(e, Exam) or e.pair[0] is p):
            e.tick(world, now)
    if world.quiz:
        world.quiz.tick(now)
        if world.quiz.results and now > world.quiz.results:
            world.quiz = None
    else:
        t = datetime.datetime.now()
        if (t.hour, t.minute) == START and world.quiz_day != t.date():
            world.quiz_day = t.date()
            start_quiz(world)


def start_quiz(world, **how):
    world.quiz = Quiz(world, **how)
    announce(world, 'The BOI Quiz starts soon. Players of level %d and above are invited.' % QUIZ_LEVEL)


def left(world, p):
    e = exam_of(p)
    if isinstance(e, Date):
        p.exam = None
        e.stop()


def setup(world):
    world.quiz, world.quiz_day = None, None
    world.listen('tick', lambda now: tick(world, now))
    world.listen('leave', lambda p: left(world, p))


@command_('quiz', 'quiz [SECONDS] [QUESTIONS]   (start the BOI Quiz)')
def _quiz(world, p, args, say):
    start_quiz(world, wait=int(args[0]) if args else 15, count=int(args[1]) if len(args) > 1 else QUIZ_COUNT)
