# Battle of the Immortals - server emulator

A from-scratch server for the Battle of the Immortals client (version 2.80), written in Python with the standard library only.
No database server, no packages to install.

## What you need

- Windows (the client is a Windows program; the server itself is plain Python)
- [Python 3.12 or newer](https://www.python.org/downloads/) - tick **Add python.exe to PATH** while installing
- The 2.80 client. It is not part of this repository; get it from the release thread.

## Quick start

1. Download this repository (Code > Download ZIP) and unpack it.
2. Run `setup-data.bat` and drag your client folder into the window. This reads the game's tables, quests, items and maps out of **your** client. It is needed once.
   (The ready-made server download from the release thread already has this done.)
3. Run `start-server.bat`. Wait for `listening on 127.0.0.1 ports [...]`.
4. In the client folder run `Play.bat`, then log in with any name and password - the account is created on first login.
   (This only happens on your own PC. For a server other people connect to, create accounts first - see
   [Accounts](docs/CONFIGURATION.md#accounts).)

The same from a terminal:

```
python tools/setup_data.py "C:\Games\BOI-Client"
python server/main.py
```

## Configure

Settings are in `server/config.json` (created from `config.example.json` on first start). Rates, message of the day, ports,
playing over LAN or the internet, accounts and the web control panel are all explained in **[docs/CONFIGURATION.md](docs/CONFIGURATION.md)**.

## Make yourself a GM

```
python server/account.py gm YOUR_ACCOUNT 1
```

Then type `.gmhelp` or `.kit list` in game chat. See [docs/GM_COMMANDS.md](docs/GM_COMMANDS.md).

## What works

- Login, character creation, all six classes and their skills, combat, levelling, loot, death and revival
- Quests, NPCs, teleporters, shops, stash, mail, trade, party, friends, chat, guilds
- Pets, mounts, forging and gems, crafting, marketplace, auction, vending stalls
- Duels, PK, arenas, guild wars, dungeons and world events

**How well it has been tested:** the basics (login, walking, fighting, the first quests, pets, mounts, shops, forging, parties, trade, guild creation, stalls)
were played in the real client. Much of the rest has only been exercised by scripted test clients, so expect rough edges -
in particular gem removal, catching wild pets, pet skill books, PK mode, titles, emotes, gathering, guild ranks,
the Champion, Slayer, Magus and Summoner classes, and quests after the early ones.

Things the client does not contain are our own values: where normal monsters stand, loot, shop stock, base stat growth, pet catch
chance, marketplace prices and similar.

### Original server data (optional)

If you have a `GameServer` folder of an original server, the emulator can use its data in place of our own values:

```
python tools/data/build_real.py "D:\path\to\GameServer"
```

This writes `server/data/real`: monster spawns, drops, shops, monster and class stats, and the scripts of NPCs, items, quests and
dungeons. None of it is part of this repository. Without it everything still runs on our own values.

## Development

```
python server/tests/run.py          # scripted client tests over TCP
python tools/verify_all.py          # end-to-end check
python server/main.py --trace       # log every packet
```

Packet and file format notes are in [docs/PROTOCOL.md](docs/PROTOCOL.md). Unknown requests are logged once as `no handler for opcode N`.

## Legal

This is an unofficial, non-commercial fan project for preservation and private play. It is not affiliated with or endorsed by the
game's developer or publisher. Battle of the Immortals, its client and its game data belong to their respective owners,
and none of them are distributed in this repository except the few small derived tables in `server/data`.
