"""Open Smash's base RomFS in the player's original game-card backup."""
from io import BytesIO
from contextlib import contextmanager
import struct

from launch_io import native, reader
from partition_table import partition_files
from patch_metadata import TITLE


def card_partition(stream, start, size):
    stream.seek(start)
    header = stream.read(16)
    if len(header) != 16 or header[:4] != b"HFS0":
        raise ValueError("Invalid game-card partition header")
    count, strings = struct.unpack_from("<II", header, 4)
    length = count * 64 + strings
    if length > min(16 << 20, size - 16):
        raise ValueError("Game-card partition directory exceeds its bounds")
    table = stream.read(length)
    if len(table) != length:
        raise ValueError("Incomplete game-card partition directory")
    entries = {}
    for name, off, amount in partition_files(BytesIO(header + table), 0, True):
        if not name or name in entries or off + amount > size:
            raise ValueError("Invalid game-card partition entry")
        entries[name] = (start + off, amount)
    return entries


def secure_files(stream):
    size = stream.seek(0, 2)
    stream.seek(0)
    header = stream.read(0x200)
    if len(header) != 0x200 or header[0x100:0x104] != b"HEAD":
        raise ValueError("The selected file is not a game-card image")
    root = struct.unpack_from("<Q", header, 0x130)[0]
    if root < len(header) or root + 16 > size:
        raise ValueError("Invalid game-card root offset")
    partitions = card_partition(stream, root, size - root)
    if "secure" not in partitions:
        raise ValueError("Game card has no secure content partition")
    return card_partition(stream, *partitions["secure"])


def card_filesystem(stream, keys):
    from game_assets import filesystem_header
    from nca import Nca
    files = secure_files(stream)
    # Check the large program first. A card may also include smaller update and control NCAs.
    candidates = sorted(((off, length) for name, (off, length) in files.items()
                         if name.lower().endswith(".nca") and length >= 0xc00),
                        key=lambda pair: pair[1], reverse=True)
    for off, length in candidates:
        try:
            nca = Nca(stream.name, offset=off, stream=stream, prod=keys)
        except SystemExit as error:
            raise ValueError(str(error)) from None
        if nca.content_type != 0 or nca.title_id != TITLE:
            continue
        fs = nca.section(0)
        if (not 0xc00 <= nca.size <= length or fs is None or not 0xc00 <= fs.start < fs.end <= nca.size
                or fs.data_size < 80 or fs.data_off + fs.data_size > fs.end - fs.start):
            raise ValueError("Invalid Smash base program filesystem")
        raw, _ = filesystem_header(fs, fs.data_size)
        metadata = {"entries": len(files), "size": fs.data_size, "header": raw}
        return fs, metadata
    raise ValueError("The selected game card does not contain the Smash base program")


def base_filesystem(stream, keys, update=None):
    from game_assets import resource_archive
    fs, metadata = card_filesystem(stream, keys)
    if update is not None:
        native.progress("Reading the updated game's resource archive")
        metadata["assets"] = resource_archive(fs, update, native, stream)
    return metadata


@contextmanager
def open_card(paths):
    for path in paths:
        if not path.lower().endswith(".xci"):
            continue
        try:
            stream = reader(path)
        except (OSError, ValueError):
            continue
        with stream:
            stream.seek(0x100)
            if stream.read(4) != b"HEAD":
                continue
            stream.seek(0)
            yield stream
            return
    yield None


def open_base(paths, keys, update=None):
    with open_card(paths) as stream:
        if stream is not None:
            return base_filesystem(stream, keys, update)
        return None
