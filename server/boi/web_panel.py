"""Built-in async Web Control Panel (Admin Dashboard & REST API, stdlib-only).

Runs on the same asyncio event loop as the game server so online player edits, inventory changes,
event triggers, and live config updates apply instantaneously without thread races, while offline
players are edited directly in SQLite."""
import asyncio
import base64
import collections
import hmac
import json
import logging
import os
import secrets
import time
import urllib.parse

from . import attrs as A
from . import bags, chat, gear, gnet, items, mall, mounts, packets as P, pets, ranking, stats
from .data import DATA
from .skills import BOOK
from .social import grant_title
from .systems import cosmos, field_level, gm_kits, noble, pet_gear, quiz, world_events
from .wire import Writer

log = logging.getLogger('web_panel')
HERE = os.path.dirname(os.path.abspath(__file__))
UI_PATH = os.path.join(HERE, 'web_ui.html')
MAX_BODY = 2 * 1024 * 1024

CLASSES = {1: 'Berzerker', 2: 'Champion', 3: 'Slayer', 4: 'Magus', 5: 'Heretic', 6: 'Summoner'}
BAG_NAMES = {0: 'Common', 1: 'Material', 2: 'Storage', 3: 'Quest'}
EQUIP_NAMES = {
    0: 'Weapon', 1: 'Shield/Offhand', 2: 'Helm', 3: 'Armor', 4: 'Shoulders', 5: 'Gloves',
    6: 'Belt', 7: 'Greaves', 8: 'Boots', 9: 'Ring 1', 10: 'Ring 2', 11: 'Necklace',
    12: 'Amulet/Charm', 13: 'Back Gear', 14: 'Chalice', 15: 'Soul Jade', 16: 'Medal', 17: 'Fashion',
    18: 'Chalice Slot', 19: 'Extra 19', 20: 'Extra 20', 21: 'Emblem',
    22: 'Adornment: Sword', 23: 'Adornment: Armor', 24: 'Adornment: Signet', 25: 'Adornment: Pendant',
}
BATTLE_COINS, BATTLE_ZEN = 107, 113
CURRENCY_MAP = {
    'coins': A.COINS, 'bound_coins': A.BOUND_COINS, 'zen': A.ZEN, 'salary': A.SALARY,
    'credit': A.CREDIT, 'bonus': A.BONUS, 'voyage': A.VOYAGE, 'energy': A.ENERGY,
    'battle_coins': BATTLE_COINS, 'battle_zen': BATTLE_ZEN,
    'field_level': A.FIELD_LEVEL, 'field_exp': A.FIELD_EXP, 'field_points': A.FIELD_POINTS,
    'deity_rank': A.DIVINITY[0], 'deity': A.DIVINITY[1],
}
EDITABLE_SETTINGS = ('exp_rate', 'coin_rate', 'drop_rate', 'pet_exp_rate', 'pvp_enabled', 'open_login', 'public_open_login', 'max_players', 'motd')


class RingLogHandler(logging.Handler):
    def __init__(self, maxlen=250):
        super().__init__()
        self.records = collections.deque(maxlen=maxlen)

    def emit(self, record):
        self.records.append({
            'ts': time.strftime('%H:%M:%S', time.localtime(record.created)),
            'level': record.levelname,
            'name': record.name,
            'msg': self.format(record),
        })


class WebPanel:
    def __init__(self, server):
        self.server = server
        self.world = server.world
        self.db = server.db
        self.host = server.config.get('web_host', '127.0.0.1')
        self.want_port = int(server.config.get('web_port', 8080) or 0)
        self.port = 0
        self.password = str(server.config.get('web_password', '') or '')
        if not self.password and self.host not in ('127.0.0.1', 'localhost', '::1'):
            self.password = secrets.token_urlsafe(18)
            log.warning('web_host=%s without web_password; generated session token: %s', self.host, self.password)
        self._http = None
        self._log_handler = RingLogHandler()
        self._log_handler.setFormatter(logging.Formatter('%(message)s'))

    async def start(self):
        logging.getLogger().addHandler(self._log_handler)
        self._http = await asyncio.start_server(self._handle_conn, self.host, self.want_port)
        self.port = self._http.sockets[0].getsockname()[1]

    async def stop(self):
        if self._http:
            self._http.close()
            self._http = None
        logging.getLogger().removeHandler(self._log_handler)

    # ------------------------------------------------------------------ HTTP transport
    async def _handle_conn(self, reader, writer):
        try:
            raw_head = await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'), timeout=10.0)
            lines = raw_head.decode('latin-1').split('\r\n')
            parts = lines[0].split(' ')
            if len(parts) < 2:
                return
            method, target = parts[0].upper(), parts[1]
            headers = {}
            for line in lines[1:]:
                if ':' in line:
                    k, v = line.split(':', 1)
                    headers[k.strip().lower()] = v.strip()
            clen = int(headers.get('content-length', '0') or '0')
            if clen < 0 or clen > MAX_BODY:
                return await self._send(writer, 413, {'error': 'payload too large'})
            body = await asyncio.wait_for(reader.readexactly(clen), timeout=10.0) if clen else b''
            parsed = urllib.parse.urlsplit(target)
            path = parsed.path
            query = {k: v[-1] for k, v in urllib.parse.parse_qs(parsed.query).items()}
            status, payload, ctype = self._dispatch(method, path, query, headers, body)
            await self._send(writer, status, payload, ctype)
        except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError):
            pass
        except Exception as exc:
            log.exception('web panel error')
            try:
                await self._send(writer, 500, {'error': str(exc)})
            except Exception:
                pass
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    @staticmethod
    async def _send(writer, status, payload, ctype='application/json; charset=utf-8'):
        reasons = {200: 'OK', 400: 'Bad Request', 401: 'Unauthorized', 403: 'Forbidden', 404: 'Not Found', 405: 'Method Not Allowed', 413: 'Payload Too Large', 500: 'Internal Server Error'}
        data = payload if isinstance(payload, bytes) else (payload.encode('utf-8') if isinstance(payload, str) else json.dumps(payload).encode('utf-8'))
        head = (
            f'HTTP/1.1 {status} {reasons.get(status, "OK")}\r\n'
            f'Content-Type: {ctype}\r\n'
            f'Content-Length: {len(data)}\r\n'
            f'Cache-Control: no-store\r\n'
            f'Connection: close\r\n\r\n'
        ).encode('latin-1')
        writer.write(head + data)
        await writer.drain()

    def _authorized(self, headers):
        if not self.password:
            return True
        tok = headers.get('x-admin-token', '')
        if tok and hmac.compare_digest(tok, self.password):
            return True
        auth = headers.get('authorization', '')
        if auth.lower().startswith('basic '):
            try:
                dec = base64.b64decode(auth[6:].strip()).decode('utf-8', 'replace')
                pw = dec.split(':', 1)[1] if ':' in dec else dec
                return hmac.compare_digest(pw, self.password)
            except Exception:
                return False
        return False

    def _same_site(self, headers):
        """Refuse requests made by other web pages (cross-site posts and DNS rebinding)."""
        host, origin = headers.get('host', ''), headers.get('origin')
        if origin is not None and urllib.parse.urlsplit(origin).netloc != host:
            return False
        return bool(self.password) or not host or urllib.parse.urlsplit('//' + host).hostname in ('127.0.0.1', 'localhost', '::1')

    def _dispatch(self, method, path, query, headers, body):
        if not self._same_site(headers):
            return 403, {'error': 'cross-site request refused'}, 'application/json; charset=utf-8'
        if method == 'GET' and path in ('/', '/index.html'):
            if os.path.exists(UI_PATH):
                with open(UI_PATH, 'rb') as f:
                    return 200, f.read(), 'text/html; charset=utf-8'
            return 200, b'<h1>BOI Server Control Panel</h1>', 'text/html; charset=utf-8'
        if path == '/api/auth/check':
            return 200, {'auth_required': bool(self.password), 'ok': self._authorized(headers)}, 'application/json; charset=utf-8'
        if not self._authorized(headers):
            return 401, {'error': 'Authentication required', 'auth_required': True}, 'application/json; charset=utf-8'
        data = {}
        if method in ('POST', 'PUT', 'PATCH') and body:
            try:
                data = json.loads(body.decode('utf-8'))
            except Exception:
                return 400, {'error': 'Invalid JSON body'}, 'application/json; charset=utf-8'

        # Route table
        if method == 'GET' and path == '/api/overview':
            return 200, self.api_overview(), 'application/json; charset=utf-8'
        if method == 'GET' and path == '/api/logs':
            return 200, {'logs': list(self._log_handler.records)}, 'application/json; charset=utf-8'
        if method == 'GET' and path == '/api/players':
            return 200, {'players': self.api_players()}, 'application/json; charset=utf-8'
        if method == 'GET' and path == '/api/search':
            return 200, {'results': self.api_search(query.get('type', 'item'), query.get('q', ''))}, 'application/json; charset=utf-8'
        if method == 'GET' and path == '/api/events':
            return 200, self.api_events(), 'application/json; charset=utf-8'
        if method == 'POST' and path == '/api/events/trigger':
            return self.api_event_trigger(data)
        if method == 'GET' and path == '/api/accounts':
            return 200, {'accounts': self.api_accounts()}, 'application/json; charset=utf-8'
        if method == 'POST' and path == '/api/accounts/update':
            return self.api_account_update(data)
        if method == 'GET' and path == '/api/guilds':
            return 200, {'guilds': self.api_guilds()}, 'application/json; charset=utf-8'
        if method == 'POST' and path == '/api/guilds/edit':
            return self.api_guild_edit(data)
        if method == 'GET' and path == '/api/auctions':
            return 200, {'auctions': self.api_auctions()}, 'application/json; charset=utf-8'
        if method == 'POST' and path == '/api/auctions/cancel':
            return self.api_auction_cancel(data)
        if method == 'GET' and path == '/api/settings':
            return 200, self.api_settings_get(), 'application/json; charset=utf-8'
        if method == 'POST' and path == '/api/settings':
            return self.api_settings_set(data)

        # /api/players/<id>[/...]
        if path.startswith('/api/players/'):
            segs = [s for s in path.split('/') if s]   # ['api', 'players', '<id>', ...]
            if len(segs) >= 3 and segs[2].isdigit():
                rid = int(segs[2])
                rest = '/'.join(segs[3:])
                if method == 'GET' and not rest:
                    res = self.api_player_detail(rid)
                    return (200, res, 'application/json; charset=utf-8') if res else (404, {'error': 'Player not found'}, 'application/json; charset=utf-8')
                if method == 'POST' and rest == 'edit':
                    return self.api_player_edit(rid, data)
                if method == 'POST' and rest == 'action':
                    return self.api_player_action(rid, data)
                if method == 'POST' and rest == 'inventory/add':
                    return self.api_inv_add(rid, data)
                if method == 'POST' and rest == 'inventory/edit':
                    return self.api_inv_edit(rid, data)
                if method == 'POST' and rest == 'inventory/delete':
                    return self.api_inv_delete(rid, data)
                if method == 'POST' and rest == 'inventory/equip':
                    return self.api_inv_equip(rid, data)
                if method == 'POST' and rest == 'inventory/unequip':
                    return self.api_inv_unequip(rid, data)
                if method == 'POST' and rest == 'pets/edit':
                    return self.api_pet_edit(rid, data)
        return 404, {'error': 'Not found: ' + path}, 'application/json; charset=utf-8'

    # ------------------------------------------------------------------ helpers
    def _role_ctx(self, rid):
        """Return (online_player or None, role_dict) for role_id."""
        p = self.world.players.get(rid)
        if p:
            return p, p.to_role()
        r = self.db.role(rid)
        return None, r

    @staticmethod
    def _item_view(it, bag=None, slot=None, equip_slot=None):
        if not it:
            return None
        info = DATA.item(it['id'])
        charm_id = it.get('charm', 0)
        charm_info = DATA.item(charm_id) if charm_id else None
        gems = it.get('gems', [])
        return {
            'bag': bag, 'slot': slot, 'equip_slot': equip_slot,
            'equip_name': EQUIP_NAMES.get(equip_slot, f'Slot {equip_slot}') if equip_slot is not None else None,
            'id': it['id'], 'guid': str(it.get('guid', 0)),
            'name': info.name.strip() if info else f'Item #{it["id"]}',
            'type': info.type if info else -1, 'quality': info.quality if info else 0,
            'count': it.get('count', 1), 'fortify': it.get('fortify', 0),
            'max_fortify': info.max_fortify if info else 0,
            'bound': bool(it.get('bound')), 'sealed': bool(it.get('sealed')),
            'bless': bool(it.get('bless')), 'glow': bool(it.get('glow')),
            'up': it.get('up', 0), 'durability': it.get('durability', 0),
            'charm': charm_id, 'charm_name': charm_info.name.strip() if charm_info else '',
            'gems': [g or 0 for g in gems],
            'gem_names': [DATA.item(g).name.strip() if g and DATA.item(g) else '' for g in gems],
            'expires': it.get('expires', 0),
            'is_gear': bool(info and info.is_gear),
            'can_equip': bool(info and info.equip_slot is not None),
        }

    @staticmethod
    def _pet_view(d, summoned_guid=0):
        kind = pets.kinds().get(d['type'])
        st = pets.stats(d) if kind else {}
        return {
            'guid': str(d['guid']), 'type': d['type'],
            'kind_name': kind.name if kind else f'Pet #{d["type"]}',
            'name': d.get('name', ''), 'level': d.get('level', 1),
            'quality': d.get('quality', 0), 'quality_name': pets.QUALITY[min(4, d.get('quality', 0))],
            'growth': d.get('growth', 0), 'fortify': d.get('fortify', 0),
            'boost': d.get('boost', 0), 'star': d.get('star', 0),
            'loyal': d.get('loyal', 0), 'field': d.get('field', 0),
            'skills': list(d.get('skills', [])), 'exceed': list(d.get('exceed', [])),
            'gear_skills': pet_gear.pet_skills(d),
            'hp': d.get('hp', 0), 'max_hp': st.get(A.MAX_HP, 0),
            'summoned': d['guid'] == summoned_guid,
            'gear': {k: WebPanel._item_view(v, equip_slot=int(k)) for k, v in d.get('gear', {}).items()},
        }

    # ------------------------------------------------------------------ Overview & telemetry
    def api_overview(self):
        w = self.world
        accounts = self.db.all_accounts()
        roles = list(self.db.all_roles())
        return {
            'uptime': int(time.time() - w.started),
            'online_count': len(w.players),
            'max_players': int(self.server.config.get('max_players', 500)),
            'account_count': len(accounts),
            'role_count': len(roles),
            'guild_count': len(w.guilds.all),
            'map_count': len(w.maps),
            'instance_count': sum(1 for m in w.maps.values() if m.key is not None),
            'auction_count': len(w.auction.on_sale()),
            'mall_offers': len(mall.offers()),
            'kits': {k: desc for k, (_, desc) in gm_kits.KITS.items()},
            'places': {k: {'map': v[0], 'x': v[1], 'y': v[2], 'name': v[3]} for k, v in gm_kits.PLACES.items()},
            'world_events': self._event_status(),
            'settings': self.api_settings_get(),
            'online_players': [
                {'id': p.eid, 'name': p.name, 'level': p.level, 'field_level': p.field_level,
                 'class': CLASSES.get(p.profession, '?'), 'map_id': p.map_id,
                 'map_name': DATA.maps.get(p.map_id, f'Map {p.map_id}'), 'gm': bool(p.gm),
                 'coins': p.attrs.get(A.COINS, 0), 'zen': p.attrs.get(A.ZEN, 0),
                 'power': ranking.power(p.attrs)}
                for p in w.players.values()
            ],
        }

    # ------------------------------------------------------------------ Players
    def api_players(self):
        acc_by_id = {a['id']: a for a in self.db.all_accounts()}
        out = []
        seen = set()
        for p in self.world.players.values():
            seen.add(p.eid)
            acc = acc_by_id.get(p.role['account_id'], {})
            out.append({
                'id': p.eid, 'account': acc.get('name', ''), 'account_id': p.role['account_id'],
                'name': p.name, 'online': True, 'profession': p.profession, 'class': CLASSES.get(p.profession, '?'),
                'sex': p.sex, 'level': p.level, 'field_level': p.field_level, 'gm': bool(p.gm),
                'banned': bool(acc.get('banned')), 'map_id': p.map_id,
                'map_name': DATA.maps.get(p.map_id, f'Map {p.map_id}'),
                'coins': p.attrs.get(A.COINS, 0), 'zen': p.attrs.get(A.ZEN, 0),
                'guild': p.guild_name, 'power': ranking.power(p.attrs),
            })
        for r in self.db.all_roles():
            if r['id'] in seen:
                continue
            st = r['state']
            at = {int(k): v for k, v in st.get('attrs', {}).items()}
            acc = acc_by_id.get(r['account_id'], {})
            gid = self.world.guilds.of.get(r['id'])
            out.append({
                'id': r['id'], 'account': acc.get('name', ''), 'account_id': r['account_id'],
                'name': r['name'], 'online': False, 'profession': r['profession'], 'class': CLASSES.get(r['profession'], '?'),
                'sex': r['sex'], 'level': r['level'], 'field_level': at.get(A.FIELD_LEVEL, 0),
                'gm': bool(acc.get('gm')), 'banned': bool(acc.get('banned')),
                'map_id': st.get('map', 128), 'map_name': DATA.maps.get(st.get('map', 128), f'Map {st.get("map", 128)}'),
                'coins': at.get(A.COINS, 0), 'zen': at.get(A.ZEN, 0),
                'guild': gid['name'] if gid else '', 'power': ranking.power(at),
            })
        out.sort(key=lambda x: (not x['online'], -x['level'], x['id']))
        return out

    def api_player_detail(self, rid):
        p, r = self._role_ctx(rid)
        if not r:
            return None
        acc = next((a for a in self.db.all_accounts() if a['id'] == r['account_id']), {})
        st = r['state']
        at = dict(p.attrs) if p else {int(k): v for k, v in st.get('attrs', {}).items()}
        vs = p.vars if p else st.get('vars', {})
        eq = p.equipment if p else {int(k): v for k, v in st.get('equipment', {}).items()}
        bg = p.bags if p else {tuple(map(int, k.split(':'))): v for k, v in st.get('bags', {}).items()}
        bag_sizes = list(p.bag_sizes) if p else list(st.get('bag_sizes', [20, 20, 20, 20]))
        pet_list = p.pets if p else st.get('pets', [])
        summoned_guid = p.pet.data['guid'] if p and p.pet else 0
        sk_map = p.skills if p else {int(k): v for k, v in st.get('skills', {}).items()}
        bag_tabs = {str(t): [] for t in range(4)}
        for (b, s), it in sorted(bg.items()):
            bag_tabs.setdefault(str(b), []).append(self._item_view(it, bag=b, slot=s))
        equip_list = [
            self._item_view(eq.get(slot), equip_slot=slot) or {'equip_slot': slot, 'equip_name': EQUIP_NAMES.get(slot, f'Slot {slot}'), 'empty': True}
            for slot in range(26)
        ]
        skills_out = [
            {'id': sid, 'level': lv, 'name': (BOOK.get(sid, lv).name.strip() if BOOK.get(sid, lv) else f'Skill {sid}')}
            for sid, lv in sorted(sk_map.items())
        ]
        buffs_out = [
            {'id': b.id, 'level': b.level, 'name': (BOOK.status(b.id, b.level).name if BOOK.status(b.id, b.level) else f'Status {b.id}'),
             'left': max(0, int(b.ends - time.monotonic()))}
            for b in (p.buffs.values() if p else ())
        ]
        quests_out = [
            {'id': int(qid), 'name': (self.world.quests.all[int(qid)].name.strip() if int(qid) in self.world.quests.all else f'Quest {qid}')}
            for qid in (p.quests if p else st.get('quests', {}))
        ]
        return {
            'id': r['id'], 'online': p is not None, 'account': acc.get('name', ''), 'account_id': r['account_id'],
            'name': p.name if p else r['name'], 'profession': p.profession if p else r['profession'],
            'class': CLASSES.get(p.profession if p else r['profession'], '?'),
            'sex': p.sex if p else r['sex'], 'gm': bool(p.gm if p else acc.get('gm')), 'banned': bool(acc.get('banned')),
            'level': p.level if p else r['level'], 'exp': at.get(A.EXP, 0), 'next_exp': stats.exp_to_next(p.level if p else r['level']),
            'free_points': at.get(A.FREE_POINTS, 0),
            'hp': p.hp if p else at.get(A.HP, 0), 'max_hp': p.max_hp if p else at.get(A.MAX_HP, 0),
            'mp': p.mp if p else at.get(A.MP, 0), 'max_mp': p.max_mp if p else at.get(A.MAX_MP, 0),
            'sp': p.sp if p else at.get(A.SP, 0), 'energy': at.get(A.ENERGY, 6000),
            'map_id': p.map_id if p else st.get('map', 128),
            'map_name': DATA.maps.get(p.map_id if p else st.get('map', 128), '?'),
            'x': round(p.x if p else st.get('x', 0), 1), 'y': round(p.y if p else st.get('y', 0), 1),
            'power': ranking.power(at),
            'guild': p.guild_name if p else (self.world.guilds.of.get(r['id'], {}).get('name', '') if self.world.guilds.of.get(r['id']) else ''),
            'pk_value': vs.get('pk_value', 0), 'god_mode': bool(vs.get('gm_god')), 'speed_bonus': vs.get('gm_speed', 0),
            'noble_days': max(0, int((vs.get('platinum', {}).get('ends', 0) - time.time()) / 86400)),
            'currencies': {
                'coins': at.get(A.COINS, 0), 'bound_coins': at.get(A.BOUND_COINS, 0),
                'zen': at.get(A.ZEN, 0), 'salary': at.get(A.SALARY, 0),
                'credit': at.get(A.CREDIT, 0), 'bonus': at.get(A.BONUS, 0),
                'coupons': vs.get('coupons', 0), 'voyage': at.get(A.VOYAGE, 0),
                'battle_coins': at.get(BATTLE_COINS, 0), 'battle_zen': at.get(BATTLE_ZEN, 0),
                'field_level': at.get(A.FIELD_LEVEL, 0), 'field_exp': at.get(A.FIELD_EXP, 0),
                'field_points': at.get(A.FIELD_POINTS, 0),
                'deity_rank': at.get(A.DIVINITY[0], 0), 'deity': at.get(A.DIVINITY[1], 0),
            },
            'stats': {
                'str': at.get(A.STR, 0), 'vit': at.get(A.VIT, 0), 'dex': at.get(A.DEX, 0), 'int': at.get(A.INT, 0), 'spi': at.get(A.SPI, 0),
                'atk_min': at.get(A.ATK_MIN, 0), 'atk_max': at.get(A.ATK_MAX, 0), 'magic_atk': at.get(A.MAGIC_ATK, 0),
                'def': at.get(A.DEF, 0), 'magic_def': at.get(A.MAGIC_DEF, 0),
                'hit': at.get(A.HIT, 0), 'dodge': at.get(A.DODGE, 0), 'crit': at.get(A.CRIT, 0),
                'phys_res': at.get(A.PHYS_RES, 0), 'magic_res': at.get(A.MAGIC_RES, 0),
                'speed': at.get(A.SPEED, 460),
            },
            'bag_sizes': bag_sizes, 'bags': bag_tabs, 'equipment': equip_list,
            'pets': [self._pet_view(d, summoned_guid) for d in pet_list],
            'skills': skills_out, 'buffs': buffs_out, 'quests': quests_out,
            'quests_done_count': len(p.quests_done if p else st.get('quests_done', {})),
            'titles': sorted(p.titles if p else st.get('titles', [])),
            'title': p.title if p else st.get('title', 0),
            'mounts': list(p.mounts if p else st.get('mounts', [])),
            'emotes': list(vs.get('emotes', [])),
        }

    def api_player_edit(self, rid, data):
        p, r = self._role_ctx(rid)
        if not r:
            return 404, {'error': 'Player not found'}, 'application/json; charset=utf-8'
        changed_fields = []
        if p:
            # Online live edit
            if 'level' in data:
                gm_kits._set_level(self.world, p, max(1, min(stats.MAX_LEVEL, int(data['level']))))
                changed_fields.append('level')
            if 'profession' in data and int(data['profession']) in CLASSES:
                prof = int(data['profession'])
                if prof != p.profession:
                    p.profession = p.role['profession'] = prof
                    gm_kits._learn_all_skills(self.world, p)
                    self.world.respawn(p)
                    changed_fields.append('profession')
            if 'sex' in data and int(data['sex']) in (0, 1):
                p.sex = p.role['sex'] = int(data['sex'])
                self.world.respawn(p)
                changed_fields.append('sex')
            if 'gm' in data:
                gm_val = 1 if data['gm'] else 0
                p.gm = gm_val
                acc = next((a for a in self.db.all_accounts() if a['id'] == r['account_id']), None)
                if acc:
                    self.db.set_account(acc['name'], gm=gm_val)
                self.world.respawn(p)
                changed_fields.append('gm')
            if 'free_points' in data:
                p.attrs[A.FREE_POINTS] = max(0, int(data['free_points']))
                p.send(P.attributes(p.eid, {A.FREE_POINTS: p.attrs[A.FREE_POINTS]}))
                changed_fields.append('free_points')
            if 'exp' in data:
                p.attrs[A.EXP] = max(0, int(data['exp']))
                p.send(P.attributes(p.eid, {A.EXP: p.attrs[A.EXP]}))
                changed_fields.append('exp')
            if 'pk_value' in data:
                p.vars['pk_value'] = max(0, int(data['pk_value']))
                p.map.broadcast(p, P.pk_color_packet(p))
                changed_fields.append('pk_value')
            if 'god_mode' in data:
                p.vars['gm_god'] = bool(data['god_mode'])
                changed_fields.append('god_mode')
            if 'speed_bonus' in data:
                p.vars['gm_speed'] = max(0, min(500, int(data['speed_bonus'])))
                changed_fields.append('speed_bonus')
            if 'coupons' in data:
                p.vars['coupons'] = max(0, int(data['coupons']))
                mall.balance(self.world, p, None)
                changed_fields.append('coupons')
            if 'field_level' in data:
                field_level.set_level(self.world, p, max(0, min(50, int(data['field_level']))))
                changed_fields.append('field_level')
            if 'deity_rank' in data:
                cosmos._cosmos(self.world, p, [str(max(0, min(61, int(data['deity_rank']))))], lambda *_: None)
                changed_fields.append('deity_rank')
            if 'bag_sizes' in data and isinstance(data['bag_sizes'], list) and len(data['bag_sizes']) == 4:
                for tab, sz in enumerate(data['bag_sizes']):
                    sz = max(20, min(bags.MAX_SIZE, int(sz)))
                    p.bag_sizes[tab] = sz
                    p.send(Writer(1288).u16(0).u8(tab).u8(sz).build())
                changed_fields.append('bag_sizes')
            attr_push = {}
            for key, attr_id in CURRENCY_MAP.items():
                if key in data and key not in ('field_level', 'deity_rank'):
                    v = max(0, int(data[key]))
                    if attr_id == A.ENERGY:
                        v = min(bags.MAX_ENERGY, v)
                    p.attrs[attr_id] = v
                    attr_push[attr_id] = v
                    changed_fields.append(key)
            for k, aid in (('hp', A.HP), ('mp', A.MP), ('sp', A.SP)):
                if k in data:
                    v = max(0, int(data[k]))
                    p.attrs[aid] = v
                    attr_push[aid] = v
                    changed_fields.append(k)
            if attr_push:
                p.send(P.attributes(p.eid, attr_push))
                if A.ZEN in attr_push:
                    mall.balance(self.world, p, None)
            self.world.combat.changed(p)
            self.db.save_roles(p.to_role())
        else:
            # Offline direct SQLite edit
            st = r['state']
            at = st.setdefault('attrs', {})
            vs = st.setdefault('vars', {})
            if 'level' in data:
                lvl = max(1, min(stats.MAX_LEVEL, int(data['level'])))
                r['level'] = lvl
                at[str(A.LEVEL)] = lvl
                changed_fields.append('level')
            if 'profession' in data and int(data['profession']) in CLASSES:
                r['profession'] = int(data['profession'])
                changed_fields.append('profession')
            if 'sex' in data and int(data['sex']) in (0, 1):
                r['sex'] = int(data['sex'])
                changed_fields.append('sex')
            if 'gm' in data:
                acc = next((a for a in self.db.all_accounts() if a['id'] == r['account_id']), None)
                if acc:
                    self.db.set_account(acc['name'], gm=1 if data['gm'] else 0)
                changed_fields.append('gm')
            if 'free_points' in data:
                at[str(A.FREE_POINTS)] = max(0, int(data['free_points']))
                changed_fields.append('free_points')
            if 'exp' in data:
                at[str(A.EXP)] = max(0, int(data['exp']))
                changed_fields.append('exp')
            if 'pk_value' in data:
                vs['pk_value'] = max(0, int(data['pk_value']))
                changed_fields.append('pk_value')
            if 'god_mode' in data:
                vs['gm_god'] = bool(data['god_mode'])
                changed_fields.append('god_mode')
            if 'speed_bonus' in data:
                vs['gm_speed'] = max(0, min(500, int(data['speed_bonus'])))
                changed_fields.append('speed_bonus')
            if 'coupons' in data:
                vs['coupons'] = max(0, int(data['coupons']))
                changed_fields.append('coupons')
            if 'bag_sizes' in data and isinstance(data['bag_sizes'], list) and len(data['bag_sizes']) == 4:
                st['bag_sizes'] = [max(20, min(bags.MAX_SIZE, int(x))) for x in data['bag_sizes']]
                changed_fields.append('bag_sizes')
            for key, attr_id in CURRENCY_MAP.items():
                if key in data:
                    v = max(0, int(data[key]))
                    if attr_id == A.ENERGY:
                        v = min(bags.MAX_ENERGY, v)
                    at[str(attr_id)] = v
                    changed_fields.append(key)
            for k, aid in (('hp', A.HP), ('mp', A.MP), ('sp', A.SP)):
                if k in data:
                    at[str(aid)] = max(0, int(data[k]))
                    changed_fields.append(k)
            self.db.save_roles(r)
        return 200, {'ok': True, 'changed': changed_fields, 'player': self.api_player_detail(rid)}, 'application/json; charset=utf-8'

    def api_player_action(self, rid, data):
        p, r = self._role_ctx(rid)
        if not r:
            return 404, {'error': 'Player not found'}, 'application/json; charset=utf-8'
        act = str(data.get('action', ''))
        msg = 'Done.'
        if act == 'mail':
            item_id = int(data.get('item_id', 0) or 0)
            count = max(1, min(99, int(data.get('count', 1) or 1)))
            it = self.world.new_item(item_id, count) if item_id else None
            if item_id and not it:
                return 400, {'error': f'Unknown item {item_id}'}, 'application/json; charset=utf-8'
            self.world.mail.deliver(
                rid, data.get('sender', 'GM Admin'), 0,
                data.get('title', 'Admin Gift'), data.get('body', 'Sent from the Web Control Panel.'),
                max(0, int(data.get('coins', 0) or 0)), it, zen=max(0, int(data.get('zen', 0) or 0))
            )
            return 200, {'ok': True, 'message': 'Mail delivered.'}, 'application/json; charset=utf-8'
        if act == 'teleport':
            place = str(data.get('place', '')).lower().strip()
            if place in gm_kits.PLACES:
                mid, x, y, title = gm_kits.PLACES[place]
            else:
                mid = int(data.get('map_id', 475))
                if mid not in DATA.maps:
                    return 400, {'error': f'Unknown map {mid}'}, 'application/json; charset=utf-8'
                x, y = float(data.get('x', 160.0)), float(data.get('y', 160.0))
                title = DATA.maps[mid]
            if p:
                self.world.teleport(p, mid, x, y)
            else:
                r['state'].update(map=mid, x=x, y=y)
                self.db.save_roles(r)
            return 200, {'ok': True, 'message': f'Teleported to {title} ({mid}).', 'player': self.api_player_detail(rid)}, 'application/json; charset=utf-8'
        if act == 'expand_bags':
            if p:
                gm_kits._expand_bags(p)
                self.db.save_roles(p.to_role())
            else:
                r['state']['bag_sizes'] = [bags.MAX_SIZE] * 4
                self.db.save_roles(r)
            return 200, {'ok': True, 'message': 'All 4 bag tabs expanded to 70 slots.', 'player': self.api_player_detail(rid)}, 'application/json; charset=utf-8'
        if act == 'give_pet':
            name_or_id = data.get('pet', 'Anubis')
            if isinstance(name_or_id, str) and name_or_id.isdigit():
                name_or_id = int(name_or_id)
            lvl = int(data.get('level', p.level if p else r['level']))
            qual = max(0, min(4, int(data.get('quality', 4))))
            if p:
                d = gm_kits._give_pet(self.world, p, name_or_id, level=lvl, quality=qual)
                self.db.save_roles(p.to_role())
            else:
                kinds = pets.kinds()
                row = kinds.get(name_or_id) if isinstance(name_or_id, int) else next((k for k in kinds.values() if str(name_or_id).lower() in k.name.lower()), next(iter(kinds.values())))
                d = pets.make(row, max(1, lvl), qual)
                r['state'].setdefault('pets', []).append(d)
                self.db.save_roles(r)
            return 200, {'ok': True, 'message': f'Granted pet {d["name"]} (LV{d["level"]}).', 'player': self.api_player_detail(rid)}, 'application/json; charset=utf-8'

        # Online-only instant actions
        if not p:
            return 400, {'error': f'Action "{act}" requires the player to be online (offline edits & mail/teleport/pets/inventory work offline).'}, 'application/json; charset=utf-8'
        if act == 'heal':
            if p.dead:
                self.world.combat.revive(p, p.x, p.y, 1.0)
            p.hp, p.mp, p.sp = p.max_hp, p.max_mp, p.max_sp
            p.attrs[A.ENERGY] = bags.MAX_ENERGY
            p.send(P.attributes(p.eid, {A.HP: p.hp, A.MP: p.mp, A.SP: p.sp, A.ENERGY: p.attrs[A.ENERGY]}))
            msg = 'Player healed & refilled.'
        elif act == 'nocd':
            p.cooldowns.clear()
            p.item_cooldowns.clear()
            p.sp = p.max_sp
            p.send(P.attributes(p.eid, {A.SP: p.sp}))
            msg = 'Cooldowns cleared & XP filled.'
        elif act == 'learn_skills':
            gm_kits._learn_all_skills(self.world, p, include_exalted=bool(data.get('exalted')))
            msg = 'All class skills learned.'
        elif act == 'grant_noble':
            days = max(1, min(365, int(data.get('days', 30))))
            gm_kits._grant_noble(self.world, p, days)
            msg = f'Granted Platinum Noble ({days} days).'
        elif act == 'kit':
            kname = str(data.get('kit', 'starter')).lower().strip()
            entry = gm_kits.KITS.get(kname)
            if not entry:
                return 400, {'error': f'Unknown kit {kname}'}, 'application/json; charset=utf-8'
            out = []
            entry[0](self.world, p, out.append)
            msg = ' '.join(out) or f'Applied kit {kname}.'
        elif act == 'buff':
            sid = int(data.get('status_id', 0))
            lvl = max(1, int(data.get('level', 1)))
            sec = int(data.get('seconds', 0) or 0)
            st = BOOK.item_status(sid, lvl)
            if not st:
                return 400, {'error': f'Unknown status {sid}'}, 'application/json; charset=utf-8'
            self.world.combat.add_status(p, p, st, sec * 1000 if sec else None)
            msg = f'Applied status {st.id} ({st.name}).'
        elif act == 'unbuff':
            for sid in list(p.buffs):
                self.world.combat.remove_status(p, sid)
            msg = 'Cleared all buffs.'
        elif act == 'title':
            tid = int(data.get('title_id', 0))
            grant_title(self.world, p, tid)
            if data.get('equip', True):
                p.title = tid
                from .social import announce_title
                announce_title(self.world, p)
            msg = f'Granted title {tid}.'
        elif act == 'mount':
            mid = data.get('mount_id', 'all')
            if str(mid) == 'all':
                n = sum(gm_kits._unlock_mount(p, i) for i in list(mounts.mounts())[:25])
                msg = f'Unlocked {n} mounts.'
            else:
                mid = int(mid)
                if mid not in mounts.mounts():
                    return 400, {'error': f'Unknown mount {mid}'}, 'application/json; charset=utf-8'
                gm_kits._unlock_mount(p, mid)
                msg = f'Unlocked mount {mid}.'
        elif act == 'kick':
            p.send(P.system_text('You have been disconnected by an administrator.'))
            p.session.leave_world()
            p.session.close()
            return 200, {'ok': True, 'message': 'Player kicked.'}, 'application/json; charset=utf-8'
        elif act == 'gm_cmd':
            cmdline = str(data.get('cmd', '')).strip().lstrip('.!')
            if not cmdline:
                return 400, {'error': 'Empty command'}, 'application/json; charset=utf-8'
            out = []
            parts = cmdline.split()
            entry = chat.COMMANDS.get(parts[0].lower())
            if not entry:
                return 400, {'error': f'Unknown GM command: {parts[0]}'}, 'application/json; charset=utf-8'
            try:
                entry[0](self.world, p, parts[1:], out.append)
            except Exception as exc:
                return 400, {'error': str(exc)}, 'application/json; charset=utf-8'
            msg = '\n'.join(out) or f'Executed .{cmdline}'
        else:
            return 400, {'error': f'Unknown action {act}'}, 'application/json; charset=utf-8'
        self.db.save_roles(p.to_role())
        return 200, {'ok': True, 'message': msg, 'player': self.api_player_detail(rid)}, 'application/json; charset=utf-8'

    # ------------------------------------------------------------------ Inventory & Equipment Editor
    def api_inv_add(self, rid, data):
        p, r = self._role_ctx(rid)
        if not r:
            return 404, {'error': 'Player not found'}, 'application/json; charset=utf-8'
        item_id = int(data.get('item_id', 0) or 0)
        count = max(1, min(999, int(data.get('count', 1) or 1)))
        info = DATA.item(item_id)
        if not info:
            return 400, {'error': f'Unknown item ID {item_id}'}, 'application/json; charset=utf-8'
        extra = {}
        if data.get('bound'):
            extra['bound'] = 1
        if info.is_gear:
            if data.get('fortify'):
                extra['fortify'] = max(0, min(info.max_fortify, int(data['fortify'])))
            if data.get('sealed') and info.sealable:
                extra['sealed'] = 1
            if data.get('bless'):
                extra['bless'] = 1
            if data.get('glow'):
                extra['glow'] = 1
            if data.get('charm'):
                extra['charm'] = int(data['charm'])
        if data.get('expires'):
            extra['expires'] = int(data['expires'])
        it = self.world.new_item(item_id, min(count, info.stack), **extra)
        if p:
            if not self.world.bags.give(p, it):
                return 400, {'error': 'Player bag is full (try Expand Bags first).'}, 'application/json; charset=utf-8'
            self.db.save_roles(p.to_role())
        else:
            st = r['state']
            bg = st.setdefault('bags', {})
            sizes = st.get('bag_sizes', [20, 20, 20, 20])
            tab = int(data.get('bag', info.bag)) if data.get('bag') is not None else info.bag
            slot = next((s for s in range(sizes[tab]) if f'{tab}:{s}' not in bg), None)
            if slot is None:
                return 400, {'error': f'Bag tab {tab} is full.'}, 'application/json; charset=utf-8'
            bg[f'{tab}:{slot}'] = it
            self.db.save_roles(r)
        return 200, {'ok': True, 'message': f'Added {info.name.strip()} x{it["count"]}.', 'player': self.api_player_detail(rid)}, 'application/json; charset=utf-8'

    def _mutate_item(self, it, info, data):
        if 'count' in data and not (info and info.is_gear):
            it['count'] = max(1, min(info.stack if info else 99, int(data['count'])))
        if 'fortify' in data and info and info.is_gear:
            it['fortify'] = max(0, min(info.max_fortify, int(data['fortify'])))
        if 'bound' in data:
            if data['bound']:
                it['bound'] = 1
            else:
                it.pop('bound', None)
        if 'sealed' in data:
            if data['sealed']:
                it['sealed'] = 1
            else:
                it.pop('sealed', None)
        if 'bless' in data:
            if data['bless']:
                it['bless'] = 1
            else:
                it.pop('bless', None)
        if 'glow' in data:
            if data['glow']:
                it['glow'] = 1
            else:
                it.pop('glow', None)
        if 'up' in data:
            it['up'] = max(0, min(15, int(data['up'])))
        if 'charm' in data:
            cid = int(data['charm'] or 0)
            if cid:
                it['charm'] = cid
            else:
                it.pop('charm', None)
        if 'gems' in data and isinstance(data['gems'], list):
            it['gems'] = [int(g) or None for g in data['gems'][:4]]
        if 'durability' in data:
            it['durability'] = max(0, min(65535, int(data['durability'])))

    def api_inv_edit(self, rid, data):
        p, r = self._role_ctx(rid)
        if not r:
            return 404, {'error': 'Player not found'}, 'application/json; charset=utf-8'
        if data.get('equip_slot') is not None:
            es = int(data['equip_slot'])
            if p:
                it = p.equipment.get(es)
                if not it:
                    return 404, {'error': 'Empty equipment slot'}, 'application/json; charset=utf-8'
                self._mutate_item(it, DATA.item(it['id']), data)
                self.world.bags.refresh_gear(p, es)
                self.db.save_roles(p.to_role())
            else:
                eq = r['state'].setdefault('equipment', {})
                it = eq.get(str(es))
                if not it:
                    return 404, {'error': 'Empty equipment slot'}, 'application/json; charset=utf-8'
                self._mutate_item(it, DATA.item(it['id']), data)
                self.db.save_roles(r)
        else:
            bag, slot = int(data['bag']), int(data['slot'])
            if p:
                it = p.bags.get((bag, slot))
                if not it:
                    return 404, {'error': 'Empty bag slot'}, 'application/json; charset=utf-8'
                self._mutate_item(it, DATA.item(it['id']), data)
                self.world.bags.show(p, (bag, slot))
                self.db.save_roles(p.to_role())
            else:
                bg = r['state'].setdefault('bags', {})
                it = bg.get(f'{bag}:{slot}')
                if not it:
                    return 404, {'error': 'Empty bag slot'}, 'application/json; charset=utf-8'
                self._mutate_item(it, DATA.item(it['id']), data)
                self.db.save_roles(r)
        return 200, {'ok': True, 'message': 'Item updated.', 'player': self.api_player_detail(rid)}, 'application/json; charset=utf-8'

    def api_inv_delete(self, rid, data):
        p, r = self._role_ctx(rid)
        if not r:
            return 404, {'error': 'Player not found'}, 'application/json; charset=utf-8'
        if data.get('equip_slot') is not None:
            es = int(data['equip_slot'])
            if p:
                if es in p.equipment:
                    del p.equipment[es]
                    self.world.bags.refresh_gear(p, es)
                    self.db.save_roles(p.to_role())
            else:
                r['state'].get('equipment', {}).pop(str(es), None)
                self.db.save_roles(r)
        else:
            bag, slot = int(data['bag']), int(data['slot'])
            if p:
                if (bag, slot) in p.bags:
                    del p.bags[(bag, slot)]
                    self.world.bags.show(p, (bag, slot))
                    self.db.save_roles(p.to_role())
            else:
                r['state'].get('bags', {}).pop(f'{bag}:{slot}', None)
                self.db.save_roles(r)
        return 200, {'ok': True, 'message': 'Item removed.', 'player': self.api_player_detail(rid)}, 'application/json; charset=utf-8'

    def api_inv_equip(self, rid, data):
        p, r = self._role_ctx(rid)
        if not r:
            return 404, {'error': 'Player not found'}, 'application/json; charset=utf-8'
        bag, slot = int(data['bag']), int(data['slot'])
        if p:
            if not self.world.bags.equip(p, (bag, slot)):
                return 400, {'error': 'Cannot equip that item (check level/class/slot).'}, 'application/json; charset=utf-8'
            self.db.save_roles(p.to_role())
        else:
            bg, eq = r['state'].setdefault('bags', {}), r['state'].setdefault('equipment', {})
            it = bg.get(f'{bag}:{slot}')
            info = it and DATA.item(it['id'])
            es = info and info.equip_slot
            if es is None:
                return 400, {'error': 'Item is not equippable.'}, 'application/json; charset=utf-8'
            old = eq.get(str(es))
            del bg[f'{bag}:{slot}']
            if old:
                bg[f'{bag}:{slot}'] = old
            eq[str(es)] = it
            self.db.save_roles(r)
        return 200, {'ok': True, 'message': 'Item equipped.', 'player': self.api_player_detail(rid)}, 'application/json; charset=utf-8'

    def api_inv_unequip(self, rid, data):
        p, r = self._role_ctx(rid)
        if not r:
            return 404, {'error': 'Player not found'}, 'application/json; charset=utf-8'
        es = int(data['equip_slot'])
        if p:
            self.world.bags.unequip(p, es)
            self.db.save_roles(p.to_role())
        else:
            bg, eq = r['state'].setdefault('bags', {}), r['state'].setdefault('equipment', {})
            it = eq.get(str(es))
            if not it:
                return 404, {'error': 'Empty equipment slot'}, 'application/json; charset=utf-8'
            sizes = r['state'].get('bag_sizes', [20, 20, 20, 20])
            slot = next((s for s in range(sizes[0]) if f'0:{s}' not in bg), None)
            if slot is None:
                return 400, {'error': 'Common bag is full.'}, 'application/json; charset=utf-8'
            del eq[str(es)]
            bg[f'0:{slot}'] = it
            self.db.save_roles(r)
        return 200, {'ok': True, 'message': 'Item unequipped.', 'player': self.api_player_detail(rid)}, 'application/json; charset=utf-8'

    def api_pet_edit(self, rid, data):
        p, r = self._role_ctx(rid)
        if not r:
            return 404, {'error': 'Player not found'}, 'application/json; charset=utf-8'
        guid = int(data.get('guid', 0))
        pet_list = p.pets if p else r['state'].setdefault('pets', [])
        d = next((x for x in pet_list if x['guid'] == guid), None)
        if not d:
            return 404, {'error': 'Pet not found'}, 'application/json; charset=utf-8'
        if data.get('delete'):
            if p:
                if p.pet and p.pet.data is d:
                    self.world.pets.recall(p)
                self.world.pets.drop(p, d)
                self.db.save_roles(p.to_role())
            else:
                pet_list.remove(d)
                self.db.save_roles(r)
            return 200, {'ok': True, 'message': 'Pet removed.', 'player': self.api_player_detail(rid)}, 'application/json; charset=utf-8'
        if 'name' in data and str(data['name']).strip():
            d['name'] = str(data['name']).strip()[:20]
        for field, lo, hi in (('level', 1, 200), ('quality', 0, 4), ('growth', 500, 10000), ('fortify', 0, 15),
                              ('boost', 0, 15), ('star', 0, 10), ('loyal', 0, 100), ('field', 0, 50)):
            if field in data:
                d[field] = max(lo, min(hi, int(data[field])))
        if p:
            self.world.pets.refresh(p, d, heal=True)
            self.db.save_roles(p.to_role())
        else:
            self.db.save_roles(r)
        return 200, {'ok': True, 'message': 'Pet updated.', 'player': self.api_player_detail(rid)}, 'application/json; charset=utf-8'

    # ------------------------------------------------------------------ Catalog search
    @staticmethod
    def api_search(kind, q):
        ql = q.strip().lower()
        out = []
        if kind == 'item':
            for i in DATA.item_infos.values():
                if not ql or ql == str(i.id) or ql in i.name.lower():
                    out.append({'id': i.id, 'name': i.name.strip(), 'extra': f'LV{i.need_level} Q{i.quality} T{i.type}'})
                    if len(out) >= 40:
                        break
        elif kind == 'map':
            for mid, name in sorted(DATA.maps.items()):
                if not ql or ql == str(mid) or ql in name.lower():
                    out.append({'id': mid, 'name': name, 'extra': f'Map #{mid}'})
                    if len(out) >= 40:
                        break
        elif kind == 'monster':
            for m in DATA.monsters.values():
                if not ql or ql == str(m.id) or ql in m.name.lower():
                    out.append({'id': m.id, 'name': m.name.strip(), 'extra': f'LV{m.level} {m.kind}'})
                    if len(out) >= 40:
                        break
        elif kind == 'npc':
            for n in DATA.npcs.values():
                if not ql or ql == str(n.id) or ql in (n.name + ' ' + n.title).lower():
                    out.append({'id': n.id, 'name': n.name.strip(), 'extra': f'Map {n.map} ({n.title or "-"})'})
                    if len(out) >= 40:
                        break
        elif kind == 'pet':
            for k in pets.kinds().values():
                if not ql or ql == str(k.id) or ql in k.name.lower():
                    out.append({'id': k.id, 'name': k.name, 'extra': f'LV{k.carry} ★{k.star}'})
                    if len(out) >= 40:
                        break
        elif kind == 'mount':
            for m in mounts.mounts().values():
                if not ql or ql == str(m.id) or ql in m.name.lower():
                    out.append({'id': m.id, 'name': m.name, 'extra': f'+{m.speed}%'})
                    if len(out) >= 40:
                        break
        elif kind == 'status':
            for (sid, lv), st in BOOK.statuses.items():
                if lv == 1 and (not ql or ql == str(sid) or ql in st.name.lower()):
                    out.append({'id': sid, 'name': st.name, 'extra': st.text[:60]})
                    if len(out) >= 40:
                        break
        return out

    # ------------------------------------------------------------------ Events & World Control
    def _event_status(self):
        w = self.world
        return {
            'running_world': {k: {'name': e.name, 'map_id': e.map_id, 'alive': len(e.alive)} for k, e in getattr(w, 'happening', {}).items()},
            'available_world': {k: {'name': cls.name, 'map_id': cls.map_id} for k, cls in world_events.EVENTS.items()},
            'quiz_active': bool(getattr(w, 'quiz', None)),
            'fort_active': bool(getattr(w, 'fort', None) and w.fort.war),
            'territory_phase': getattr(getattr(w, 'domains', None), 'phase_name', lambda: str(getattr(getattr(w, 'domains', None), 'phase', 0)))() if hasattr(w, 'domains') else 'unknown',
            'arena_queue': sum(len(e.players) for e in getattr(getattr(w, 'arena', None), 'queue', ())),
            'warsoul_queue': len(getattr(getattr(w, 'warsoul', None), 'queue', ())),
            'dungeons': list(getattr(w, 'dungeon_runs', {}).keys()),
        }

    def api_events(self):
        from . import dungeon_data as D
        return {
            **self._event_status(),
            'dungeon_keys': [{'key': d.key, 'name': d.name, 'level': d.level, 'modes': list(d.modes)} for d in D.ALL],
        }

    def api_event_trigger(self, data):
        w = self.world
        kind = str(data.get('type', ''))
        if kind == 'announce':
            msg = str(data.get('message', '')).strip()
            if not msg:
                return 400, {'error': 'Empty announcement'}, 'application/json; charset=utf-8'
            chat.announce(w, msg)
            for q in list(w.players.values()):
                q.send(P.system_text(msg, ms=5000))
            return 200, {'ok': True, 'message': f'Broadcast to {len(w.players)} online players.'}, 'application/json; charset=utf-8'
        if kind == 'world_event':
            key = str(data.get('key', '')).lower()
            if key not in world_events.EVENTS:
                return 400, {'error': f'Unknown world event {key}'}, 'application/json; charset=utf-8'
            if data.get('stop'):
                world_events.stop(w, key)
                return 200, {'ok': True, 'message': f'Stopped event {key}.', 'events': self._event_status()}, 'application/json; charset=utf-8'
            e = world_events.start(w, key)
            e.forced = e.always = True
            return 200, {'ok': True, 'message': f'Started {e.name} on map {e.map_id}.', 'events': self._event_status()}, 'application/json; charset=utf-8'
        if kind == 'quiz':
            quiz.start_quiz(w, wait=int(data.get('wait', 15)), count=int(data.get('count', quiz.QUIZ_COUNT)))
            return 200, {'ok': True, 'message': 'BOI Trivia Quiz started!', 'events': self._event_status()}, 'application/json; charset=utf-8'
        if kind == 'arena':
            w.arena.early = True
            return 200, {'ok': True, 'message': 'Champion Arena set to start immediately.', 'events': self._event_status()}, 'application/json; charset=utf-8'
        if kind == 'warsoul':
            w.warsoul.early = True
            return 200, {'ok': True, 'message': 'Warsoul Arena set to start immediately.', 'events': self._event_status()}, 'application/json; charset=utf-8'
        if kind == 'fort':
            if data.get('stop'):
                if w.fort.war:
                    w.fort.finish()
                return 200, {'ok': True, 'message': 'Fort Glacier war ended.', 'events': self._event_status()}, 'application/json; charset=utf-8'
            if not w.fort.war:
                w.fort.start()
            return 200, {'ok': True, 'message': 'Fort Glacier war started!', 'events': self._event_status()}, 'application/json; charset=utf-8'
        if kind == 'war':
            phase = str(data.get('phase', 'fight')).lower()
            from .systems import guild_domain
            dummy = next(iter(w.players.values()), None)
            out = []
            guild_domain._war(w, dummy, [phase], out.append)
            return 200, {'ok': True, 'message': ' '.join(out) or f'Territory War -> {phase}', 'events': self._event_status()}, 'application/json; charset=utf-8'
        if kind == 'spawn_mob':
            mid = int(data.get('monster_id', 0))
            cnt = max(1, min(20, int(data.get('count', 1))))
            row = DATA.monsters.get(mid)
            if not row:
                return 400, {'error': f'Unknown monster ID {mid}'}, 'application/json; charset=utf-8'
            pid = int(data.get('player_id', 0) or 0)
            if pid and pid in w.players:
                p = w.players[pid]
                m, x, y = p.map, p.x + 3, p.y + 3
            else:
                map_id = int(data.get('map_id', 475))
                if map_id not in DATA.maps:
                    return 400, {'error': f'Unknown map {map_id}'}, 'application/json; charset=utf-8'
                m = w.map(map_id)
                x, y = float(data.get('x', 160.0)), float(data.get('y', 160.0))
            spawned = m.spawn_group(row, x, y, cnt)
            for mo in spawned:
                mo.summoned = True
            for q in m.players.values():
                m.refresh(q)
            return 200, {'ok': True, 'message': f'Spawned {cnt}x {row.name.strip()} on map {m.id}.'}, 'application/json; charset=utf-8'
        if kind == 'open_dungeon':
            pid = int(data.get('player_id', 0) or 0)
            p = w.players.get(pid)
            if not p:
                return 400, {'error': 'Select an online player to enter the dungeon.'}, 'application/json; charset=utf-8'
            from .systems import dungeons
            dkey = str(data.get('key', 'specter'))
            args = ['stairs', str(data.get('floor', 1))] if dkey == 'stairs' else ([dkey, str(data['mode'])] if data.get('mode') else [dkey])
            out = []
            dungeons.open_dungeon(w, p, args, out.append)
            return 200, {'ok': True, 'message': ' '.join(out) or f'Opened dungeon {dkey} for {p.name}.', 'events': self._event_status()}, 'application/json; charset=utf-8'
        if kind == 'save_all':
            if w.players:
                self.db.save_roles(*[p.to_role() for p in w.players.values()])
            w.guilds.save()
            w.auction.save()
            return 200, {'ok': True, 'message': f'Saved {len(w.players)} online players, guilds, and auctions.'}, 'application/json; charset=utf-8'
        return 400, {'error': f'Unknown event trigger {kind}'}, 'application/json; charset=utf-8'

    # ------------------------------------------------------------------ Accounts, Guilds, Auctions
    def api_accounts(self):
        counts = collections.Counter(r['account_id'] for r in self.db.all_roles())
        return [{**a, 'role_count': counts[a['id']]} for a in self.db.all_accounts()]

    def api_account_update(self, data):
        act = str(data.get('action', 'update'))
        name = str(data.get('name', '')).strip()
        if not name:
            return 400, {'error': 'Account name required'}, 'application/json; charset=utf-8'
        if act == 'create':
            if self.db.account(name):
                return 400, {'error': 'Account already exists'}, 'application/json; charset=utf-8'
            pw = str(data.get('password', '') or '')
            key = gnet.account_key(name, pw) if pw else None
            self.db.add_account(name, key, gm=1 if data.get('gm') else 0)
            return 200, {'ok': True, 'message': f'Created account {name}.', 'accounts': self.api_accounts()}, 'application/json; charset=utf-8'
        acc = self.db.account(name)
        if not acc:
            return 404, {'error': 'Account not found'}, 'application/json; charset=utf-8'
        fields = {}
        if 'gm' in data:
            fields['gm'] = 1 if data['gm'] else 0
        if 'banned' in data:
            fields['banned'] = 1 if data['banned'] else 0
        if data.get('password'):
            fields['login_key'] = gnet.account_key(name, str(data['password']))
        if fields:
            self.db.set_account(name, **fields)
        for p in list(self.world.players.values()):
            if p.role['account_id'] == acc['id']:
                if 'gm' in fields:
                    p.gm = fields['gm']
                    self.world.respawn(p)
                if fields.get('banned'):
                    p.send(P.system_text('Your account has been banned.'))
                    p.session.leave_world()
                    p.session.close()
        return 200, {'ok': True, 'message': f'Updated account {name}.', 'accounts': self.api_accounts()}, 'application/json; charset=utf-8'

    def api_guilds(self):
        return [
            {'id': g['id'], 'name': g['name'], 'level': g['level'], 'money': g['money'], 'exp': g['exp'],
             'notice': g.get('notice', ''), 'members': len(g.get('members', {}))}
            for g in self.world.guilds.all.values()
        ]

    def api_guild_edit(self, data):
        gid = int(data.get('id', 0))
        g = self.world.guilds.all.get(gid)
        if not g:
            return 404, {'error': 'Guild not found'}, 'application/json; charset=utf-8'
        if 'level' in data:
            g['level'] = max(1, min(10, int(data['level'])))
        if 'money' in data:
            g['money'] = max(0, int(data['money']))
        if 'exp' in data:
            g['exp'] = max(0, int(data['exp']))
        if 'notice' in data:
            g['notice'] = str(data['notice'])[:200]
        self.world.guilds.save()
        for q in self.world.guilds.online(g):
            q.send(self.world.guilds.info(g))
        return 200, {'ok': True, 'message': f'Updated guild {g["name"]}.', 'guilds': self.api_guilds()}, 'application/json; charset=utf-8'

    def api_auctions(self):
        return [
            {'id': x['id'], 'kind': x['kind'], 'title': self.world.auction.title(x), 'seller': x['name'],
             'price': x['price'], 'state': x['state'], 'ends': int(x.get('ends', 0))}
            for x in sorted(self.world.auction.lots.values(), key=lambda v: -v['id'])
        ]

    def api_auction_cancel(self, data):
        lot_id = int(data.get('id', 0))
        x = self.world.auction.lots.get(lot_id)
        if not x:
            return 404, {'error': 'Auction lot not found'}, 'application/json; charset=utf-8'
        x['state'] = 5  # EXPIRED so seller can reclaim
        self.world.auction.save()
        return 200, {'ok': True, 'message': f'Expired lot #{lot_id}.', 'auctions': self.api_auctions()}, 'application/json; charset=utf-8'

    # ------------------------------------------------------------------ Live Server Settings
    def api_settings_get(self):
        c = self.server.config
        return {
            'host': c.get('host', '127.0.0.1'), 'ports': c.get('ports', [30001]),
            'web_host': self.host, 'web_port': self.port or self.want_port,
            'exp_rate': float(c.get('exp_rate', 1.0)),
            'coin_rate': float(c.get('coin_rate', 1.0)),
            'drop_rate': float(c.get('drop_rate', 1.0)),
            'pet_exp_rate': float(c.get('pet_exp_rate', 1.0)),
            'pvp_enabled': bool(c.get('pvp_enabled', True)),
            'open_login': bool(c.get('open_login', True)),
            'max_players': int(c.get('max_players', 500)),
            'motd': str(c.get('motd', '')),
        }

    def api_settings_set(self, data):
        c = self.server.config
        for k in ('exp_rate', 'coin_rate', 'drop_rate', 'pet_exp_rate'):
            if k in data:
                c[k] = max(0.0, min(1000.0, float(data[k])))
        if 'pvp_enabled' in data:
            c['pvp_enabled'] = bool(data['pvp_enabled'])
        if 'open_login' in data:
            c['open_login'] = bool(data['open_login'])
            if c.get('host') not in ('127.0.0.1', 'localhost', '::1'):
                c['public_open_login'] = c['open_login']
        if 'public_open_login' in data:
            c['public_open_login'] = bool(data['public_open_login'])
            c['open_login'] = c['public_open_login']
        if 'max_players' in data:
            c['max_players'] = max(1, min(5000, int(data['max_players'])))
        if 'motd' in data:
            c['motd'] = str(data['motd'])[:240]
        if self.server.config_path:
            disk = {}
            if os.path.exists(self.server.config_path):
                try:
                    with open(self.server.config_path, encoding='utf-8') as f:
                        disk = json.load(f)
                except Exception:
                    disk = {}
            for k in EDITABLE_SETTINGS:
                if k in c:
                    disk[k] = c[k]
            with open(self.server.config_path, 'w', encoding='utf-8') as f:
                json.dump(disk, f, indent=2)
        return 200, {'ok': True, 'message': 'Server settings applied live' + (' & saved to config.json.' if self.server.config_path else '.'),
                     'settings': self.api_settings_get()}, 'application/json; charset=utf-8'
