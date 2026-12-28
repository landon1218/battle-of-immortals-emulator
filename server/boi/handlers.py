"""Registry of world-packet handlers: @on(opcode) def f(world, player, packet)."""
HANDLERS = {}
GUARDS = []            # fn(world, player, packet) -> True when the request must not be carried out


def on(*opcodes):
    def deco(fn):
        for op in opcodes:
            assert op not in HANDLERS, 'opcode %d handled twice' % op
            HANDLERS[op] = fn
        return fn
    return deco
