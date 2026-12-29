"""Tables of the original game server, made by tools/data/build_real.py. They are optional: whoever uses them asks REAL.has
(or gets an empty answer) and falls back to what follows from the client."""
import json
import os
import zlib
from functools import cached_property

from .data import ROOT

FOLDER = os.path.join(ROOT, 'server', 'data', 'real')


class Real:
    def __init__(self):
        self.off = bool(os.environ.get('BOI_NO_REAL'))

    def load(self, name):
        if self.off:
            return {}
        try:
            with open(os.path.join(FOLDER, name + '.z'), 'rb') as f:
                return json.loads(zlib.decompress(f.read()))
        except FileNotFoundError:
            return {}

    def table(self, name):
        """A table whose keys are ids."""
        return {int(k): v for k, v in self.load(name).items()}

    @cached_property
    def spawns(self):
        return self.table('spawns')

    @cached_property
    def shops(self):
        return self.table('shops')

    @cached_property
    def monsters(self):
        return self.table('monsters')

    @cached_property
    def drops(self):
        d = self.load('drops')
        return {k: {int(i): v for i, v in d.get(k, {}).items()} for k in ('monsters', 'packs', 'quests', 'limits')}

    @cached_property
    def classes(self):
        return self.load('classes')

    @cached_property
    def scripts(self):
        d = self.load('scripts')
        return {**{k: {int(i): v for i, v in d.get(k, {}).items()} for k in ('npc', 'item', 'monster', 'dungeon')}, 'area': d.get('area', []), 'files': d.get('files', {})}

    @cached_property
    def revive(self):
        return {int(k): v for k, v in self.load('misc').get('revive', {}).items()}

    @cached_property
    def growth(self):
        """level -> [MaxHP, MaxMP, MinPhyAtk, MaxPhyAtk, MagicAtk, PhyDef, MagicDef, Hit, Flee, Critical, exp] of monsters made for a level"""
        return {int(k): v for k, v in self.load('misc').get('growth', {}).items()}

    @cached_property
    def kinds(self):
        """kind of such a monster -> what those values are multiplied with"""
        return {int(k): v for k, v in self.load('misc').get('kinds', {}).items()}

    @cached_property
    def copies(self):
        """map -> [minutes a private copy lives, tile where the dead come back x, y, type]"""
        return {int(k): v for k, v in self.load('misc').get('copies', {}).items()}

    @cached_property
    def used_up(self):
        """Scripted items the server itself takes away."""
        return set(self.load('misc').get('used_up', ()))


REAL = Real()
