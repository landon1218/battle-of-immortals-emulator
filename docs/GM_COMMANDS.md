# GM Commands and Testing Kits

Grant GM status to any account:
```powershell
python server/account.py gm ACCOUNT_NAME 1
```
Then type any command in normal game chat prefixed with `.` or `!` (for example `.kit full` or `.gmhelp`).

## Testing Kits (`.kit NAME`)

One command sets up a character with the exact level, gear, currencies, pets, mounts, and consumables to play and verify any system:

| Command | What it gives |
|---|---|
| `.kit list` | Lists all 19 testing kits in chat |
| `.kit starter` | LV30, +5 class gear, all skills, mount, Scorpion pet, HP/MP/food potions, 500k coins, 10k ZEN |
| `.kit pvp` | LV90, +10 class gear, 10k Battlefield Coins, 1k Battlefield ZEN, Deities buffs, revives, Anubis pet |
| `.kit pet` | LV70, male + female Anubis pets (for melding), Pet Fortify Gems & Charms, Rebirth Stones, Fruits of Growth, Slot Unlockers/Emblems, Skill Removal, Growth Boost, Appraisal, Retrain, Sealing Medallion, Awakening Charms, Bumiya Holy Water, 6 Skill Books, LV100 Pet Gear |
| `.kit mount` | LV60, 7 mounts unlocked + Mount Gems |
| `.kit forge` | LV80, socketed gear in bag + Fortify Crystals (Normal/Major/Super), F-Protect +10, Glow of Athena, Embed Charms, Gem Talismans, Removal Charms, Perfect Embed Charms, Gem Polishers, Upgrade Charms, Hephaestus' Hammers, Reforge Seals, Holy Water, Ice Gems |
| `.kit mall` | 100k ZEN, 50k Credit/Salary/Bonus/Perfect Coupons, 10k Battlefield Coins, 1k Battlefield ZEN, 50M Coins, Platinum Noble Card (30d), Wonderland Coins, Easter Egg, Salary Cards, Bag Expansions |
| `.kit marriage` | LV60, Seed of Love, Garden of Gentleness Book, Luxury/Extravagant Wedding Packs, Champagne Tower, Fireworks, Fresh Flowers, Rally Scroll, Teleport Orbs |
| `.kit guild` | LV60, 50M Coins, 20k ZEN ready for guild creation, buildings, Territory War, Fort Glacier |
| `.kit quest` | LV70, Pure Devil Fruit (Demigod), Mermaid Potion LV1 (Q84), Highfly Potion (Q1340), Teleport Orbs |
| `.kit dungeon` | LV120, +12 sealed class gear, all skills, buffs, revives, Athena pet |
| `.kit craft` | LV60, 50,000 Tech Points, Tech Seeds/Stones, gathering ores |
| `.kit cosmos` | LV100, Demigod Title 21, Deity Rank 10, Star Panel LV20, 50k Deity, Common Asteroids, Transmute & Synthesis Charms |
| `.kit endgame` | LV120, Exalted LV30 + 500k Exaltation + 50 Exalted Skill Points, Demigod Rank 15, +15 sealed gear, all skills (incl. Exalted), Relic LV10, 12 Fate Cards, Platinum Noble (30d), Odin pet, Stardust/Starword & Ethereal Seal charms |
| `.kit lottery` | 60 Wonderland Coins, Easter Egg, 10M Coins for Fate Goddess' Diary, Number Lottery, Easter Egg, Quiz & World Events |
| `.kit engrave` | Emblem LV5 + 6 Engraving Blades (active & passive), Back Gear + Eternal Essences, LV45 Purified Soul Gear + Basic Soulgems/Soulcrystals, CC-duration Talismans, Mantle of Haste |
| `.kit books` | LV115, class/master/stealth Character Skillbooks, Force of the Creator (+5 Exalted Skill Points), 10 Action Books (Emotes), Fatecharms, Energy Potions, Scroll of Binding, Impact Crystal |
| `.kit petgear` | LV130 Odin pet, LV100 Pet Gear, Fortify/Conduit/Unbind/Glyphs + Glyph Upgrade Scrolls, Pet Skill Removal Charms, 5 rare Pet Eggs |
| `.kit events` | Asteroid Fragments x20, Consumption 1st Place Prize, Adornment Box, Celesoul Emblems, Zodiac Pet Chests, Starword Upgrade Scroll, Core of Odin x3 & event reward packs |
| `.kit full` | Master verification kit combining endgame, mounts, crafting, mall currencies, and core consumables |

## Built-in Web Control Panel

When you run `python server/main.py`, the live **Web Control Panel** starts automatically at:
```
http://127.0.0.1:8080/
```
See [CONFIGURATION.md](CONFIGURATION.md). Configure `web_host`, `web_port` (set `0` to disable), and `web_password` in `server/config.json`. Features:
- **Live & Offline Player Editor**: Edit level, class, sex, GM flag, Exalted level/EXP/points, Deity rank/points, PK infamy, God Mode, speed, Energy, HP/MP, and all currencies (Coins, Bound Coins, ZEN, Salary, Credit, Bonus, Perfect Coupons, Battle Coins/ZEN, Voyage).
- **Full Inventory, Equipment & Pet Editor**: Inspect all 26 equipment slots and all 4 bag tabs (Common, Material, Storage, Quest), search & add any item from `item.dat`, edit fortify/awakening/gems/carving/talisman/bound/sealed/blessed/glow flags, equip/unequip/delete, and grant/edit/delete pets.
- **One-Click Actions & Testing Kits**: Apply any of the 19 `.kit` presets, heal/revive, clear cooldowns, learn all skills, grant Platinum Noble, teleport to presets or any map/coords, send mail (works offline), kick, or run any GM command directly.
- **Events, World & Spawner**: Start/stop all 6 World Events (`loki`, `nexus`, `feast`, `bounty`, `ruins`, `probe`), Trivia Quiz, Champion's Arena, Warsoul Arena, Fort Glacier War, Territory War phases, spawn any monster/boss, launch dungeons for players, and broadcast world announcements.
- **Accounts, Guilds, Auctions, Live Server Settings & Console Logs**: Create/GM/ban accounts, edit guild levels/funds/EXP, expire auctions, tune `exp_rate`, `coin_rate`, `drop_rate`, `pet_exp_rate`, `pvp_enabled`, `open_login`, `max_players`, and login `motd` live (persisted to `config.json`), and monitor real-time server logs.

## GM Utility & System Commands

### Discovery & Verification
- `.gmhelp [FILTER]` — Search or list all registered GM commands
- `.verify` — Run a live health check of handlers, Marketplace tabs/strips, quests, maps, and players
- `.help` — Print raw usage for all commands
- `.searchnpc TEXT` / `.searchmob TEXT` / `.searchmap TEXT` / `.searchquest TEXT` — Search game tables by name right in chat
- `.find TEXT` — Search item IDs by name

### Character, Stats & Combat
- `.level N [PLAYER]` — Set character level (1–200)
- `.class 1-6` — Switch class (`1` Berzerker, `2` Champion, `3` Slayer, `4` Magus, `5` Heretic, `6` Summoner) and learn all class skills
- `.skills` — Learn all class skills up to current level
- `.cast ID|all` — Test a specific class skill (or every skill in sequence) on the nearest monster
- `.gearset [LEVEL] [FORTIFY]` — Equip a full level-appropriate class gear set
- `.gear [bag] LEVEL [AWAKENING]` — Fortify equipped or bagged gear
- `.wear PERCENT` — Set durability percentage on worn gear
- `.god [on|off]` — Toggle GM invincibility (takes 0 damage)
- `.speed [PERCENT]` — Set extra movement speed bonus (0 resets)
- `.heal` / `.hp N` — Revive & restore HP/MP/XP or set HP directly
- `.buff STATUS_ID [LEVEL] [SECONDS]` / `.unbuff` — Apply or clear status effects
- `.respec` — Refund all spent attribute points back to Free Points
- `.nocd` — Clear all skill/item cooldowns and fill XP energy to max
- `.pk [VALUE|clear]` — Set or clear open-world PK infamy (Red/Yellow name)

### Items, Bags & Currencies
- `.item ID [COUNT]` — Spawn any item from `item.dat`
- `.mallbuy ITEM_ID [COUNT]` — Buy an item directly from the Marketplace catalogue
- `.bagexpand` / `.bag clear` / `.clean` — Expand all 4 bag tabs to 70 slots / clear common tab / reset bags, buffs & PK infamy
- `.coins N` / `.zen N` — Add Coins or ZEN
- `.currency coins|zen|credit|salary|bonus|coupons|bcoins|bzen|all AMOUNT` — Add any currency
- `.noble [DAYS]` — Activate Platinum Noble VIP (up to 90 days, 24 free revives, daily gift)
- `.raffle [wheel|covers]` — Open a free Raffle Wheel or 12-Cover Noble's Gift window
- `.code` — Generate a Fans/Activation Card code

### World, NPCs, Quests & Dungeons
- `.tp PLACE|list` — Teleport to named hubs (`atlantis`, `camp`, `camp1`, `camp2`, `trials`, `garden`, `arena`, `warsoul`, `fort`, `pyramid`, `olympus`, `wonderland`, `starway`, `sunken`, `sea`, `beast`, `nordic`, `bermuda`, `angkor`)
- `.map ID [X Y]` / `.where` — Teleport to map ID / print current map and coordinates
- `.goto PLAYER` / `.summon PLAYER` — Teleport to or summon another player
- `.npc ID` / `.talk NPC` — Teleport to an NPC / open its dialogue
- `.spawn MONSTER_ID [COUNT]` / `.kill` — Spawn monsters / kill nearby monsters
- `.take QUEST` / `.quest ID` — Force-accept any quest / satisfy active quest objectives
- `.dungeon KEY [MODE]` / `.dungeon stairs N` / `.boss` — Enter any of the 24 dungeons, 5 Pyramid chambers, or Endless Stairs floor `N`; jump to next boss

### Pets, Mounts, Social & Endgame
- `.pet NAME [LEVEL] [QUALITY 0-4]` / `.petset FIELD VALUE` / `.petgear [70|100|130]` / `.meldnow` — Spawn, customize, gear, and finish melding pets
- `.mount ID|all` — Unlock mounts
- `.amity PLAYER AMOUNT` — Befriend and add Friendship/Amity (great for weddings)
- `.title ID|all` / `.prefix [ID]` — Grant titles or name prefixes
- `.cosmos [RANK [PANEL]]` / `.deity N` — Set Demigod rank, Star Panel level, and Deity
- `.exalt [LEVEL] [EXALTATION]` — Set Exalted level and Exaltation
- `.relic ID [LEVEL]` / `.card ID|all` / `.butterfly` — Grant Relics, Fate Cards, or refresh Nether Butterfly

### PvP, Guilds & World Events
- `.arena now|go|score MANI SOL|end` — Control Champion's Arena
- `.warsoul now|go` — Control Warsoul 3v3 Arena
- `.guild level|fund|dev|offer|building [KIND] N` — Upgrade your guild and territory buildings
- `.war idle|declare|prepare|fight|forage|auto` / `.war vehicle ID` / `.war give TERRITORY GUILD` — Control Territory War
- `.fort start|end` — Start or end Fort Glacier battle
- `.quiz [SECONDS] [QUESTIONS]` — Start the BOI Quiz
- `.event loki|nexus|feast|bounty|ruins|probe [stop]` — Start or stop world events
- `.say TEXT` — Server-wide system announcement
