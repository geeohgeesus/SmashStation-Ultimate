"""Generate SSU's original DualSense symbol font. Run with fontTools to update the checked-in TTF.

Coordinates use the same 1024-unit cell and baseline as the previous shared
symbols. No game font, controller artwork or system font is an input.
"""
from math import cos, sin, pi
from pathlib import Path
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen

FACE = ("Circle", "Cross", "Triangle", "Square", "L1", "R1", "L2", "R2", "L1", "R1")
PAD = ("Pad", "Up", "Down", "Left", "Right")
STICK = ("Stick", "LS", "RS", "Click", "L3", "R3")


def buttons():
    for base, filled in ((0xe0a0, False), (0xe0e0, True)):
        for i, label in enumerate(FACE):
            yield base + i, label, filled
    for base, labels in ((0xe0ab, ("Right", "Down", "Up", "Left")), (0xe0eb, PAD[1:]),
                         (0xe079, PAD[1:]), (0xe111, ("Up", "Down", "Left", "Right"))):
        for i, label in enumerate(labels):
            yield base + i, label, base == 0xe0eb
    for base in (0xe0b3, 0xe0b5, 0xe0ef, 0xe0f1):
        yield base, "Options", base >= 0xe0ef
        yield base + 1, "Touchpad", base >= 0xe0ef
    for base in (0xe0c0, 0xe100):
        # The game's filled set stores the right click before the left click.
        for i, label in enumerate(STICK if base == 0xe0c0 else STICK[:4] + ("R3", "L3")):
            yield base + i, label, base == 0xe100
    for k in (0xe0aa, 0xe0ea):
        yield k, "Pad", k == 0xe0ea
    for k in (0xe07e, 0xe0cb, 0xe116):
        yield k, "Horizontal", False
    yield 0xe0ce, "Vertical", False
    for k in (0xe0b9, 0xe0f4):
        yield k, "Home", False
    for k in (0xe0ba, 0xe0f5):
        yield k, "Create", False
    for k in range(0xe121, 0xe12d):
        yield k, "PadBody", False
    # Fixed physical labels for the control editor, even with Cross to select.
    yield 0xe0fa, "Circle", True
    yield 0xe0fb, "Cross", True


def draw(name, filled=False):
    pen = TTGlyphPen(None)

    def point(x, y):
        return round(512 + x), round(388 - y)

    def path(points, hole=False):
        pts = [point(x, y) for x, y in points]
        signed = sum(x * v - y * u for (x, y), (u, v) in zip(pts, pts[1:] + pts[:1]))
        if (signed > 0) != hole:
            pts.reverse()
        pen.moveTo(pts[0])
        for p in pts[1:]:
            pen.lineTo(p)
        pen.closePath()

    def box(x, y, w, h, r, hole=False):
        # Rounded contours with quadratic corners.
        if hole:
            x = -x
        def p(a, b):
            return point(-a if hole else a, b)
        pen.moveTo(p(x-w+r, y-h))
        for a, b, c, d, e, f in (
                (w-r,-h, w,-h, w,-h+r), (w,h-r, w,h, w-r,h),
                (-w+r,h, -w,h, -w,h-r), (-w,-h+r, -w,-h, -w+r,-h)):
            pen.lineTo(p(x+a, y+b))
            pen.qCurveTo(p(x+c, y+d), p(x+e, y+f))
        pen.closePath()

    def disc(x, y, radius, hole=False):
        def p(t, r=radius):
            return point(x + r*cos(t), y + (-1 if hole else 1)*r*sin(t))
        pen.moveTo(p(0))
        for i in range(8):
            pen.qCurveTo(p((i+.5)*pi/4, radius/cos(pi/8)), p((i+1)*pi/4))
        pen.closePath()

    if name in ("Space", ".notdef"):
        return pen.glyph()
    if name == "PadBody":
        path([(-485,240),(-398,-176),(-284,-298),(-166,-298),(-112,-254),
              (112,-254),(166,-298),(284,-298),(398,-176),(485,240),(455,295),
              (389,295),(204,94),(-204,94),(-389,295),(-455,295)])
        path([(-330,-100),(-271,-100),(-271,-159),(-210,-159),(-210,-100),
              (-152,-100),(-152,-38),(-210,-38),(-210,21),(-271,21),(-271,-38),(-330,-38)], True)
        for x, y in ((235,-153),(235,15),(151,-69),(319,-69)):
            disc(x, y, 33, True)
        return pen.glyph()
    if name in PAD + ("Horizontal", "Vertical"):
        for i, label in enumerate(("Up", "Right", "Down", "Left")):
            def key(s, t, end, hole):
                pts = [(-s,-end),(s,-end),(s,-t-s*.62),(0,-t),(-s,-t-s*.62)]
                path([(x*cos(i*pi/2)-y*sin(i*pi/2), x*sin(i*pi/2)+y*cos(i*pi/2)) for x,y in pts], hole)
            key(128, 89, 478, False)
            chosen = (name == label or (name == "Horizontal" and i%2) or
                      (name == "Vertical" and not i%2) or (name == "Pad" and filled))
            if not chosen:
                key(75, 161, 423, True)
        return pen.glyph()

    if name in ("Options", "Touchpad", "Create", "Home") or name.endswith(("1", "2")):
        w, h = 486, 355
        box(0, 0, w, h, 123)
        if not filled:
            box(0, 0, w-55, h-55, 75, True)
    else:
        disc(0, 0, 487)
        if not filled:
            disc(0, 0, 431, True)

    def ink(pts):
        path(pts, filled)

    if name in ("Circle", "Stick", "Click"):
        disc(0, 0, 261, filled)
        if name != "Click":
            disc(0, 0, 173 if name == "Circle" else 130, not filled)
    elif name == "Cross":
        ink([(-229,-164),(-164,-229),(0,-65),(164,-229),(229,-164),(65,0),
             (229,164),(164,229),(0,65),(-164,229),(-229,164),(-65,0)])
    elif name == "Square":
        box(0, 0, 238, 238, 8, filled)
        box(0, 0, 151, 151, 4, not filled)
    elif name == "Triangle":
        ink([(0,-295),(311,230),(-311,230)])
        path([(0,-130),(160,145),(-160,145)], not filled)
    elif name == "Options":
        for y in (-145,0,145):
            box(0, y, 231, 40, 22, filled)
    elif name == "Touchpad":
        box(0, 0, 320, 182, 46, filled)
        box(0, -18, 250, 90, 24, not filled)
    elif name == "Home":
        ink([(0,-215),(237,0),(166,0),(166,185),(42,185),(42,42),(-42,42),(-42,185),(-166,185),(-166,0),(-237,0)])
    elif name == "Create":
        for i in (-1, 0, 1):
            ink([(x*cos(i*.79)-y*sin(i*.79), 148+x*sin(i*.79)+y*cos(i*.79))
                 for x,y in ((-38,-96),(38,-96),(38,-366),(-38,-366))])
    else:
        letters = {
            "L": [(0,0),(78,0),(78,329),(226,329),(226,400),(0,400)],
            "R": [(0,0),(168,0),(241,63),(241,176),(179,230),(258,400),(168,400),(102,247),(77,247),(77,400),(0,400)],
            "S": [(229,0),(229,72),(87,72),(78,82),(78,150),(96,164),(176,164),(237,220),(237,336),(174,400),(5,400),(5,328),(146,328),(159,314),(159,248),(145,235),(61,235),(0,180),(0,62),(63,0)],
            "1": [(11,77),(112,0),(169,0),(169,330),(226,330),(226,400),(23,400),(23,330),(92,330),(92,105),(11,157)],
            "2": [(4,60),(66,0),(178,0),(239,62),(239,171),(78,313),(78,329),(239,329),(239,400),(0,400),(0,282),(161,139),(161,91),(141,71),(97,71),(80,88),(80,128),(4,128)],
            "3": [(6,0),(176,0),(235,58),(235,156),(193,198),(235,237),(235,341),(176,400),(4,400),(4,328),(139,328),(158,307),(158,251),(140,233),(53,233),(53,164),(139,164),(158,145),(158,89),(139,72),(6,72)],
        }
        for base, ch in zip((-269, 33), name):
            ink([(base+x,y-200) for x,y in letters[ch]])
            if ch == "R":
                path([(base+x,y-200) for x,y in [(77,68),(144,68),(164,88),(164,155),(144,178),(77,178)]], not filled)
    return pen.glyph()


def build(dest):
    cmap = {0x20: "Space", 0xfffd: "Space"}
    shapes = {".notdef": draw(".notdef"), "Space": draw("Space")}
    for code, name, filled in buttons():
        glyph = name + ("Fill" if filled else "Line")
        if glyph not in shapes:
            shapes[glyph] = draw(name, filled)
        cmap[code] = glyph
    fb = FontBuilder(1024, isTTF=True)
    fb.setupGlyphOrder(list(shapes))
    fb.setupCharacterMap(cmap)
    fb.setupGlyf(shapes)
    fb.setupHorizontalMetrics({name: (1024, getattr(shape, "xMin", 0)) for name,shape in shapes.items()})
    fb.setupHorizontalHeader(ascent=922, descent=-128)
    fb.setupNameTable({"familyName":"SSU Prompts", "styleName":"Regular", "uniqueFontIdentifier":"SSU Prompts 1",
                       "fullName":"SSU Prompts", "psName":"SSUPrompts-Regular"})
    fb.setupOS2(sTypoAscender=922, sTypoDescender=-128, usWinAscent=922, usWinDescent=128, fsSelection=64)
    fb.setupPost(keepGlyphNames=False)
    fb.font.recalcTimestamp = False
    fb.font["head"].created = fb.font["head"].modified = 3800000000
    fb.save(dest)


if __name__ == "__main__":
    build(Path(__file__).resolve().parents[2] / "runtime/ps5/dualsense.ttf")
