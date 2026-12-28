# Dungeons, doors, quests without a giver, monster and class skills

## Dialogue lines [C]
Kind 1 entries of 11505 are text lines; a click sends **18702** {u32 npc entity, u8 option} (0x58BCC0, tag "script"). `npcs.OPTIONS` offers them.
1098: u32 milliseconds @0D, u32 ARGB colour @11 (the client's own notes: 1000, FF00FF00 green or FFFF0000 red).

## Doors and dungeons (`dungeon_data.py`, `systems/dungeons.py`)
From the client: entrances (NPC titles, Activity.slk texts, quest hints), levels and party sizes, the cast of each dungeon and mode: monster.slk repeats a dungeon's
monsters in one id block per mode, e.g. Specter Island easy 51441-51455, normal 51101-51115, elite 51121-51135; Pyramid chambers 11241-11415 for levels 90-120.
Ours: where monsters stand (search of the walkable ground from the entrance outwards, guards along the way, last boss at the far end), portals between
unconnected parts, 3 entries a day, 6 % of the next level for clearing, scaling of casts whose rows have level 1 or 999, opening on every realm and day.
Endless Stairs: maps 1001-1100, one fight per floor, a boss every tenth, continue at every fifth.
GM: `.dungeon KEY [MODE]`, `.dungeon stairs N`, `.boss`.
Seen in the real client: all 24 dungeons and 5 pyramid chambers entered, first boss of each looked at; Specter Island played from the entrance to "cleared", loot and exit.
The maps 303, 332, 478, 479, 258 and 573 have no walk data in the client; monsters stand near the NPCs there.

## Quests (`quests.py`, `quest_starts.py`)
- Accept_Mode 0 an NPC, 3 by itself (scenario steps every ten levels), 5 a server script. Script quests start from the scroll that names them, the NPC who takes them back,
  the first NPC in their text, or Atlas / Misha / Hiagara / Medea (our choice). Quests sharing a name are offered one at a time, 5 a day. Atlas sells the crusade scrolls.
- A negative target counts any monster within that many levels. Complete_ProtectNpcID is an escort: it follows the player to the marked place, the quest fails when it dies.
- Failure rewards and follow-up quests (Reward_Failed_*), time windows, titles, reputation, status and exalted level conditions are used.
- `server/tests/test_all_quests.py` accepts, works on and hands in every open quest (2180); `tools/data/quest_audit.py` lists quests whose places cannot be reached.

## Monsters
Columns 60/61 are two normal attacks with the weights 66/67, 62 a special skill. Skills 8601-8643 (Bash, AOE Fire Strike, Stun ...) put status id + 2000 on the target; their strength
is ours because the tooltips are placeholders. Bosses without a special get two common ones. No blow takes more than 30 % of the usual life at the monster's level (ours).

## Class skills
178 class skills, all with an effect; `systems/class_skills.py` holds those with rules of their own. GM: `.cast ID|all`.

## World events (`systems/world_events.py`)
Names, hours, lengths, places and prizes from Activity.slk; counts, odds, EXP shares and daily limits are ours. Times are the server computer's clock.
Loki's Scheme (Wednesday 20:00 Olympus, Loki himself on the second Wednesday), Nexus of Hunger (20:30 Sunken Atlantis, then Lunar Arc Chests; Acasha trades Nightlight Stones),
Astral Feast (20:30 Outer Starway, 80 Star Shards), Bountyhunter (Friday 21:00-23:00 Wonderland), Quetzalcoatl's Treasure (14:00-18:00, shovels from Dhocky, hints from the Seeker),
Great Adventurer (second Sunday 15:00-17:00, Treasure Probe from Lu Chen). All day: Heaven Tree Seed (Kyriaki, Tree of Purity), Freya's Dust of Dreams, Thor's Altar.
GM: `.event KEY [stop]`, `.npc ID`, `.take QUEST`.
Seen live: Garcia's Academic Test offered and accepted (her own text names ten a day), the escort quest with its tracker line, Outer Starway with shards, gathering one.
Quests whose window shows "???" as reward are paid by scripts we do not have: 1.2 % of the next level and 120 coins per level (ours).
