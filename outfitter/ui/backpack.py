"""The expedition backpack beside the install screens: a cyan pack with a strap, side pockets
and a front pocket, a headlamp clipped to its lid and a carabiner hanging from its side, drawn
in large pixels. The lamp is lit: a stepped diamond of light breathes slowly around it in
levels that fall off with the distance, and the carabiner sways a little. An alert (a step
showing an error) turns the light amber.

    COLUMNS, ROWS            the cells it covers, two pixels high each
    TICK                     the seconds from one picture to the next
    PERIOD                   the ticks after which the picture repeats
    pixels(tick, alert)      the picture at a moment: HEIGHT rows of WIDTH colors
    sway(tick)               how far the carabiner hangs to a side at a moment: -1, 0 or 1

Colors are numbers of the 256-color terminal palette; None lets the terminal's own background
through. The same moment always draws the same picture; nothing here draws or knows curses.
"""

import math

COLUMNS, ROWS = 30, 17
WIDTH, HEIGHT = COLUMNS, 2 * ROWS  # in pixels
TICK = 0.12
PERIOD = 24  # ticks for the glow to grow and fall back, and for the carabiner to swing both ways

GLOW = (None, 235, 23, 30, 36, 37, 43)  # from the dark to the nearest the light reaches
ALERT_GLOW = (None, 235, 52, 94, 130, 172, 214)
LIT, HALO = 231, 195  # the lamp's lens and the pixels beside it
CENTER = (15.0, 12.5)  # of the lens, in pixels
LENS = (14, 12)  # its left pixel; the next one is lit too
STEP = 1.8  # pixels of distance per level
REACH = tuple(round(95 + 50 * (1 + math.sin(tick * 2 * math.pi / PERIOD)) / 2) for tick in range(PERIOD))  # tenths of a pixel
SWAY = tuple(round(1.2 * math.sin(tick * 2 * math.pi / PERIOD)) for tick in range(PERIOD))

STRAP, BUCKLE, CORD, SILVER = 25, 250, 245, 252
LID, LID_TOP, BODY, EDGE, SHADE, SHINE = 38, 45, 31, 38, 25, 117
HOUSING, HOUSING_TOP, HANDLE, GROUND = 240, 244, 244, 235
AMBERS = frozenset(color for color in ALERT_GLOW[2:])
PALETTE = frozenset(
    {LIT, HALO, STRAP, BUCKLE, CORD, SILVER, LID, LID_TOP, BODY, EDGE, SHADE, SHINE, HOUSING, HOUSING_TOP, HANDLE, GROUND}
    | {color for color in GLOW if color is not None}
    | AMBERS
    | {235}
)


def noise(x, y):
    """A fixed number from 0 to 1 for a pair of integers: the grain of the glow."""
    n = (x * 374761393 + y * 668265263) & 0xFFFFFFFF
    n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
    return (n ^ (n >> 16)) / 4294967296


def sway(tick):
    return SWAY[tick % PERIOD]


def glow(tick, x, y, ramp):
    """The color the lamp's light gives a pixel: a diamond, in levels, with a fixed dither."""
    away = abs(x + 0.5 - CENTER[0]) + abs(y + 0.5 - CENTER[1])
    level = max(0, min(len(ramp) - 1, int((REACH[tick % PERIOD] / 10 - away) // STEP)))
    if level and noise(x, y) < 0.2:
        level -= 1
    return ramp[level]


def pixels(tick, alert=False):
    """The picture at a moment, as HEIGHT rows of WIDTH palette colors."""
    ramp = ALERT_GLOW if alert else GLOW
    grid = [[glow(tick, x, y, ramp) for x in range(WIDTH)] for y in range(HEIGHT)]

    def rect(left, top, right, bottom, color, round_corners=False):
        for y in range(top, bottom + 1):
            for x in range(left, right + 1):
                if round_corners and x in (left, right) and y in (top, bottom):
                    continue
                if 0 <= x < WIDTH and 0 <= y < HEIGHT:
                    grid[y][x] = color

    rect(6, 32, 23, 33, GROUND, True)  # where it stands
    rect(12, 6, 17, 6, HANDLE)  # the carrying loop
    rect(12, 7, 12, 9, HANDLE)
    rect(17, 7, 17, 9, HANDLE)
    rect(7, 16, 22, 31, BODY, True)  # the body, lit on its left and shaded below and on its right
    rect(7, 16, 7, 30, EDGE)
    rect(22, 16, 22, 30, SHADE)
    rect(8, 31, 21, 31, SHADE)
    rect(8, 9, 21, 15, LID, True)  # the lid
    rect(9, 9, 20, 9, LID_TOP)
    rect(8, 15, 21, 15, SHADE)
    for left, right in ((4, 6), (23, 25)):  # the side pockets
        rect(left, 22, right, 29, BODY, True)
        rect(left, 29, right, 29, SHADE)
    rect(4, 23, 4, 28, EDGE)
    rect(25, 23, 25, 28, SHADE)
    rect(10, 21, 19, 28, SHADE, True)  # the front pocket, with its flap
    rect(11, 22, 18, 27, LID)
    rect(11, 22, 18, 22, LID_TOP)
    rect(11, 23, 18, 23, SHADE)
    for left in (9, 19):  # the straps down the lid and their buckles
        rect(left, 15, left + 1, 20, STRAP)
        rect(left, 18, left + 1, 19, BUCKLE)
    rect(8, 12, 21, 12, STRAP)  # the headband the lamp is clipped to
    rect(12, 11, 17, 13, HOUSING)  # the headlamp: housing, its top edge and the lit lens
    rect(12, 11, 17, 11, HOUSING_TOP)
    rect(13, 12, 16, 12, HALO)
    rect(LENS[0], LENS[1], LENS[0] + 1, LENS[1], LIT)
    lean = sway(tick)  # the carabiner on its cord, hanging from the side
    for k in range(4):
        grid[16 + k][23 + int(lean * k / 2)] = CORD
    end = 23 + int(lean * 4 / 2)
    rect(end, 20, end + 1, 21, SILVER)
    rect(end, 20, end, 20, SHINE)
    return grid
