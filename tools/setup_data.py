r"""Build the game data the server needs from your own copy of the client.

    python tools/setup_data.py "C:\path\to\BOI-Client"

Writes re/tables, re/strings, re/items.json, re/quests.json and server/data/walk."""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    data = os.path.join(sys.argv[1].strip('"'), 'Data')
    need = ['slk.dat', 'item.dat', 'Other.sqp', 'WorldMap.sqp']
    missing = [n for n in need if not os.path.isfile(os.path.join(data, n))]
    if missing:
        sys.exit('Not a client folder (expected %s inside %s)' % (', '.join(missing), data))
    d = lambda n: os.path.join(data, n)
    r = lambda *n: os.path.join(ROOT, *n)
    os.makedirs(r('server', 'data', 'walk'), exist_ok=True)
    os.makedirs(r('re'), exist_ok=True)
    steps = [
        ('tables', 'slkdat.py', d('slk.dat'), r('re', 'tables')),
        ('strings', 'build_strings.py', d('Other.sqp'), r('re', 'strings')),
        ('items', 'itemdat.py', d('item.dat'), r('re', 'items.json')),
        ('quests', 'build_quests.py', d('Other.sqp'), r('re', 'quests.json')),
        ('walk grids (the slow one)', 'build_walk.py', d('WorldMap.sqp'), r('re', 'tables', 'WorldMapCfg.tsv'), r('server', 'data', 'walk')),
    ]
    for n, (what, script, *args) in enumerate(steps, 1):
        print('[%d/%d] %s...' % (n, len(steps), what), flush=True)
        p = subprocess.run([sys.executable, '-X', 'utf8', r('tools', 'data', script), *args], capture_output=True, text=True, encoding='utf-8', errors='replace')
        if p.returncode:
            sys.exit('%s failed:\n%s' % (script, p.stdout[-2000:] + p.stderr[-4000:]))
    print('Done. Start the server with start-server.bat or: python server/main.py')


if __name__ == '__main__':
    main()
