"""Run the tests in parallel processes, a few tests each. python tests/run.py [name...]"""
import concurrent.futures
import glob
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
GROUP, WORKERS = 4, 14


def run(job):
    path, names = job
    r = subprocess.run([sys.executable, '-X', 'utf8', path, *names], cwd=HERE, capture_output=True, text=True, encoding='utf-8')
    return path, names, r.returncode, r.stderr


jobs = []
for f in sorted(glob.glob(os.path.join(HERE, 'test_*.py'))):
    if not sys.argv[1:] or any(a in f for a in sys.argv[1:]):
        src = open(f, encoding='utf-8').read()
        ids = [cls + '.' + t for cls, body in re.findall(r'^class (\w+).*?:\n(.*?)(?=^\S|\Z)', src, re.M | re.S) for t in re.findall(r'def (test_\w+)', body)]
        jobs += [(f, ids[i:i + GROUP]) for i in range(0, len(ids), GROUP)]
total, bad = 0, 0
with concurrent.futures.ThreadPoolExecutor(WORKERS) as ex:
    for path, names, code, err in ex.map(run, jobs):
        total += len(names)
        if code or 'Ran %d test' % len(names) not in err:
            bad += 1
            print('FAILED', os.path.basename(path), ' '.join(names), '(exit code %d)' % code)
            print(err)
print('%d tests in %d groups, %d groups failed' % (total, len(jobs), bad))
sys.exit(bad > 0)
