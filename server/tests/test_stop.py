"""The real server process saves everyone when it is told to stop."""
import json
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

SERVER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Stop(unittest.TestCase):
    def test_break_stops_cleanly(self):
        with tempfile.TemporaryDirectory() as d:
            with socket.socket() as s:
                s.bind(('127.0.0.1', 0))
                port = s.getsockname()[1]
            cfg = os.path.join(d, 'config.json')
            with open(cfg, 'w', encoding='utf-8') as f:
                json.dump({'ports': [port], 'database': os.path.join(d, 't.db')}, f)
            win = os.name == 'nt'
            p = subprocess.Popen([sys.executable, '-X', 'utf8', os.path.join(SERVER, 'main.py'), '--config', cfg], stderr=subprocess.PIPE, text=True,
                                 encoding='utf-8', creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if win else 0)
            try:
                for _ in range(100):
                    try:
                        socket.create_connection(('127.0.0.1', port), .2).close()
                        break
                    except OSError:
                        time.sleep(.1)
                p.send_signal(signal.CTRL_BREAK_EVENT if win else signal.SIGTERM)
                err = p.communicate(timeout=10)[1]
            finally:
                if p.poll() is None:
                    p.kill()
                    p.communicate()
            self.assertIn('all characters saved', err)
            self.assertEqual(p.returncode, 0)
            con = sqlite3.connect(os.path.join(d, 't.db'))
            self.assertEqual(con.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            con.close()


if __name__ == '__main__':
    unittest.main()
