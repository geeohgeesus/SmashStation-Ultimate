"""Seekable reader for the small, scattered metadata reads in large user backups."""
try:
    import _opensmash_io as native
except ImportError:
    native = None


def report(message):
    if native:
        native.log(message)


class ConsoleReader:
    max_read = 64 << 20

    def __init__(self, path):
        self.name = path
        self.size = native.size(path)
        self.position = 0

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


def reader(path):
    if native:
        return ConsoleReader(path)
    return open(path, "rb")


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
