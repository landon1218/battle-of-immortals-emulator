"""GM command for working on the protocol: `.send FILE` sends packets from server/probe/FILE.json, [[opcode, "hex body"], ...]."""
import json
import os
import re

from ..chat import command_
from ..wire import Writer

FOLDER = os.path.join(os.path.dirname(__file__), '..', '..', 'probe')


@command_('send', 'send FILE   (packets from server/probe/FILE.json)')
def _send(world, p, args, say):
    if not re.fullmatch(r'\w+', args[0]):
        return say('No such file.')
    try:
        with open(os.path.join(FOLDER, args[0] + '.json'), encoding='utf-8') as f:
            packets = json.load(f)
    except (OSError, ValueError) as e:
        return say(str(e))
    for op, body in packets:
        p.send(Writer(op, p.eid).raw(bytes.fromhex(body)).build())
