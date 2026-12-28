# Social extras (marriage, tutorship, party extras, friends, personal info, security)

Offsets from the packet start; [C] read in the client's code. Addresses are functions of game.exe.

## Friend record [C] (0x63FB10, 0x66CB70, 0x63FCD0)
Client record: +0 u16 relation, +2 u32 id, +6 name[15], +15 u16 level, +17 u8 sex, +18 u8 class, +19 u32, +1D u32 friendship ("amity"), +21 u8, +22 u8 group 0-3, +24 note[15],
+3B u8, +3C u16 realm line (0 = offline), +40 u32 map, +44 guild[21], +59 spouse[15], +68 u8 map shown in the tooltip.
Relation bits: 1 friend, 2 enemy, 4/8 disciple (I am the master), 10/20 master, 40 mentor ("Brother"), 80 spouse, 100 blocked, 200 temporary, 400 inductee, 800 recruiter.
10508: @0C id, @10 relation, @12 level, @14 class, @15 sex, @16 u32 (+19), @1A friendship, @1E line, @20 group, @21 (+21), @22 (+3B), @23 name, @32 guild, @47 note, @56 map.
10510 stream row: u16 relation, u32 id, raw name[15], u16 level, u8 sex, u8 class, u32, u32 friendship, u8, u8 group, u8, u16 line, raw note[15].
10511 (17) {u32 id, u8 group}. 10514 (21) {u8 0, u32 -1, u32 id} tooltip opened -> 10515 {u32 id, u32 map, spouse[15] @14, guild[21] @23}. 10533 (16) {u32 enemy id}: the client asks for the place of every enemy -> 10534 {u32 id, u8 online, ...}.

## Marriage [C] (senders 0x602450-0x612750, receiver 0x634200)
NPC functions: 48 reserve, 49 marry, 50 divorce, 51 enter; the lines come from NPCMarry.slk {npc, kind 1 reserve 2 marry 3 enter 4 mutual divorce 5 one-sided}, the client sends the number of the line + 1.
| C>S | S>C |
|---|---|
| 10548 (17) {u8 line, u32 npc} bookings of a place | 10549 stream u64 now, u16 n, u8 place line, n x {u64 start, u64 end, str a, u32 id, u32 id, str b} |
| 10535 (17) {u8 line, u32 npc} free times | 10536 stream u64 now, u16 n, n x {u64 start, u64 end} |
| 10539 (31) {u8 line, char password[6], u64 start @13, u32 npc @1B} book | 10540 |
| 10541 (23) {char password[6], u8 line @12, u32 npc @13} enter | 10542 u8: 6 = ask for the password |
| 10537 (17) {u8 line, u32 npc} marry | 10543 {u8 token} asks the partner; 10544 (14) {u8 7 yes / 8 no, u8 token} |
| 10545 (22) {u32 npc, u8 line, u8 1, u32 0} divorce | 10546 asks the partner; 10547 (18) {u8 9 yes / 10 no, u8 1, u32 0} |
| 10552 (12) my bookings | 10553 stream u8 n, n x {u8 line, u64 start, u64 end, str, u32, u32, str} |
| 10550 (31) {u32 npc, u8 line, u64 start @11, char password[6] @19} | 10551 u8 13 = password changed |
| 10554 (12) marriage window | 10555 stream str partner, u64 wedding time, u8 marriage level, u32 marriage exp, u8 bliss level, u32 bliss exp, u32 friendship |

MarriageExp.slk: level, marriage exp (days), bliss exp (minutes), ?, ?, skill, title picture. Skills 8495 (level 1, +5 % exp together), 8493 (15, teleport to the spouse), 8494 (30).

## Tutorship [C] (senders 0x601D30-0x6023F0, receiver 0x698530)
10518 (12) bind (party of two) -> 10527 {u32 master, u32 disciple} asks both; 10519 (17) {u32 master, u8 yes}. 10520 (12) graduate -> 10528 {u32 master} opens the score window of the disciple; 10521 (17) {u32 master, u8 0 good 1 ok 2 bad}.
10522 (16) {u32 disciple} expel, 5000 coins. 10523 (16) betray, 15000 coins. 10524 (12) release -> 10529 {u32 other}; 10525 (13) u8 yes. 10526 (12) raise the master title (40000, 80000, 150000, 500000, 1000000 honour). 10530 (12) Wings of Disciple (function 37).
Register: 15002 master, 15003 beginner, 15012 / 15013 cancel, 15014 / 15016 lists -> 15015 / 15017 stream u16 n, n x {str name, u8 class, u8 sex, u16 level}.
15004 "Do you need a master's help?" -> 15005 u8; 15006 name @0C "%s needs your help" -> 15007 (28) {u8 yes, name}; 15008 {name @0C, name @1B} -> 15009 (43) and 15010 -> 15011 (43) {name @0C, name @1B, u8 yes @2A}.

## Party extras [C]
10019 leader: follow me -> 10019 to the members; 10020 yes -> 10021 {u32 member}; 10022 (16) {u32 id} stop -> 10022; 10023 all stop. 10033 {u32 leader, u32 member, u8 place} hangs a member behind the leader on every screen (the clients draw the way themselves), 10034 {u32 leader, u32 member} ends it.
10032 stream of ids too far away, 10035 of ids that may not enter the map. 10029 (13) u8 -> 10036 {u32 id, u8 shown, str party name}. 10063 (17) {u8 mode 1 common 2 leading, u32 leader} -> 10062 u8.
Party platform: 10066 (66) {u32 id, u8 n, u16 x2 category @11, u16 x2 aim @15, text[40] @19, u8 1 = leader @41} -> 23004 {u8 ok, u8 leader, u16 x2, u16 x2}; 23005 (17) {u32 id, u8 leader} cancel.
10067 (18) {u8 0 players 1 parties, u8 page, u16 aim, u8 min, u8 max level} -> 23003 stream u8 n, n x player; 23002 u8 n, n x {str party name, str text, u16 level, u8 members, u32 leader, members x player}; player = {str name, str text, u8 class, u16 level, u8 line, u32 id}.
Rally Scroll: 10069 {u64 item} asks the user, 10070 (20) {u64 item}, 10071 {name[15] @0C, u16 level @1B, u16 class @1D, u8 line @1F, u16 map @20, i16 x @22, i16 y @24} to the members, 10072 accept, 10073 refuse, 10074 closes.
