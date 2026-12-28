"""What leads where, and who lives in the dungeons.

Entrances, levels and party sizes come from the texts of Activity.slk, the quests and the NPC titles. The monsters are the id
blocks of monster.slk that belong to a dungeon: each one repeats its cast once per mode (easy, normal, elite). Where they stand
is not in the client; systems/dungeons.py places them along the way from the entrance to the far end."""

# npc -> [(line of the dialogue, map, needed level)]: an ordinary way into a map everybody shares
DOORS = {
    67: [('Enter Outer Starway', 186, 75)], 116: [('Enter Darkflame Temple', 160, 55)], 117: [('Enter Opaque Temple', 161, 55)],
    118: [("Enter Set's Temple", 243, 60)], 199: [('Enter Foraging Grounds', 59, 20), ('Enter Elite Foraging Grounds', 60, 40), ('Enter Celebeam Cave', 257, 45)],
    200: [('Return to Atlantis', 475, 1)], 226: [('Return to Atlantis', 475, 1)],
    181: [('Enter Quetzalcoatl Ruins', 132, 30)], 1733: [('To Outer Ruins 1', 130, 30), ('To Outer Ruins 2', 131, 30), ('Return to Atlantis', 475, 1)],
    195: [('Travel to the Styx', 244, 75)], 397: [('Take the ferry back', 245, 1)], 398: [('Take the ferry back', 245, 1)],
    225: [("Enter Pharaoh's Catacomb", 155, 60)], 241: [("Enter Pharaoh's Catacomb", 155, 60)], 242: [("Enter Ramesses's Crypt", 155, 60)], 49: [("Leave Pharaoh's Catacomb", 245, 1)],
    381: [('Enter the Crypt of the Arch Priestess', 242, 75)], 301: [('Enter Karnak Temple', 209, 60)], 390: [("Enter Set's Temple", 243, 75)],
    314: [("Enter Thor's Altar", 64, 20)], 1713: [('Return to Atlantis', 475, 1)], 396: [('Enter the Atrium', 246, 80)], 409: [('Enter the Land of the Dead', 227, 80)],
    406: [('Enter Khufu Pyramid', 217, 80)], 378: [('Enter Khufu Pyramid', 217, 80)], 412: [('Enter the Land of the Dead', 227, 80)], 239: [('Return to Khufu Desert Depths', 245, 1)],
    363: [('Enter the Waking World', 253, 80)], 364: [('Enter the Nightmare Domain', 254, 80)], 201: [('Enter Diabolic Valley', 261, 80), ('Return to Atlantis', 475, 1)],
    362: [('Enter the Tavern of the netherworld', 255, 80)], 501: [('Leave the Tavern', 227, 1)], 540: [('Leave the Waking World', 227, 1)],
    507: [('Leave the Nightmare Domain', 227, 1)], 510: [('Leave the Nightmare Domain', 227, 1)], 512: [('Return to the Land of the Dead', 227, 1)],
    803: [('Enter Dream Rainbow Valley', 558, 30)], 811: [('Return to Rainbow Valley', 153, 1)], 1712: [('Visit the Tree of Life', 113, 20)], 1715: [('Return to Atlantis', 475, 1)],
    2030: [('Enter the Realm of Dreams', 151, 30)], 2029: [('Return to Atlantis', 475, 1)], 1767: [('Enter Wonderland', 154, 45)], 1768: [('Return to Atlantis', 475, 1)],
    1789: [('Enter the Hall of Illusion', 204, 65)], 306: [('Enter the Pyramid Hall', 145, 65)],
    1755: [("Queen's Catacomb", 577, 65), ("Behemoth's Lair", 578, 65), ('Maze of Mystery', 579, 65), ('Hexagram Array', 580, 65), ('Return to Atlantis', 475, 1)],
    294: [("Enter the Old Dragon Emperor's Cave", 557, 30), ('Enter the Old Burning Land', 89, 30)], 1116: [('Enter Ancient Beast Island', 291, 90)],
    1534: [('Enter Atlantis Ruins', 2, 20), ('Enter Square Ruins', 111, 20), ('Enter Fort Glacier', 25, 30)], 712: [('Return to Atlantis', 475, 1)],
    713: [('Return to Atlantis', 475, 1)], 2025: [('Return to Atlantis', 475, 1)], 1709: [('Return to Atlantis', 475, 1)], 799: [('Return to Atlantis', 475, 1)], 43: [('To Frostcovered Land', 92, 80)], 25: [('Return to Nordic Lands', 21, 1)],
    26: [('Return to Burning Land', 224, 1)], 1786: [('To Chrono Lair Level 2', 171, 45), ('To Bermuda Islands', 7, 1)], 1788: [('To Chrono Lair Level 1', 170, 45)], 23: [('Enter Chrono Lair', 170, 45)],
    548: [('Leave the temple', 245, 1)], 197: [('Return to Atlantis', 475, 1)], 198: [('Return to Atlantis', 475, 1)], 1115: [('To Rainbow Valley', 153, 1)],
    1700: [('Enter Hall of Trials', 116, 1)], 2049: [('Enter Hall of Trials', 116, 1)],
    1561: [('To Expedition Camp (1)', 147, 1), ('To Expedition Camp (2)', 148, 1)],
    1562: [('Return to Expedition Camp', 128, 1)], 1563: [('Return to Expedition Camp', 128, 1)],
}
# npc -> the other ends it links on the same map
LINKS = {i: [j for j in (430, 431, 432, 433) if j != i] for i in (430, 431, 432, 433)}

# things to gather in a dungeon (quests ask for them by its name)
NODES = {'trials': (32289,), 'dragonisle': (32288,), 'darkness': (32290,)}


class Dungeon:
    def __init__(self, key, name, entrances, maps, level, modes, party=(1, 6), start=None):
        self.key, self.name, self.entrances, self.maps, self.level = key, name, entrances, maps, level
        self.modes = modes          # name -> (fewest players, [monster ids], [boss ids in order], strength)
        self.party, self.start = party, start
        self.nodes = NODES.get(key, ())


def cast(guards, bosses, players=1, strength=1.0):
    return players, guards, bosses, strength


# The Pyramid at higher levels: five monsters per chamber and level, 11241-11415. Dido in the Pyramid Hall opens it.
PYRAMID = [Dungeon('pyramid%d' % m, name, (1755,), (m,), 90, {
    'LV%d' % lvl: cast([base + off + i for i in range(4)], [base + off + 4] + ([51224, 51225] if m == 16 else [])) for lvl, base in ((90, 11241), (100, 11291), (110, 11341), (120, 11391))})
    for m, name, off in ((123, "Queen's Catacomb", 0), (124, "Behemoth's Lair", 10), (125, 'Maze of Mystery', 20), (126, 'Hexagram Array', 30), (16, 'Pyramid Sealed Chamber', 40))]

ALL = [Dungeon(*a, **k) for a, k in (
    (('specter', 'Specter Island', (1908,), (222,), 50, {
        'Easy': cast([51441, 51442, 51443, 51444, 51445, 51446], [51451, 51452, 51453, 51454, 51455]),
        'Normal': cast([51101, 51102, 51103, 51104, 51105, 51106], [51111, 51112, 51113, 51114, 51115], 3),
        'Elite': cast([51121, 51122, 51123, 51124, 51125, 51126], [51131, 51132, 51133, 51134, 51135], 6)}), {}),
    (('lava', 'Lava Heights', (1926,), (223,), 80, {
        'Easy': cast([51461, 51462, 51463, 51464, 51465], [51471, 51473, 51474, 51472, 51475]),
        'Normal': cast([51151, 51152, 51153, 51154, 51155], [51161, 51163, 51164, 51162, 51165], 3),
        'Elite': cast([51171, 51172, 51173, 51174, 51175], [51181, 51183, 51184, 51182, 51185, 51186], 6)}), {}),
    (('emperor', "Dragon Emperor's Crypt", (1910,), (226,), 40, {
        'Easy': cast([51481, 51482], [51483, 51484]), 'Normal': cast([51201, 51202], [51203, 51205], 3)}), {}),
    (('giza', 'Giza Pyramid', (1981,), (232,), 65, {
        'Easy': cast([51496, 51497, 51498, 51499], [51490, 51492, 51493, 51494]),
        'Normal': cast([51227, 51228, 51229, 51230], [51221, 51223, 51224, 51225], 3)}), {}),
    (('darkness', 'Fallen Darkness', (2082,), (166,), 30, {
        'Party': cast([51211, 51212, 51213, 51214, 51215, 51216], [51218, 51219], 3, 1.2)}), {}),
    (('trials', 'Cavern of Trials', (1700,), (233,), 30, {
        'Basic': cast([51240, 51241], [51248]), 'Intermediate': cast([51240, 51241, 51247], [51248, 51249, 51250], 3)}), {}),
    (('dragonisle', 'Dragon Island', (2081, 2011), (187,), 30, {
        'Party': cast([51251, 51252, 51253, 51254, 51255], [51256, 51257, 51258, 51259, 51260, 51261], 3)}), {}),
    (('jail', "Knight's Jail", (292,), (235,), 20, {'Normal': cast([31155, 31156], [31157, 31158, 31159, 31160])}), {}),
    (('well', 'Energy Well', (183,), (249,), 45, {'Party': cast([51350, 51351, 51352], [51325, 51326], 3)}), {}),
    (('garden', 'World Tree Garden', (468,), (250,), 70, {
        'Normal': cast([51381, 51384, 51387, 51398], [51394, 51399]), 'Party': cast([51381, 51384, 51387, 51398], [51394, 51399], 3, 2.0)}), {}),
    (('pit', 'Pit of Reckoning', (2051,), (228,), 95, {
        'Easy': cast([52601, 52602, 52603, 52604, 52605, 52606, 52613], [52631, 52632, 52633, 52634]),
        'Normal': cast([51271, 51272, 51273, 51274, 51275, 51276, 51280], [51281, 51282, 51283, 51284, 51285], 3)}), {}),
    (('manor', 'Shadow Manor', (2187,), (258,), 90, {
        'Normal': cast([51601, 51605, 51606, 51607, 51612, 51614, 51617, 51630, 51631], [51615, 51633, 51635])}), {}),
    (('titan', 'Titan Throne', (734,), (303, 313, 332), 110, {
        'Easy': cast([52221, 52222, 52223], [52224, 52225, 52226, 52232]),
        'Normal': cast([52251, 52252, 52253], [52254, 52255, 52256, 52260], 3),
        'Elite': cast([52271, 52272, 52273], [52274, 52275, 52276, 52280], 6)}), {}),
    (('pangaea', 'Pangaea Catacomb', (675,), (478, 479), 101, {
        'Normal': cast([51751, 51752, 51753, 51754, 51755, 51756, 51757, 51771, 51772, 51773, 51774, 51777, 51778],
                       [51760, 51762, 51775, 51788, 51797, 51800, 51801, 51805, 51806])}), {}),
    (('sepulcher', 'The Sepulcher', (721,), (531,), 110, {'Normal': cast([], [30278, 30281, 30301])}), {}),
    (('radiant', 'Radiant Temple', (746,), (532,), 120, {
        'Normal': cast([51857, 51858, 51863, 51866, 51869, 51870, 51871], [51862, 51861, 51860])}), {}),
    (('ark', 'Ruins of the Ark', (779,), (539,), 120, {'Normal': cast([], [30512, 30516, 30517])}), {}),
    (('coast', 'Golden Coast', (783,), (540,), 120, {
        'Party': cast([52295, 52298, 52311, 52319, 52325, 52328], [52292, 52310, 52315, 52318, 52293, 52327], 3)}), {}),
    (('fae', 'Fae Shrine', (819,), (541,), 120, {
        'Normal': cast([52394, 52395, 52396, 52406, 52408, 52415], [52380, 52384, 52388])}), {}),
    (('heartless', 'Heartless Canyon', (835,), (566,), 120, {
        'Normal': cast([52492, 52493, 52494, 52495, 52498, 52499], [52480, 52483, 52503, 52486, 52489])}), {}),
    (('gaia', "Gaia's Dwelling", (889,), (544,), 120, {'Normal': cast([], [53123, 53129, 53131])}), {}),
    (('besieged', 'Besieged Atlantis', (950,), (565,), 120, {'Normal': cast([30707], [30701])}), {}),
    (('grotto', 'Quartz Grotto', (1180,), (573,), 90, {'Normal': cast([32468, 32469, 32470, 32471], [32463, 32464, 32465, 32466])}), {}),
    (('boreas', 'Throne of Boreas', (856,), (561,), 75, {'Party': cast([53216, 53217, 53238], [53241], 3)}), {}),
)] + PYRAMID
STAIRS_NPC, STAIRS_MAP, STAIRS_LEVEL, STAIRS_FLOORS = 2466, 1000, 115, 100       # maps 1001-1100, one per floor
# guards and bosses of the Endless Stairs, by hundred-floor thirds (own choice: the free level 105-125 elites of the table)
STAIRS_GUARDS = [21200, 21201, 21204, 21205, 21202, 21206, 21207, 21212, 21214, 21221, 21222, 21224, 21231, 21234, 21241, 21243, 21251, 21254, 21256]
STAIRS_BOSSES = [21208, 21225, 21235, 21245, 21257, 21265, 21275, 21285]

# NPCs the client keeps on map 118, a waiting room, because scripts moved them about. Quests need these; the places are ours.
EVENT_NPCS = {525: (475, 168.0, 150.0), 2301: (475, 172.0, 150.0), 1163: (475, 176.0, 150.0), 903: (86, 176.0, 150.0), 904: (475, 180.0, 150.0)}
