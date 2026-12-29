# BOI wire protocol (client build 2014-06-16, version 2.80)

Status tags: **[C]** confirmed from disassembly, **[H]** hypothesis, **[?]** unknown. Nothing here has been tested against the live client yet.

## Transport [C]
- Plain TCP. Every byte after connect is XOR-chained, both directions, from the first byte.
  - `CNetworkInput` ctor 0x4A0210 sets `+0x2C = 1`; 0x403490 copies it to `session+0x291` (cipher on).
  - Key bytes `session+0x292` (send) and `+0x293` (receive) start at **0xCD** (ctor 0x402750).
  - Encode 0x403010: `c = p ^ k; k = p`. Decode 0x403060: `p = c ^ k; k = p`. (k is the previous plaintext byte.)
  - State is per direction and runs across packets for the life of the connection.
- Packet header, little endian, 12 bytes:

| off | type | meaning |
|---|---|---|
| 0 | u32 | total length including header; non-zero, <= 0x100000 |
| 4 | u32 | acting entity id in world packets (1018, 1039, 1041, 1046, 1047, 1108, 11014 read it); 0 or garbage in login packets |
| 8 | u16 | opcode |
| 10 | u8 | 0 |
| 11 | u8 | 0 |

- Bodies are either packed C structs overlaid on the buffer, or a serialized stream (0x4015B0 reads, 0x401610 writes).
  Stream primitives: u8 0x401BB0, u16 0x401A10, u32 0x401AB0, u64 0x401B00, raw 0x4018F0/0x4017A0,
  string 0x401C00/0x401C70 = `u16 length including NUL` + bytes (length must be > 0).

## Login: GNET messages inside opcode 20002 (0x4E22) [C]
Body = `CompactUINT type` + `Octets payload` (CompactUINT length + bytes). Integers inside are **big endian**.
Client sender 0x4466F0 (max 0x1400 bytes), receive router 0x45F940.

| type | dir | payload | code |
|---|---|---|---|
| 1 Challenge | S>C | Octets nonce (must be 16 bytes), u32 version (must equal 0x4E092221) | 0x45F760, 0x45ED00, 0x458850 |
| 3 Response | C>S | Octets username, Octets str54 (login+0x54, source [?]), Octets response, u32 login type | 0x44FF80 |
| 2 KeyExchange | S>C | Octets nonce, u8 | 0x45F870, 0x45F1C0 |
| 2 KeyExchange | C>S | Octets nonce (16 random bytes), u8 kick flag (always 0: 0x7E6A60) | 0x450260 |
| 20 | S>C | account/time info, several u32 | 0x448760 |
| 22 Error | S>C | u32 code -> UI text `eLogin_ErrorCode%d` | 0x448700, 0x44CAA0 |
| 31 ForbidInfo | S>C | u32, u32, u8, u32, u32, Octets UTF-16 reason | 0x457020 |
| 551 / 556 / 8017 | S>C | second-password prompts and extras | 0x448660, 0x45C690, 0x442950 |

Response digest:
- login type 0 (typed password): `HMAC_MD5(key = MD5(username + password), nonce)`
- login type 1 (token): `MD5(password + nonce)`

`SetISecurity` / `SetOSecurity` are the same empty stub (0x4926F0), so key exchange does **not** enable a second cipher.

## After login [C] unless marked
| opcode | dir | meaning |
|---|---|---|
| 20009 (0x4E29) | S>C | login refused; shows AccountOnline / PlayerFull / AccountEnvelop / generic text |
| 1307 (0x51B) | S>C | u8 line number at +12 |
| 1285 (0x505) | S>C | role list, stream, 0x457EC0 (its first u32 is the account id) |
| 1015 (0x3F7) | S>C | create role result: u16 at +12; 0 ok, 1000/1003 name taken, 1001 bad name, 1002 system error, 2 too many, 3 slot in use, 5 bad spread id |
| 1153 (0x481) | S>C | name check: u8 at +12, non-zero = available |
| 1156 (0x484) | S>C | enter-world player data (0x487F60) |
| 20006 (0x4E26) | S>C | 30 entries of 10 bytes at +12, first u16 is an id (0x65E640) [?] |

Role list stream: u16 result (0 ok), u32 [?], u8 count (<= 5), u8 sns flag, u8 [?], then per role:
u32 id, u8, string name (<= 14 chars), u8, u8, u32, u32, u32, u32, u16, u16 blobLen (<= 0x1964), blob, u8, u8, u64, u32, u8.

Named opcodes: `re/opcodes_registered.tsv` (131 server messages with handlers), `re/opcodes_ctor.tsv` (510 opcodes the client builds, with sizes).

## Character select and create [C]
| opcode | dir | layout (offsets from packet start) |
|---|---|---|
| 1012 (25 bytes) | C>S | enter world: u8 slot @0C, u32 role id @0D, u32 account id @11 |
| 1014 (74 bytes) | C>S | create: u16 @0C, u32 account id @0E, name[15] @12, u8 profession @21, u8 sex @22 (0 male, 1 female), u32 looks @23 @27 @2B @2F, u32 birthday @33, u8 (0-6) @37, u16 @38, spread code[8] @42 |
| 1015 | S>C | u16 result @0C, u32 @0E [?], role struct (0x19B4 bytes) @12; packet size 0x19C6 |
| 1016 (20) | C>S | delete role: u32 account id @0C, u32 role id @10 |
| 1017 | S>C | delete result: u16 @0C (0 ok, 1, 6, other = error text), u32 time @16 |
| 1173 (20) | C>S | restore role: u32 account id, u32 role id |
| 1174 | S>C | restore result: u16 @0C, 0 ok |

Role struct (0x19B4): u32 id @0, u8 @4, name[15] @5, u8 profession @14, u8 sex @15, u32 looks @16 @1A @1E @22, u16 level @3D,
u16 blob length @3F, equipment blob @41, u8 deleted @19A5, u32 @19A6, u8 @19AA, u8 on-sale @19AB, u64 @19AC. (consumer 0x840B50)

## World [C]
### Units
World position is float. `tile = world / 2.56`, walk cell = `world * 1.5625 + 0.5` (128x128 tiles, 4x4 cells each = 512x512).
Npc and monsterpos coordinates are world units; scenecarry and NpcCarry are tiles, use (tile + 0.5) * 2.56. Check: 96.7% of 2168 points land on walkable cells.
A cell blocks when bit 0 is set (or a dynamic mask bit); a position is legal when its 3x3 neighbourhood is clear (0x5EF0B0).

### Entity snapshots (streams)
Header +4 = entity id. Every snapshot starts with the base block (0x5DB060):
`u16 flags, str name, f32 x, f32 y, u32 z, f32 dirX, f32 dirY, f32 speed`.
Flags: 0x08 monster, 0x20 player, 0x40 pet, 0x80 custom NPC look, 0x100 hero statue, 0x02 NPC (needed for its name colour, title and dialogue; seen live).
Fighter block (0x5DB0C0): `u8 level, u32 hp, u32 maxHp, u32 mp, u32 maxMp, u32 sp, u32 maxSp, u8, u8`.
Buff block (0x5EC7A0): `u16 count, {u32 skill id, u8 level}*`.

| opcode | after the base block |
|---|---|
| 1046 (0x416) monster | fighter, u32 monster id, u16 kind (+0x1E32: 10 = searched, not fought: own cursor, cast bar ends with the result), str, u8, buffs |
| 1046 pet | fighter, u64 guid, u32, u32, u8, u8, u16, buffs |
| 1046 NPC | u32 npc id, u8, u8; if 0x80: look block + u16 u8 u8 u8 u8; if 0x100: u8, str |
| 1047 (0x417) player | player block (0x5DF4C0), equipment block (0x5DF960), buffs |
| 1019 (0x3FB) | remove entities: u16 count, u32 ids |
| 1018 (0x3FA) | remove the entity in header +4 |

Player block = fighter + `u8 sex, u16 prof, u8, u16 title, u8, u16 stateBits, u16, u32, u8, u32 guildId, str, u32, str, u8 x4, u32, str, u8 x4, u32 x2, u8 x2, u32 x4, u8, u32 x3, str, u32, u8, u32, u8, u8, u32, [if non-zero: u32 u32 u8], u8, u8` (serialiser 0x5DF4C0; use `stream.py f 5df4c0` for member offsets).

### Movement
| opcode | dir | layout |
|---|---|---|
| 1184 (30 bytes) | C>S | moving: u32 @0C, f32 x,y,z @10, u16 speed*100 @1C, entity id @04 |
| 1186 (28 bytes) | C>S | stopped: u32 @0C, f32 x,y,z @10, entity id @04 |
| 1304 (12 bytes) | S>C | allows the next 1184. The client sends one, clears a flag (0x5556C0) and is silent until this sets it again (0x518010); a walk without it is only known by its 1186 |
| 1343 (16 bytes) | both | walk mark: u16 cell x, u16 cell y the player clicked (world * 1.5625); at most 3 a second |
| 1154 (0x482) | S>C | CPosChangePackage: u8 compressed(zlib) @0C, u8 count (<= 200) @0D, body @0E = `{u32 id, u8 type}*count` then per-entry data |

Entry data by type: 0 player moving / 2 player stopped / 5 player forced to position: 3 f32. 6 monster, pet or NPC walks: 6 f32 (from, to).
7: 3 i8 direction + 3 f32 position (stop and face). 1, 3, 4, 8 are parsed but ignored by the handler 0x6D7A50.

### State
| opcode | dir | layout |
|---|---|---|
| 1020 (0x3FC) | S>C | change map: u32 map @0C, i16 tile x @10, i16 tile y @12, f32 x @15, f32 y @19 |
| 1021 (18 bytes) | C>S | map loaded |
| 1041 (0x411) | S>C | attributes of entity @04: u32 count (< 500) @0C, `{u16 attr, i64 value}*` @10 |
| 1042 (216 bytes) | C>S | hot keys: 34 x {u16 type, u16 id, u16 level}; type 1 item {id, bag}, 2 skill {id, level}, 6 emote, 7 empty |
| 1098 (0x44A) | S>C | text: u8 channel @0C, u32 ms @0D, u32 ARGB colour @11, char[] @16 (< 256) |

Attributes (client array 0x1273988 + 8*id): 1 hp, 2 mp, 3 xp energy, 4 level, 5 exp (64 bit), 6 free points, 8/9/10 max hp/mp/xp,
12/13 regen, 14 hit, 17 speed*100, 18 dodge, 19 strength, 20 vitality, 21 dexterity, 22 intellect, 23 spirit, 24 crit, 26 holy strike, 28 lucky strike,
29/30 attack min/max, 31 magic attack, 32-35 fire/ice/light/dark attack, 42 defence, 44 magic defence, 45-49 fire/ice/light/dark/holy defence, 50 coins,
51 salary, 52 credit, 56 kills, 59/60 physical/magic resistance, 61-64 stun/sleep/silence/freeze resistance, 68 next-level exp, 72 ZEN, 78 voyage, 92 alms,
95-101 divinity, 102 bonus, 117-122 reductions*100, 123 crit odds reduction, 124/125 crit hurt add/reduce, 128/129 heal/be-healed*100, 209 field level, 216 luck resistance.

### Player record (1156)
`uncompress(body)` must give exactly 0xED0B bytes = a packet with opcode 1013 (also accepted uncompressed).
Offsets include the 12-byte header. u8 result @0C (1 = enter), u32 clock @0E, u32 server time @12, u32 own entity id @16, u32 [?] @1A, f32 dir @1E @22,
name[15] @26, u8 profession @35, u8 sex @36, u32 looks @37 @3B @3F @43, u32 birthday @47, u16 free points @51, u16 level @53, f32 speed @36B,
max hp/mp/xp @3E1 @3E5 @3E9, learned skills 80 x {u8, u8 level, u16 id} @415, running timers 150 x {u16 id, u8 status level or 0 = skill cooldown, u32 ms left} @555, u8 @29FB (1 = client sets its default hot keys), current hp/mp/xp @9EF @9F3 @9F7, u16 map @9FF, f32 x @A01, f32 y @A05,
100 x 9 bytes @A0B, hot keys 34 x 6 @D8F, equipment (SCharVisual) @2A19 = vtable, 26 x 0xA9, 9 x 0xA9, 4 x u16 bag sizes @4139, 270 items x 0x9F @4141,
title @E8F3, title bits[40] @E8F6, skill cooldowns 150 x u32 @EA85, u8 @ECE1. All attribute offsets: `server/boi/attrs.py` RECORD.
The client's own offline builder 0x44BFA0 ("LocalRole") fills a valid default record.

## Skills and fighting
| opcode | dir | layout |
|---|---|---|
| 11002 (30) | C>S | use skill: u32 caster @0C (own or pet id), u32 target @10, u16 skill @14, f32 x, y @16. One per 501 ms. Skills 9905 (catch) and 9552 go elsewhere |
| 11003 | S>C | u32 caster @0C, hp/mp/xp @10 @14 @18, u16 skill @1C, u8 level @1E, u8 targets @1F (<= 32), u8 result @20 (`eEr_Skill_%d`), u8 phase @21 (0 cast, 1 result, 2 both), f32 x, y @22, targets @2A x 0x15 {u32 id, i32 hp, mp, xp, i32 damage (<0 heals), u8 hit type: 1 miss, 4 lucky, 8 holy, 16 crit}. Phase 0 shows cast bar and animation only when it names a target (the caster for skills on oneself); without targets it is a ground skill (0x6D3E20). Result 2 in phase 1 = interrupted: takes the bar away. The result on a used-up node must carry hp 0, else the client searches it again |
| 11004 (44) | S>C | status: u32 target @0C, u32 source @10, i32 hp, mp, xp @14, u16 status @20, u8 level @22, u8 kind @23 (0/1 add, 2 remove), i32 amount @24, u32 duration ms @28 |
| 1145 (13) | S>C | header id died |
| 18602 | S>C | death dialog, stream: u32 items, u32 coins lost, u32 exp lost [order H], str killer, u8 cause, u8, {u32 item, u8}* |
| 18603 / 18604 | C>S / S>C | u8 choice (1 perfect, 2 graveyard, 3 quick) / close dialog |
| 12511 (20) | S>C | revive header id at f32 x, y |
| 11005 (22) | C>S | spend points: 5 x u16 str, vit, dex, int, spi |
| 11006 (12), 11015 (16) | C>S | level up button, learn skill u16 @0C |
| 11016 | S>C | u8 op (1 learned, 2 forgotten), u8 error, u16 skill, u16 level, u32 cooldown, u32 |
| 11023 | S>C | exp gained: u64 amount, u64 new total |
| 12504 / 12505 / 12506 / 12507 / 12508 / 12509 / 12510 | | loot pack: appears {u32 id, f32 x, y}, open {id}, contents {id, u16 n, items}, gone {id}, item gone {id, u64 guid}, take one {id, guid}, take all {id} |

## Items
Item instance (0x9F bytes): +0 u8 bag, +1 u8 slot, +2 u32 id (FFFFFFFF empty), +6 u8 count, +7 u64 guid, +F u32 expiry, +13 u8 flags (4 bound), +14 union by type
(u8 level for seals, crystals, chalice), 4 sockets of 9 bytes from +37 {u8 state (2 filled), u32 gem [H]}, +64 u16 durability*100, +66 u8 fortify level.
Bags: 0 common, 1 material, 2 stash, 3 quest; 20 slots, +5 per expansion. Reasons of 17014: 3 acquired, 6 collected, 7 looted, 8 shop, 16 trade, 23 mail, 24 combine, 2/12 removed.

| opcode | dir | layout |
|---|---|---|
| 17004 | S>C | u16, u16 n, items: writes each into its (bag, slot) |
| 17014 | S>C | log text: u8 reason, u8 n, {u32 id, u16 count, u8 added}* |
| 17002 (18) | C>S | use: u8 bag, u8 slot, u32 target |
| 17003 (25) | C>S | move: u32 stash npc @0C, u8 seq @10, u8 from bag, u16 from slot, u8 to bag, u16 to slot (FFFF any), u16 count |
| 17011 (13) | C>S | sort bag u8 |
| 13502 / 13504 (17) | C>S | equip {u16 bag slot, u16 equip slot, u8 seq} / unequip {u16 equip slot, u16 bag slot or FFFF, u8 seq} |
| 1039 | S>C | header id wears: u8 slot, item |
| 13525 | S>C | durability: u8 slot, u16, u16 |
| 13524 | S>C | whole SCharVisual of u32 id @0C |

Equipment slot from item.dat +A0: 0-8 same, 9 ring -> 9 or 10, 10 -> 11, 11 -> 12, 12 -> 13, 13 -> 14, 14 -> 15, 15 -> 16, 16 -> 17, 17 -> 21, 18-21 -> 22-25, chalice (type 15) -> 18.

item.dat raw offsets: +04 duration, +10 price, +14 id, +18 u16 quality, +1A u16 level, +1C type, +47 movable, +49 sellable (sell price = max(1, price / 10000)), +60 tradeable, +69 binds, +70 u16 cooldown group, +74 cooldown ms.
Consumables: +98 hp, +9C mp, +A6 u16 status, +A8 status level. Equipment: +A0 slot, +A2 sex, +A3 class mask, +A4 level, +C0 durability*100, +C8 set, +D0 5 x u8 bonus id,
+D8 5 x i32 bonus value; weapon +1A8 min, +1AA max, +1AC magic; armour +1A2 def, +1A4 mdef, +1A6 hp, +1A8 mp, +1AA hit, +1AC dodge, +1AE/+1B0 attack, +1B2 magic. Bonus ids: `re/item_attr_names.json`, `gear.py`.

## NPCs, quests, shops
| opcode | dir | layout |
|---|---|---|
| 20006 / 20007 | | realm lines 30 x {u16 line, u16 state, 6 bytes} right after login; the client answers with u16 line and only then expects 1307 + 1285 |
| 21702 / 21703 | | clock request (every frame until answered) / u8 sec, min, hour, day, month, weekday, list kind |
| 11011 (18) | C>S | u32 target, u16 1 selected / 2 attack: the server repeats normal attacks by itself |
| 11504 (17) | C>S | talk: u32 npc entity, u8 option |
| 11505 | S>C | dialogue: u32 npc entity, u32 npc table id, u8, u8 n, n x 0x42: {u8 kind 0, u16 quest, u8 state (0 can accept, 1 can finish, 2 active, 3 failed)} / {1, char[64], u8 option} / {2, u8 function} |
| 11506 / 11507 (19) | | accept u16 / result: u16 quest, u32 npc entity, u8 code `TaskAcceptResult%d` |
| 11508 / 11509 | | finish u16 / result: u32 player, u32 npc, u8 code, u16 quest, params |
| 11510 / 11511 | | cancel u16 / u8 error, u16 quest |
| 11513 | S>C | u8 quiet, u8 n, {u16 quest, u8 state, u16 time, u8, u8, u8 counters[3]}* |
| 11514 (17) | S>C | mark over an NPC: u32 npc table id, u8 bits: 1/2 finish, 4 accept, 8/16 active |
| 11502 / 11503 | | ask / list of acceptable quests: u8 0, u16, u8 n, u16 ids |
| 15504 (17) | C>S | teleport: u32 npc, u8 option = row of NpcCarry.slk {npc, option, map, tile x, tile y, level, name} |
| 16602 / 16605 | | open shop u32 npc / stream u16, u32 npc, u16 n, {u16 item, u8 price kind (0 item.dat price, 1 reputation), u32 reputation id, u32 cost, u32 needed reputation id, u32 needed amount}* |
| 16603 (24) / 16606 | | buy: u32 npc, u32 item, u32 count / u16 code `eMsgResBuyResult%d` |
| 16604 (29) / 16607 | | sell: u32 npc, u8 bag, u64 guid, u32 count / u16 (4 cannot sell) |
| 16608 / 16609 / 16610 | | buy back: u32 npc, u64 guid / u32, u64, u16 code / u32 npc, u8 n, n x 0xAD items |

NPC functions (kind 2): 2 shop, 3 teleport, 4 meld pet, 6 rebirth, 7-15 30-33 37 tutorship, 16 skills, 17 guild skill, 18 pet skills, 19 fortify pet, 20 reincarnate pet, 21 crystallize pet,
22 fortify gear, 23 face, 24 avatar, 25 hair, 26 create guild, 27 guild list, 28 ZEN trade, 34 stash, 35 quiz, 36 dismiss guild, 40 combine gems, 41 glow, 42 bless, 43 ally, 45 pet stash,
46 decompose, 47 holy upgrade, 61 chalice, 65-68 stardust, 76 clan, 80 reforge, 88 asteroid, 89 exalted fortify, 97 seal gear. The full list is in the click handler 0x58CE00.

## Social
| opcode | dir | layout |
|---|---|---|
| 12002 | both | CChatData 0x694A50: u8 kind (0 near, 2 guild, 3 party, 4/5 private, 6 world, 7 battle, 9 bulletin, 10 shout, 11 system, 13 union), u32, u32 speaker, str target, str sender, u8, u8, u32, u32, str text, u8, u8, u16 n u64*, u16 n u64*, u8 n items, u8 n pets |
| 10002 (62) 10004 10017 | C>S | party create (name[50]), disband, rename |
| 10006 (16) / S>C (34) | | apply {id} / {u32 id, name[15], u8 class, u8 level, u8} |
| 10007, 10008, 10009 (19), 10011, 10013, 10015 | C>S | accept applicant, invite, answer {id, u8 yes, u16}, leave, kick, promote |
| 10008 (0x435) | S>C | invite: u32 leader, name[15] @10, party name[50] @1F, 6 members @51 |
| 10026 | S>C | party: u32 leader, name[50], u8 n @42, members @43 |
| 10010, 10012, 10014, 10016, 10005 | S>C | member joined (record), left, kicked, new leader, disbanded |
| 10027 / 10028 | S>C | u32 leader, u32 member: marker over a head on / off |
| 10502 (41) | both | friend request: u16 relation, u32, u16 level, u8, u8, u32, name[15] @1A |
| 10503 (49) | C>S | answer: u32 code (1 agree and add, 2 agree, 3 refuse), u16, u32 id @12 |
| 10504 / 10505, 10506 (27) | | remove {u32 id, u16 relation}, block by name[15] |
| 10508 (87) | S>C | one friend: u32 id, u16 relation, u16 level, u8, u8, u32, u32, u16 online @1E, 3 x u8, name[15] @23, guild[21] @32, note[15] @47, u8 |
| 10510 | S>C | list, stream: u8 n, {u16 relation, u32 id, name[15], u16 level, u8, u8, u32, u32, u8, u8, u8, u16 online, note[15]}* |
| 16502 / 16507, 16503 (18) / 16508 | | trade ask {id} / {id, name}; answer {u16 1 yes 2 no, id} / {u16 1 open 2 refused, id, name} |
| 16504 (102) / 16509, 16510 (0x411) | | lock: u8 n, 6 x {u8 bag, u64 guid, u8 count}, u8 pets @49, 3 x u64, u32 coins @62 / own lock ok; partner: u8 n, 6 items, u8 pets @3C7, 3 x 23, u32 coins @40D |
| 16505 16506 / 16511 16513 | | cancel, confirm / cancelled u16, result u16 (0 done, 3 lock failed, 4 failed) |
| 17606 17607 (17) 17608 17609 | | duel ask {id}, answer {id, u8 0 accepted 1 refused}, start {id, f32 x, y, z}, end {winner, loser} |
| 17602, 17603 | | choose PK mode u8, protection mask u8; no reply |
| | 17604 | protection mask a zone forces; as an answer to 17603 the client sends 17603 again without end |
| | 17605 | {u32 id, u8, u8} mode of someone |
| 14003 14004 14005 | | title gained {u16, u8}, choose {u16, u8 hide}, shown {u16, u8} for header id |
| 14007 14008 | S>C | reputation {u16 id, u32 value} |
| 22006 (31) / 22007 | | emote u16, u32 target, 3 x f32, u8 / u16 0, u32 player, u32 target, u16 emote, u8, u32 |

Party member record (0xA6): +0 u32 id, +4 u16 level, +6 u8 class, +7 name[15], +16 u32 id followed or -1, +1A hp, mp, maxhp, maxmp, +2A u32, +2E u16 map, +31 f32 x, y, +39 26 x u32 equipment ids, +A1 u8 sex, +A2 u16 realm line (0 = offline).
Relation bits: 1 friend, 0x100 blocked, 0x200 temporary.

### Guild
13003 list page -> 13063 {u32 page, 12 x {u32 id, name[15], u8 level, u8}}; 13004 (31) find {u32 id, name @10} -> 13064; 13005 (27) create name; 13006 disband; 13007 level up;
13008 (31) invite name -> 13071 {u32 guild, name @10}; 13011 (61) answer u8; 13009 (64) apply {u32 guild} -> 13072 {u32 id, name, +22 level, +28 class}; 13012 (17) decide {id, u8};
13010 kick {id} -> 13073; 13013 leave -> 13074; 13014 (17) rank {id, u8} -> 13075; 13015 (212) notice -> 13076; 13066 disbanded; 13069 full record (0x657F30 + members 0x65ADF0 + buildings);
13070 new member (0x5FCF70: id, name, nickname, u8 level, u32 contribution, u8 rank, u8 class, u32 last online, u16, u8, u8 online, u32, u32 week, ...); 13081 contribution {id, total, week}; 13082 online {id, u8, u8, u32, u8}. Ranks 0 leader .. 5 member.

## Pets and mounts
Pet record CPetData 0x54D5B0, version 0x73, written by `pets.record`: +18 owner, +1C type (Pet.slk), +42 growth, +44 fortify, +46 quality, +48 level, +4C exp, +53 loyalty, +54 speed,
+58.. five attributes, +EC hp, +F0 mp, +F4 max hp, +111 max mp, +12E hit, +14B dodge, +168 attack, +185 magic attack, +1A2 crit, +1C8 free points [H], +1E0 skill ids, +1F0 slots, +515 def, +532 mdef.
An attribute is {base, add, add, add, f32 factor}; the client shows (sum) * factor.

17540 all pets {u8 n, records, u8 n stored}, 17541 update, 17543 new, 17544 gone {guid}, 17545 out {guid}, 17546 resting; 17504 catch {u32 entity}, 17505 summon, 17506 release, 17507 rest, 17508 {u16 assist},
17509 feed, 17520 tame, 17510 points {guid, 5 x u16}, 17513 learn {guid, book guid}.
1046 with flag 0x40: fighter, u64 guid, u32 type, u32 owner entity, u8, u8, u16 title, buffs.

16013 mounts {u16 n, u16 ids, u16 n, u32 values}, 16007 / 16008 gained / lost {u16}, 16003 (15) ride {u16, u8}, 16009 (23) riding {u32 rider, u16 mount, u32 driver, u8}, 16010 off (both ways), 16005 invite passenger.

`re/request_names.tsv` names 324 of the 510 client requests by the button that sends them (`tools/ghidra/buttons.py`).
Packets marked ok by `tools/emu/check_packets.py` were read by the client's own parser without a byte left over.
A pet's five attributes (str, vit, dex, int, spi) are floats {f32 base, f32 add, f32 add, f32 add, f32 factor}; +52 is the nature 0-6 (seen live). Pets may be up to 12 levels above their owner.
Riding: 16003 only picks the mount; the client then casts skill 9550 (3 s) and the server puts the player on it.

## Repair, double EXP, rankings, inspect [C]
| C>S | S>C | Content |
|---|---|---|
| 13511 | (1039) | {u8 worn, u16 slot, FFFF = all}. Price (0x524BA0) = item.dat +BC x (all points - left) / all points, points = durability / 100, none when +80 is set |
| 11019 | 11020 | {u8 1 = only ask, u8 1 = start 0 = pause} / {u16 0, u32 state, u32 seconds from stones, u32 free seconds}; state 0 running, 1 paused, 2 stones used up, 3 all used up, 4 new amounts. 300 free minutes a week |
| 20502 | 20503 | u16 list / {u16 list, u16 n, n x {u32 id, u16 rank from 0, str name, i16 change, u32 value}}. Lists: 1 level (exalted level in the high half), 2 power, 3 PvP, 4 wealth, 6-9, D, E, 16-18; classes 10-14, 1A; guilds 65 level, 66, 67 money, 69; C8 pets. 191-194 and 258 (hex 401-404, 600) use other rows |
| 20502 (200) | 17564 | u16 n, n x {u16 rank from 1, u8 level, u16 change, u32 grade, u32 type, u32 owner, u64 guid, str owner name} |
| 13527 | 13528 | u32 player / {u32 id, u8 sex, u16 profession, equipment as in 1047, u32 magic weapon, u8 its level, u32 power, u8, u8, u8, u16 0 talents, u32, u32 gear grade, u8, u32}. 18020 is sent with it (magic weapon, not answered) |
| 1295 | 1296 | empty; the client times it for the connection lamp (0x5469E0): up to 100 ms, 300 ms, more |

Whispers: typed as `/p Name text`; sent as kind 4 with target `Name`, or with target `/p` and the name still in the text. Chat text must hold the linked name itself: `[url=3NAME]NAME[/url]:text`.

## Fortify [C]
Row L of EquipLevelup.slk (need u32, a, b, c as f32), code 0x713D30: success % = min(100, int(sqrt(10 x crystals + 100 x major + 1000 x super) x 100 / need)), fee = int(a^tier x b^L x c), tier = item.dat +AC.
13506 {u64 gear, u16 x 3 crystals, u8 aid, u8 wanted level, u8 1}; aid 0 none: failure sets level 0; 1 Fortify Charm (item +98 = 0): one level down, never below 5 or 8; 2 F-Protect (+98 = 13, +94 = L + 1): level stays;
3 (+98 = 12, +94 = L + 1): 100 %. The effects of 0-2 are the item and window texts.
Bonus on the base stats of the gear: level x (level + 5) % (0x88CF80); item flag 0x10 or item.dat +1B6 adds 15 % more (0x8B4060) [?].

## Gems [C]
13526 {5 x u64 gem, u64 talisman} from the Combine Gems window (0x76D8A0), 13541 {u32 gem, u32, u64 number, u64 talisman, u64} from another one. Rates 50, 75, 100 % for 3, 4, 5 gems (0x763420); all of one level
(item.dat +94); a Gem Talisman (type 14, +98 = 4, +94 >= gem level) is used up; a failure destroys everything. Next level: item.dat +9C. Gems do not stack.
13519 {u16 gear slot, u16 gem slot, u32 charm} embeds (seen live).

## Marketplace [C]
16802 -> 16804 {u32 n, n x {u32 slot 1-600, u8 kind (2, 3 battlefield), u16 tab, u16 sub-tab, u32 flags, u32 price, u16 percent, u32 item, u32, u8 can be bought, u16 k, k x u8 shop (0 ZEN)}}; it overwrites the empty rows of ShopCenter.slk.
Tabs (read from the running client): 1 hot (0 new, 1 popular, 2 packs), 2 functional (utility, special), 4 forge (fortify, gems), 8 fashion (male, female, misc), 10 mounts (rides, upgrades), 20 pets (upgrades, skills), 40 potions (remedies, buffs),
80 credits, 400 packs. Flags 1 hot, 2 sale, 4 new; higher bits put the item in the "related commodity" lists of other windows. 23502 -> 23503 {u32 error, u32 ZEN}. 16803 {u32 slot, u16 count, u32 price seen}.

## Technology and crafting [C]
| C>S | S>C | Content |
|---|---|---|
| 18502 | 18503 | {u32 points, u32 most, u8 research level, u16, u8 1 = a craft can be learned} |
| 18506 | 18507 | upgrades running: u8 n, n x {u16 skill, u32 seconds left, u8 level} |
| 18511 | 18512 | u8 type / u8 n, n x {u16 skill, u8 level, u32 mastery, u32 proficiency}; level 0 hides the upgrade button, n = 0 offers to learn the craft |
| 18508, 18518, 18517 | 18509 {u16, u8 ok} | {u16 skill} upgrade, cancel (all refunded), speed up with a Tech Seed (1 hour). One at a time, two when owning item 63337, 60040 or 60035 |
| 18513, 18515 | 18514, 18516 | {u8 type} learn, forget a craft (types 2-5, one per character) / {u8 type, u8 ok} |
| 18519 | 18520 | {u32 exhaustion, u32 most} |
| 17008 | 17009 | {u16 recipe item, u16 count, u8} / {u16 result, u16 recipe, u8 last}: 1 failed, 2 coins, 3 energy, 4 skill missing, 5 skill level, 6 bag full, 7 tech points. 17012 stops -> 17013 |
| | 18523 | {u32 points, u32 seconds} gained while offline |

Recipe = item.dat type 12: +98 2 x product, +A4 2 x count, +B0 number of materials, +C8 item and +148 count (next material +C8 bytes on), +3D8 2 x odds of 10000, +3EC coins, +3F0 exhaustion, +3F4 seconds, +3FC quality, +400 type,
+408 skill, +40C skill level, +414 tech points. The skill tree is technologyskill.eml.

## Vending [C]
Layouts at the top of `server/boi/stall.py`. Results of 16706: 1 failed, 2 no such item, 3 coins, 4 map, 5 level (20), 7 not tradeable, 10 selling and buying the same item; of 16711: 1-6, 11 too far, 12 price changed, 13 closed; of 16716: 1-5, 8, 9 bag full, 11, 12.
Only in Atlantis (map 475), not closer than a few steps to another stall. Listed stalls (16724) can be used from anywhere for a 1 % fee.

## Scripts, gates and dungeons of the original server [C]
`server/boi/script.py` reads the script language, `server/boi/systems/scripts.py` is the host with its words. The files come from `tools/data/build_real.py`.

| opcode | layout |
|---|---|
| 1080 | text box with a "Hint" title; used for `BC("dialogbox", ...)` |
| 1098 | text on the screen or in the chat window |
| 1103 | an NPC plays an animation |
| 1177 | an effect file played at a unit, e.g. `tx_xuanli1.ini` for fireworks |
| 1328 | `u8 gate, u8 open`: one gate of the map |
| 1329 | `u16, u32 mask` at 0x0E: bits of all closed gates, sent after a map is loaded |

Walk cells hold the gates in bits 1-7; bit 0 is "never walkable".

## Rules of the original server [C]
- Chance to hit: `100 * 0.8 ^ (dodge / accuracy) + level difference / 100 + 0.5`, at least 10 %.
- Damage: attack less defence, at least 5 % of the attack; a critical hit counts double.
- item.dat: trade price at +12, what it is paid with at +136.

## Message ids found at run time
`re/opcodes_runtime.tsv` is the message registry of the running client (131 ids). Not in the static lists: 17585-17587 (pet evolution), 21703 {u8 sec, min, hour, mday, mon, wday, 5} (server clock, answers 21702), 24203-24205, 24655, 24656.
