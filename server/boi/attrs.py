"""Character attribute ids (client array ATTR[] at 0x1273988) and their place in packet 1013.

Names come from the character sheet (0x6E0AD0 with control names bound in 0x6FD970) and from the
change handler 0x6E8E70. RECORD offsets were extracted by tools/ghidra/attrmap.py."""
HP, MP, SP, LEVEL, EXP, FREE_POINTS = 1, 2, 3, 4, 5, 6
MAX_HP, MAX_MP, MAX_SP = 8, 9, 10
HP_REGEN, MP_REGEN, HIT, SPEED, DODGE = 12, 13, 14, 17, 18
ATTACK_SPEED = 1000                              # server only, no client attribute found
STR, VIT, DEX, INT, SPI = 19, 20, 21, 22, 23     # from the ID_BUTTON_StrengthAdd... bindings at 0x6FC42D
CRIT, HOLY_HIT, LUCKY_HIT = 24, 26, 28
ATK_MIN, ATK_MAX, MAGIC_ATK = 29, 30, 31
FIRE_ATK, ICE_ATK, LIGHT_ATK, DARK_ATK = 32, 33, 34, 35
DEF, MAGIC_DEF = 42, 44
FIRE_DEF, ICE_DEF, LIGHT_DEF, DARK_DEF, HOLY_DEF = 45, 46, 47, 48, 49
COINS, SALARY, CREDIT = 50, 51, 52
KILLS = 56
PHYS_RES, MAGIC_RES, STUN_RES, SLEEP_RES, SILENCE_RES, FREEZE_RES = 59, 60, 61, 62, 63, 64
NEXT_EXP = 68
ZEN, BOUND_COINS, ENERGY = 72, 75, 76
VOYAGE = 78
ALMS, BONUS = 92, 102
DIVINITY = tuple(range(95, 102))
FIRE_SUB, ICE_SUB, LIGHT_SUB, DARK_SUB, PHYS_SUB, MAGIC_SUB = 117, 118, 119, 120, 121, 122      # percent x 100
CRIT_ODDS_SUB, CRIT_HURT_ADD, CRIT_HURT_SUB = 123, 124, 125
HEAL_ADD, BE_HEALED_ADD = 128, 129               # percent x 100
FIELD_LEVEL, FIELD_EXP, FIELD_POINTS = 209, 210, 211            # exalted level, exaltation, exalted skill points
LUCKY_RES = 216

# attr -> (offset in packet 1013, struct format)
RECORD = {
    HP: (0x9EF, 'I'), MP: (0x9F3, 'I'), SP: (0x9F7, 'I'), LEVEL: (0x53, 'H'), EXP: (0x89, 'Q'), FREE_POINTS: (0x51, 'H'),
    MAX_HP: (0x3E1, 'i'), MAX_MP: (0x3E5, 'i'), MAX_SP: (0x3E9, 'i'), HP_REGEN: (0x3F5, 'i'), MP_REGEN: (0x3F9, 'i'),
    HIT: (0x35F, 'i'), DODGE: (0x36F, 'i'), STR: (0x373, 'i'), VIT: (0x377, 'i'), DEX: (0x37B, 'i'), INT: (0x37F, 'i'),
    SPI: (0x383, 'i'), CRIT: (0x387, 'i'), HOLY_HIT: (0x38F, 'i'), LUCKY_HIT: (0x397, 'i'), ATK_MAX: (0x39F, 'i'),
    MAGIC_ATK: (0x3A3, 'i'), FIRE_ATK: (0x3A7, 'i'), ICE_ATK: (0x3AB, 'i'), LIGHT_ATK: (0x3AF, 'i'), DARK_ATK: (0x3B3, 'i'),
    DEF: (0x3C3, 'i'), FIRE_DEF: (0x3CD, 'i'), ICE_DEF: (0x3D1, 'i'), LIGHT_DEF: (0x3D5, 'i'), DARK_DEF: (0x3D9, 'i'),
    COINS: (0x91, 'I'), SALARY: (0x9D, 'I'), CREDIT: (0xA1, 'I'), ZEN: (0x99, 'i'), BOUND_COINS: (0x95, 'I'),
    ENERGY: (0xEA, 'I'), VOYAGE: (0xF6, 'I'), FIELD_LEVEL: (0x1E2, 'B'), FIELD_EXP: (0x1E3, 'I'), FIELD_POINTS: (0x1E7, 'H'),
}
LIMIT = {'B': 0xFF, 'H': 0xFFFF, 'I': 0xFFFFFFFF, 'i': 0x7FFFFFFF, 'Q': 0x7FFFFFFFFFFFFFFF}
