"""Build the setup screen and package the SmashStation Ultimate Home artwork."""
import shutil
from PIL import Image, ImageDraw, ImageFont

TITLE_NAME = "SmashStation Ultimate"


def make_art(root, work, title):
    branding = root / "tools/ps5/launcher/branding"
    heading_file = root / "OpenSmash.Launcher/Assets/Anton-Regular.ttf"
    body_file = root / "third_party/fonts_open/nintendo_udsg-r_std_003.ttf"
    # Package the existing Home art at native VideoOut resolution. Text and
    # progress are runtime layers. Only the Home tile uses the square icon.
    with Image.open(branding / "home.png") as home:
        img = home.convert("RGB").resize((1920, 1080), Image.Resampling.LANCZOS)
        (title/"setup.bgra").write_bytes(img.convert("RGBA").tobytes("raw","BGRA"))
    heading = ImageFont.truetype(str(heading_file), 60)
    body = ImageFont.truetype(str(body_file), 33)
    headings = []
    for text in ("LOADING GAME", "BUILDING ON PS5", "GAME SETUP"):
        mask = Image.new("L", (420, 68))
        ImageDraw.Draw(mask).text((0, 2), text, font=heading, fill=255, anchor="lt")
        assert mask.getbbox()[2] < mask.width
        headings.append("{" + ",".join(map(str, mask.tobytes())) + "}")
    glyphs, widths = [], []
    for code in range(32,127):
        char = chr(code)
        mask = Image.new("L",(48,48))
        ImageDraw.Draw(mask).text((0,0),char,font=body,fill=255,anchor="la")
        glyphs.append("{"+",".join(map(str,mask.tobytes()))+"}")
        widths.append(str(round(body.getlength(char))))
    (work/"glyphs.h").write_text("#define GLYPH_W 48\n#define GLYPH_H 48\nstatic const unsigned char glyphs[95][2304]={\n"
        +",\n".join(glyphs)+"};\nstatic const unsigned char advance[95]={"+",".join(widths)+"};\n"
        +"static const unsigned char titles[3][420*68]={\n"+",\n".join(headings)+"};\n")
    shutil.copyfile(branding / "icon0.png", title/"sce_sys/icon0.png")
    shutil.copyfile(branding / "pic0.dds", title/"sce_sys/pic0.dds")
