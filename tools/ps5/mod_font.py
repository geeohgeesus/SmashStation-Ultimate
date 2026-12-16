"""Append two proportional faces to the PS5 overlay atlas. Use existing OFL fonts."""
from pathlib import Path
import sys
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]


def build(dest):
    out = Image.new("L", (1536, 6 * 54))
    draw = ImageDraw.Draw(out)
    widths = []
    for face, name in enumerate(("third_party/fonts_open/nintendo_udsg-r_std_003.ttf",
                                 "OpenSmash.Launcher/Assets/Anton-Regular.ttf")):
        font = ImageFont.truetype(str(ROOT/name), 36)
        for n in range(96):
            char = chr(n+32) if n < 95 else " "
            x, y = n % 32 * 48, (face * 3 + n // 32) * 54
            draw.text((x+3, y+39), char, fill=255, anchor="ls", font=font, stroke_width=1-face)
            widths.append(str(round((font.getlength(char) + 1.4) * 16)))
    raw = out.tobytes()
    with dest.open("w", encoding="ascii") as f:
        f.write("static const unsigned short mod_advance[] = {" + ",".join(widths) + "};\n")
        f.write("static const unsigned char mod_bitmap[] = {\n")
        for n in range(0, len(raw), 128):
            f.write(",".join(map(str, raw[n:n+128])) + ",\n")
        f.write("};\n")


if __name__ == "__main__":
    build(Path(sys.argv[1]))
