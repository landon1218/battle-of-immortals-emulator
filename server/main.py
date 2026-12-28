"""Battle of the Immortals server. Run: python main.py   (settings: config.json)"""
import argparse
import asyncio
import json
import logging
import os
import signal
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from boi import stats, training  # noqa: F401  (training registers its handlers)
from boi.db import Database
from boi.session import Session
from boi.world import World

DEFAULTS = {
    'host': '127.0.0.1', 'ports': [30001, 30002, 30003, 30004], 'database': 'boi.db',
    'open_login': True, 'public_open_login': False, 'exp_rate': 1.0, 'coin_rate': 1.0, 'drop_rate': 1.0, 'pet_exp_rate': 1.0,
    'pvp_enabled': True, 'max_players': 500, 'motd': '',
    'web_host': '127.0.0.1', 'web_port': 8080, 'web_password': '',
}


class Server:
    def __init__(self, config, trace=False, config_path=None):
        self.config, self.trace, self.config_path = config, trace, config_path
        self.db = Database(os.path.join(HERE, config['database']) if config['database'] != ':memory:' else ':memory:')
        self.world = World(self.db, config)
        stats.known_skills(1)                          # loads the skill book now instead of at the first character
        self.sessions, self.unknown = set(), {}        # unknown: opcode -> times seen
        self.listeners = []
        self.web = None

    async def accept(self, reader, writer):
        s = Session(self, reader, writer)
        self.sessions.add(s)
        await s.run()

    async def start(self):
        if int(self.config.get('web_port', 0) or 0) > 0:
            from boi.web_panel import WebPanel
            self.web = WebPanel(self)
            try:
                await self.web.start()
            except OSError as e:
                logging.warning('web control panel port %s unavailable (%s), skipping', self.config.get('web_port'), e)
                self.web = None
        bound = []
        for port in self.config['ports']:
            try:
                self.listeners.append(await asyncio.start_server(self.accept, self.config['host'], port))
                bound.append(port)
            except OSError as e:
                if len(self.config['ports']) == 1:
                    raise
                logging.warning('port %d unavailable (%s), skipping', port, e)
        if not self.listeners:
            raise OSError('no configured ports could be bound: %s' % self.config['ports'])
        self.bound_ports = bound
        self.ticker = asyncio.create_task(self.world.run())

    async def stop(self):
        if self.web:
            await self.web.stop()
            self.web = None
        for l in self.listeners:
            l.close()
        for s in list(self.sessions):
            s.leave_world()
            s.close()
        self.ticker.cancel()
        self.db.close()
        logging.info('stopped, all characters saved')


def load_config(path):
    cfg = dict(DEFAULTS)
    if os.path.exists(path):
        with open(path, encoding='utf-8') as f:
            cfg.update(json.load(f))
    if cfg.get('public_open_login'):
        cfg['open_login'] = True
    elif cfg['open_login'] and cfg['host'] not in ('127.0.0.1', 'localhost', '::1'):
        logging.warning('open_login accepts any password; turned off because the server listens on %s', cfg['host'])
        cfg['open_login'] = False
    return cfg


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', default=os.path.join(HERE, 'config.json'))
    ap.add_argument('--trace', action='store_true', help='log every packet')
    ap.add_argument('--log', metavar='FILE', help='also write the log to a file')
    a = ap.parse_args()
    out = [logging.StreamHandler()] + ([logging.FileHandler(a.log, 'w', encoding='utf-8')] if a.log else [])
    logging.basicConfig(level=logging.DEBUG if a.trace else logging.INFO, format='%(asctime)s %(levelname).1s %(name)s: %(message)s', handlers=out)
    logging.getLogger('asyncio').setLevel(logging.WARNING)
    end, loop = asyncio.Event(), asyncio.get_running_loop()
    for name in ('SIGTERM', 'SIGBREAK'):                # Ctrl+Break and a closed console window on Windows; Ctrl+C has its own way out
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: loop.call_soon_threadsafe(end.set))
    srv = Server(load_config(a.config), a.trace, config_path=a.config)
    await srv.start()
    logging.info('listening on %s ports %s', srv.config['host'], srv.bound_ports)
    if srv.web and srv.web.port:
        logging.info('Web Control Panel: http://%s:%d/', srv.web.host, srv.web.port)
    try:
        await end.wait()
    finally:
        await srv.stop()


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
