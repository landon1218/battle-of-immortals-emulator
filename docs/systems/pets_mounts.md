# Pets and mounts

Sources: message handler 0x6F4140 (`CUIPetMgr::ProcessPetMsg`), windows and senders named below, the NPC texts `re/strings/idx00004.json` (145, 520, 1314, 1448, 1455), item texts.

## Pet record (CPetData 0x54D5B0), members beyond PROTOCOL.md [C]
| off | meaning |
|---|---|
| 44 / 45 | grade (fortify level) now / highest ever |
| 46, 47 | quality 0-4, sex (0 male, 1 female) |
| 50 | generation (1 caught, 2 melded; "Gen. %d") |
| 52, 53 | nature 0-7, loyalty |
| 1E0 / 1F0 vectors | skill per slot (0 none) / slot type (0 closed, 1 attack, 2 auxiliary, 3 support, 4 passive, 5 fortify, 6 special) |
| 200 vector | exceed skills, six slots that open at grade 10-15 |
| 214 | Fruits of Growth eaten (0-3), 100 growth each |
| 21C | lock: 0 open, FFFFFFFF locked, else time the lock ends |
| 221, 222 | growth essence, boost level 0-10 (PetGrowthStrengthen) |
| 22A, 22B | identified, retrain times left |
| 238, 239, 23C | exalted, exalted level, exaltation |
| 240 | sealed |
| 241, 242, 244 | awakening level 0-9, stars above Pet.slk +54, end time of a running awakening |
| 248 | luck points |
| 514 | grade locked: the highest grade counts |
Shown growth = growth x (1 + boost row).

## Requests [C]
17511 {u64 pet, u8 grade, u8 1 = Pet Fortify Charm, u8 1 = luck}; gems 60013 / 60014 / 60015 up to grade 5 / 10 / 15. 17591 {pet} grade lock.
17512 {pet, name}; 17513 {pet, book, u16 slot}; 17514 {u8 0 meld, 1 soul fusion}; 17515 {pet} main, 17577 {pet} assistant, 17578 assistant off, 17518 close, 17519 fetch melded pet.
17521 {pet, u64 rebirth stone, u64 second item}; 17522 {pet} crystallize; 17524 {pet, u64 0} open a slot; 17525 {pet, u16 slot, u64 emblem, u8 wanted type}; 17528 {pet, u64 item, u16 slot} remove a skill.
17530 {pet, pet given up} / 17531 {pet, u8 catalyst} boost; 17532 {pet, u64}; 17533 {pet, pet given up} retrain; 17535 {target, source} soul transfer; 17536 {pet} exalt; 17537 {pet} seal; 17538 {pet, u32 skill}, 17539 {pet, u8 slot} exceed skills.
17583, 17584, 17588 awakening start, one hour less per charm (59982-59984), cancel.
