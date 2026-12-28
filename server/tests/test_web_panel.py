"""End-to-end HTTP integration tests for the built-in Web Control Panel (web_panel.py + web_ui.html)."""
import asyncio
import json
import os
import tempfile
import unittest

from fake_client import A, ServerTest, start_server
from boi.web_panel import WebPanel


async def http_req(port, method, path, body=None, headers=None):
    reader, writer = await asyncio.open_connection('127.0.0.1', port)
    hdrs = {'Host': '127.0.0.1', 'Connection': 'close', **(headers or {})}
    raw_body = json.dumps(body).encode('utf-8') if body is not None else b''
    if body is not None:
        hdrs['Content-Type'] = 'application/json'
        hdrs['Content-Length'] = str(len(raw_body))
    req = f'{method} {path} HTTP/1.1\r\n' + ''.join(f'{k}: {v}\r\n' for k, v in hdrs.items()) + '\r\n'
    writer.write(req.encode('latin-1') + raw_body)
    await writer.drain()
    resp = await reader.read()
    writer.close()
    await writer.wait_closed()
    head, _, payload = resp.partition(b'\r\n\r\n')
    status = int(head.split(b'\r\n', 1)[0].split(b' ')[1])
    return status, head.decode('latin-1'), payload


class WebPanelTests(ServerTest):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self._cfg_file = tempfile.NamedTemporaryFile('w', suffix='.json', delete=False, encoding='utf-8')
        json.dump({'exp_rate': 1.0, 'coin_rate': 1.0}, self._cfg_file)
        self._cfg_file.close()
        self.srv.config_path = self._cfg_file.name
        self.srv.config['web_host'] = '127.0.0.1'
        self.srv.config['web_port'] = 0
        self.panel = WebPanel(self.srv)
        self.panel.want_port = 0
        await self.panel.start()
        self.srv.web = self.panel

    async def asyncTearDown(self):
        await super().asyncTearDown()
        try:
            os.unlink(self._cfg_file.name)
        except OSError:
            pass

    async def req(self, method, path, body=None, headers=None):
        st, _, data = await http_req(self.panel.port, method, path, body, headers)
        return st, json.loads(data.decode('utf-8'))

    async def test_ui_overview_search_and_auth(self):
        # Dashboard HTML served at /
        st, head, body = await http_req(self.panel.port, 'GET', '/')
        self.assertEqual(st, 200)
        self.assertIn('text/html', head)
        self.assertIn(b'BOI Control Panel', body)

        # Overview + catalog search
        st, ov = await self.req('GET', '/api/overview')
        self.assertEqual(st, 200)
        self.assertEqual(ov['mall_offers'], 521)
        self.assertGreaterEqual(len(ov['kits']), 19)

        st, sr = await self.req('GET', '/api/search?type=item&q=Fortify')
        self.assertEqual(st, 200)
        self.assertTrue(any('Fortify' in x['name'] for x in sr['results']))

        # Password protection enforcement
        self.panel.password = 'secret123'
        st, _ = await self.req('GET', '/api/overview')
        self.assertEqual(st, 401)
        st, _ = await self.req('GET', '/api/overview', headers={'X-Admin-Token': 'secret123'})
        self.assertEqual(st, 200)
        self.panel.password = ''

        # Another web page in the same browser cannot drive the panel
        st, _ = await self.req('GET', '/api/overview', headers={'Origin': 'http://evil.example'})
        self.assertEqual(st, 403)
        st, _ = await self.req('GET', '/api/overview', headers={'Host': 'evil.example'})
        self.assertEqual(st, 403)
        st, _ = await self.req('GET', '/api/overview', headers={'Origin': 'http://127.0.0.1'})
        self.assertEqual(st, 200)

    async def test_online_and_offline_player_inventory_pet_and_action_editing(self):
        c = await self.player('WebHero')
        p = c.p
        rid = p.eid

        # Live edit online player stats & currencies
        st, res = await self.req('POST', f'/api/players/{rid}/edit', {
            'level': 115, 'coins': 9_999_999, 'zen': 50_000, 'salary': 25_000, 'coupons': 1000,
            'field_level': 15, 'field_exp': 88888, 'field_points': 30, 'energy': 4500, 'pk_value': 4, 'gm': True,
        })
        self.assertEqual(st, 200)
        self.assertEqual(p.level, 115)
        self.assertEqual(p.attrs[A.COINS], 9_999_999)
        self.assertEqual(p.attrs[A.ZEN], 50_000)
        self.assertEqual(p.field_level, 15)
        self.assertEqual(p.attrs[A.ENERGY], 4500)
        self.assertEqual(p.vars['pk_value'], 4)
        self.assertEqual(p.gm, 1)

        # Inventory add -> edit (fortify/gems/charm/bound) -> equip -> edit equipped -> unequip -> delete
        st, res = await self.req('POST', f'/api/players/{rid}/inventory/add', {'item_id': 20868, 'count': 1, 'fortify': 5, 'bound': True})
        self.assertEqual(st, 200)
        bag_item = next(x for x in res['player']['bags']['0'] if x['id'] == 20868)
        self.assertEqual(bag_item['fortify'], 5)
        self.assertTrue(bag_item['bound'])

        st, res = await self.req('POST', f'/api/players/{rid}/inventory/edit', {
            'bag': bag_item['bag'], 'slot': bag_item['slot'], 'fortify': 10, 'charm': 55028, 'sealed': True,
        })
        self.assertEqual(st, 200)
        edited = next(x for x in res['player']['bags']['0'] if x['slot'] == bag_item['slot'])
        self.assertEqual(edited['fortify'], 10)
        self.assertEqual(edited['charm'], 55028)

        st, res = await self.req('POST', f'/api/players/{rid}/inventory/equip', {'bag': bag_item['bag'], 'slot': bag_item['slot']})
        self.assertEqual(st, 200)
        self.assertIn(21, p.equipment)

        st, res = await self.req('POST', f'/api/players/{rid}/inventory/unequip', {'equip_slot': 21})
        self.assertEqual(st, 200)
        self.assertNotIn(21, p.equipment)

        slot_now = next(x for x in res['player']['bags']['0'] if x['id'] == 20868)
        st, res = await self.req('POST', f'/api/players/{rid}/inventory/delete', {'bag': slot_now['bag'], 'slot': slot_now['slot']})
        self.assertEqual(st, 200)
        self.assertFalse(any(x['id'] == 20868 for x in res['player']['bags']['0']))

        # Actions: give_pet + edit 64-bit pet GUID + delete pet + apply kit + teleport + mail + gm_cmd
        st, res = await self.req('POST', f'/api/players/{rid}/action', {'action': 'give_pet', 'pet': 'Anubis', 'level': 80, 'quality': 4})
        self.assertEqual(st, 200)
        pet_guid = res['player']['pets'][0]['guid']
        st, res = await self.req('POST', f'/api/players/{rid}/pets/edit', {'guid': pet_guid, 'name': 'BossAnubis', 'fortify': 12, 'growth': 3500})
        self.assertEqual(st, 200)
        self.assertEqual(p.pets[0]['name'], 'BossAnubis')
        self.assertEqual(p.pets[0]['fortify'], 12)

        st, res = await self.req('POST', f'/api/players/{rid}/action', {'action': 'kit', 'kit': 'engrave'})
        self.assertEqual(st, 200)
        self.assertTrue(p.bags)

        st, res = await self.req('POST', f'/api/players/{rid}/action', {'action': 'teleport', 'place': 'atlantis'})
        self.assertEqual(st, 200)
        self.assertEqual(p.map_id, 475)

        st, res = await self.req('POST', f'/api/players/{rid}/action', {'action': 'gm_cmd', 'cmd': 'verify'})
        self.assertEqual(st, 200)
        self.assertIn('Handlers:', res['message'])

        st, res = await self.req('POST', f'/api/players/{rid}/action', {'action': 'mail', 'title': 'Hi', 'coins': 5000, 'zen': 100, 'item_id': 6001, 'count': 5})
        self.assertEqual(st, 200)

        # Disconnect player and verify OFFLINE editing & inventory add persist in SQLite!
        c.close()
        await asyncio.sleep(0.15)
        self.assertNotIn(rid, self.world.players)
        st, res = await self.req('POST', f'/api/players/{rid}/edit', {'level': 125, 'coins': 123456})
        self.assertEqual(st, 200)
        self.assertFalse(res['player']['online'])
        self.assertEqual(res['player']['level'], 125)
        self.assertEqual(res['player']['currencies']['coins'], 123456)
        st, res = await self.req('POST', f'/api/players/{rid}/inventory/add', {'item_id': 6067, 'count': 1})
        self.assertEqual(st, 200)
        self.assertTrue(any(x['id'] == 6067 for x in res['player']['bags']['0']))

    async def test_events_accounts_guilds_and_live_settings(self):
        c = await self.player('EventBoss')
        p = c.p
        self.world.guilds.create(p, 'PanelGuild')

        # Trigger live world events, quiz, fort, arena, spawn mob, dungeon, announce, save_all
        for payload in (
            {'type': 'announce', 'message': 'Panel broadcast test'},
            {'type': 'world_event', 'key': 'loki'},
            {'type': 'world_event', 'key': 'loki', 'stop': True},
            {'type': 'quiz', 'wait': 5, 'count': 3},
            {'type': 'arena'},
            {'type': 'warsoul'},
            {'type': 'fort'},
            {'type': 'fort', 'stop': True},
            {'type': 'war', 'phase': 'fight'},
            {'type': 'spawn_mob', 'monster_id': 32432, 'count': 1, 'player_id': p.eid},
            {'type': 'open_dungeon', 'player_id': p.eid, 'key': 'specter'},
            {'type': 'save_all'},
        ):
            st, res = await self.req('POST', '/api/events/trigger', payload)
            self.assertEqual(st, 200, f'Event trigger {payload} failed: {res}')

        # Accounts & Guild editing
        st, res = await self.req('POST', '/api/accounts/update', {'action': 'create', 'name': 'webadmin2', 'password': 'pw', 'gm': True})
        self.assertEqual(st, 200)
        st, res = await self.req('POST', '/api/accounts/update', {'name': 'webadmin2', 'banned': True})
        self.assertEqual(st, 200)
        self.assertTrue(self.world.db.account('webadmin2')['banned'])

        gid = p.guild['id']
        st, res = await self.req('POST', '/api/guilds/edit', {'id': gid, 'level': 7, 'money': 5_000_000, 'notice': 'Updated via panel'})
        self.assertEqual(st, 200)
        self.assertEqual(p.guild['level'], 7)
        self.assertEqual(p.guild['money'], 5_000_000)

        # Live server settings + persistence to config.json
        st, res = await self.req('POST', '/api/settings', {
            'exp_rate': 5.0, 'coin_rate': 3.0, 'drop_rate': 2.5, 'pet_exp_rate': 4.0,
            'pvp_enabled': False, 'max_players': 200, 'motd': 'Welcome from Web Panel!',
        })
        self.assertEqual(st, 200)
        self.assertEqual(self.srv.config['exp_rate'], 5.0)
        self.assertEqual(self.srv.config['coin_rate'], 3.0)
        self.assertFalse(self.srv.config['pvp_enabled'])
        with open(self._cfg_file.name, encoding='utf-8') as f:
            saved = json.load(f)
        self.assertEqual(saved['exp_rate'], 5.0)
        self.assertEqual(saved['motd'], 'Welcome from Web Panel!')

        # Verify Logs endpoint returns live records
        st, lg = await self.req('GET', '/api/logs')
        self.assertEqual(st, 200)
        self.assertIn('logs', lg)


if __name__ == '__main__':
    unittest.main()
