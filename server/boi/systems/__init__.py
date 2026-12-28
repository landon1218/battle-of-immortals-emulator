"""One file per optional game system. Every module here is loaded with the world: its @on handlers register themselves and
its setup(world), if it has one, runs once. A system may also add to stats.SOURCES, npcs.EXTRA_FUNCTIONS, chat.command_.
BOI_SYSTEMS=name,name in the environment loads only these, for working on one while another is broken."""
import importlib
import os
import pkgutil


def load():
    only = [n for n in os.environ.get('BOI_SYSTEMS', '').split(',') if n]
    return [importlib.import_module(__name__ + '.' + m.name) for m in pkgutil.iter_modules(__path__) if not only or m.name in only]
