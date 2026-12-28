# Configuration

The server reads `server/config.json`. `start-server.bat` creates it from `config.example.json` the first time.
Restart the server after editing the file. Another file can be used with `python server/main.py --config FILE`.

## Settings

| Key | Example | Meaning |
|---|---|---|
| `host` | `127.0.0.1` | Address to listen on. `127.0.0.1` = only this PC, `0.0.0.0` = LAN and internet |
| `ports` | `[30001, 30002, 30003, 30004]` | Game ports. Must match the client's `Bin/ServerList.ini` |
| `database` | `boi.db` | Save file for accounts and characters, inside `server/` |
| `open_login` | `true` | Create an account on first login, with no password check. Turned off automatically unless `host` is this PC |
| `public_open_login` | `false` | Keeps `open_login` on even when others can connect. **Anyone can then log in as any account that has no password.** Leave `false` |
| `exp_rate` | `1.0` | Experience multiplier |
| `coin_rate` | `1.0` | Coin drop multiplier |
| `drop_rate` | `1.0` | Item drop multiplier |
| `pet_exp_rate` | `1.0` | Pet experience multiplier |
| `pvp_enabled` | `true` | Allow player against player |
| `max_players` | `500` | Player limit |
| `motd` | `"Welcome"` | Message shown on login |
| `web_host` | `127.0.0.1` | Address of the web control panel |
| `web_port` | `8080` | Port of the panel, `0` turns it off |
| `web_password` | `""` | Panel password |

## Accounts

On your own PC (`host` `127.0.0.1`, the default) just type a new name and password in the game: the account is created.
On a LAN or internet server the game cannot create accounts, so the host makes them with the commands below (or in the web panel).
Account names are not case sensitive; passwords are.

```
python server/account.py add NAME PASSWORD     # create, or change the password
python server/account.py gm NAME 1             # give GM rights (0 takes them away)
python server/account.py ban NAME
python server/account.py unban NAME
python server/account.py list
```

`register NAME PASSWORD` is like `add` but never overwrites an existing account and checks the name and password rules, which is
handy behind a sign-up page. With `register --stdin NAME` the password is read from standard input.

## Playing with friends (LAN or internet)

1. In `config.json` set `"host": "0.0.0.0"`.
2. Create an account for every player with `account.py add` (open login is off from here on). Accounts made by open login have
   no password and are refused until you give them one with `add`.
3. Allow Python through Windows Firewall when asked. For the internet, forward TCP `30001-30004` on your router to the server PC.
4. Each player runs `Set-Server.bat` in the client folder and enters your IP address (LAN) or public IP / domain (internet).

Do **not** forward the web panel port. To reach the panel from another computer use a VPN or SSH tunnel. If you set
`web_host` to anything but this PC without a `web_password`, a random one is generated and printed in the console.

Note that the game protocol is old and not encrypted in any strong sense: tell players not to reuse an important password.

## Web control panel

`http://127.0.0.1:8080/` while the server runs: edit characters, inventory and pets, send mail, start events, change rates and watch the log.

## Backups

Stop the server (Ctrl+C) and copy `server/boi.db`. Characters are saved every 30 seconds and on every clean stop.

## Problems

| Symptom | Fix |
|---|---|
| `Game data is missing` | Run `setup-data.bat` |
| `port ... unavailable` | Another program uses it; change `ports` here and in the client's `Bin/ServerList.ini`, or `web_port` |
| Client cannot connect | Server running? Same address and ports on both sides? Firewall? |
| "Incorrect account" | That account does not exist on this server: create it with `account.py add` |
| "Incorrect password" | Set it again with `account.py add NAME PASSWORD` (also needed for accounts with capital letters made with a download from before this fix) |
| Something in game does nothing | Run `python server/main.py --trace --log server/trace.log`, repeat it, and attach the log to your report (it contains your chat and account names - check it first) |
