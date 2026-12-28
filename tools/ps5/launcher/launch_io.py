"""Seekable reader for the small, scattered metadata reads in large user backups."""
try:
    import _opensmash_io as native
except ImportError:
    native = None


def report(message):
    if native:
        # Escape undecodable filename bytes only for display. A diagnostic
        # must never hide the original file error or stop the next input.
        text = message.encode("utf-8", "backslashreplace").decode("utf-8")
        native.log(text.replace("\0", r"\x00"))


class ConsoleReader:
    max_read = 64 << 20

    def __init__(self, path):
        self.name = path
        self.size = native.size(path)
        self.position = 0

    def tell(self):
        return self.position

    def seekable(self):
        return True

    def seek(self, offset, whence=0):
        if whence not in (0, 1, 2):
            raise ValueError("Invalid seek origin")
        offsets = (0, self.position, self.size)
        position = offsets[whence] + offset
        if position < 0:
            raise ValueError("Negative file offset")
        self.position = position
        return position

    def read(self, size=-1):
        available = max(0, self.size - self.position)
        size = available if size < 0 else min(size, available)
        if size == 0:
            return b""
        if size > self.max_read:
            parts = []
            while size:
                part = self._read_at(self.position, min(size, self.max_read))
                if not part:
                    break
                parts.append(part)
                self.position += len(part)
                size -= len(part)
            return b"".join(parts)
        data = self._read_at(self.position, size)
        self.position += len(data)
        return data

    def _read_at(self, position, size):
        return native.read(self.name, position, size)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass


def _open_reader(path):
    if native:
        return ConsoleReader(path)
    return open(path, "rb")


def _stock_cache_file(path):
    """Read through to the stock build for missing numbered compiler files only.

    The variant and stock builds use the same full-program compiler and
    chunking rules. Only cached_unit consumes these files. It checks the
    generated source (or ordered link inputs), compiler ID and object hash
    before reuse. Outputs, module receipts and plugin files stay isolated.
    """
    if not isinstance(path, str) or "/full/" not in path:
        return None
    parts = path.rsplit("/", 5)
    if len(parts) != 6:
        return None
    root, player, variant, full, module, filename = parts
    if player != "player" or variant not in ("skyline", "stage-cache") or full != "full":
        return None
    stem, _, extension = filename.rpartition(".")
    if extension not in ("json", "o") or not stem.startswith(("unit-", "part-")):
        return None
    if len(stem) != 9 or not stem[5:].isascii() or not stem[5:].isdigit():
        return None
    from standalone import MODULES, ROOT
    if root != ROOT or module not in MODULES:
        return None
    return f"{root}/full/{module}/{filename}"


def reader(path):
    try:
        return _open_reader(path)
    except FileNotFoundError:
        candidate = _stock_cache_file(path)
        if candidate is None:
            raise
        return _open_reader(candidate)


class ArchivedCardReader(ConsoleReader):
    def __init__(self, path):
        self.name = path
        self.member, self.size = native.open_7z_card(path)
        self.position = 0

    def _read_at(self, position, size):
        return native.read_7z_card(self.member, position, size)

    def __exit__(self, *args):
        self.member = None


def file_digest(path):
    if native:
        return native.file_sha256(path).hex()
    from hashlib import file_digest as digest
    with open(path, "rb") as stream:
        return digest(stream, "sha256").hexdigest()
