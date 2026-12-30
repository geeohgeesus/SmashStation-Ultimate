"""Seekable reader for the small, scattered metadata reads in large user backups."""
import re

try:
    import _opensmash_io as native
except ImportError:
    native = None


def dlc_label(path):
    """Keep a DLC title and extension, never its directories or personal tags."""
    leaf = str(path).replace("\\", "/").rsplit("/", 1)[-1]
    # Common dump labels include long bracketed title IDs and versions.
    leaf = re.sub(r"(?i)[\[(](?:[0-9a-f]{16}|v[0-9]+)[\])]", "", leaf)
    leaf = re.sub(r"(?i)(?<![a-f0-9])01006a800016f[0-9a-f]{3}(?![a-f0-9])", "", leaf)
    leaf = re.sub(r" +", " ", leaf).strip(" -_")
    leaf = re.sub(r" +(?=\.[^.]+$)", "", leaf)
    if (not leaf or len(leaf) > 192 or not leaf.isprintable()
            or not re.search(r"\.(?:nsp|nsz|zip|7z)$", leaf, re.I)
            or re.search(r"[@:=?%]|\d+\.\d+\.\d+\.\d+|\d{6}|[0-9a-f]{12,}|(?:[0-9a-f]{2}-){5}[0-9a-f]{2}|"
                         r"\w{32,}|(?:\d[\s().+-]*){9}|(?:^|[\W_])(?:account|psn|onlineid|"
                         r"user(?:name|id)?|addr(?:ess)?|phone|email|password|passwd|token|secret|"
                         r"bearer|cookie|auth|license|api[-_ ]?key)(?:$|[\W_])", leaf, re.I)):
        return "[private package]"
    return leaf


# Shared by both native.log and report. Only complete, known events pass.
# In particular, output from plug-ins, compiler tools and remote services
# cannot be made safe by removing a few known prefixes.
# Literal words and field shapes are intentional. Never accept an arbitrary
# suffix just because a line starts with a known status message.
_EVENTS = re.compile("|".join((
    r"Read \.(?:xci|nsp|nsz|xcz) metadata from a \d+-byte file",
    r"Reading \.(?:xci|nsp|nsz|xcz) metadata failed",
    r"Update check: (?:verified xml|verified embedded|missing|addon|different title|header|unreadable|"
    r"metadata missing|metadata invalid|old|new|keys|program missing|compressed|ambiguous)",
    r"(?:Backup path configuration|Main lookup|App folder enumeration|Base roster setup) failed",
    r"DLC scan: \d+ Smash add-on contents from the selected backup and DLC folder",
    r"Console build (?:verified|incomplete)",
    r"SSU console build and local player images verified",
    r"Reclaimed \d+ temporary (?:link|fighter) files, \d+ bytes",
    r"Reused verified linked image, \d+ bytes",
    r"Console linker received all three game modules and \d+ stock modules",
    r"Console player linked and verified\. Roster count \d+\.",
    r"Player opened the extracted XCI for direct reads",
    r"Player opened data\.arc from the selected backup and update \(\d+ bytes\)",
    r"Player can resolve \d+ native SDK exports by name",
    r"Resource cache (?:could not open|read failed|write failed) \(error \d+\)",
    r"Preparing up to \d+ independent fighter modules in parallel",
    r"Fighter worker unavailable\. Continuing on the setup thread\.",
    r"Wrote \d+ stock module objects and the table for the player link",
    r"Verified local Skyline player and \d+ images",
    r"Skyline plugin \d{1,4}/\d{1,4} (?:built-in|GameBanana \d{1,9}-\d{1,9}|FTP|HDR|local) (?:preparing|reused|ready)",
    r"Verified stage selection",
    r"Original plugin selection verified, \d+ plugins",
    r"Skyline startup failed\. Using the verified local game without mods",
    r"Prepared \d+ registered plugin file requests",
    r"Completed file callbacks for \d+ resources",
    r"Mods: mode (?:regular|hdr|vanilla), \d+ installed, \d+ enabled, \d+ pending removal, plugin recovery (?:on|off)",
    r"Enabled #\d+: (?:GameBanana(?: \d{1,9}-\d{1,9})?|FTP|HDR), \d+ folders, \d+ plugins",
    r"Mod #\d+ skipped resources=\d+ audio=\d+",
    r"Stage resources verified: [0-9]{1,7}",
    r"Stage texture flags corrected: [0-9]{1,7}",
    r"Additional visible roster entries: [0-9]{1,7}",
    r"Mod apply OS error: [0-9]{1,6}",
    r"Announcer clips \d{1,6}, linked \d{1,6}, missing from audio bank \d{1,6}",
    r"Announcer references \d{1,6}, absent tone names \d{1,6}, absent sound labels \d{1,6}",
    r"Announcer index check unavailable",
    r"Announcer (?:calls added \d{1,4}|tables verified 3|merge unavailable)",
    r"Announcer labels already assigned \d{1,6}",
    r"Announcer clips unreadable \d{1,6}, over budget \d{1,6}, invalid \d{1,6}",
    r"Mod overlay (?:written|staged before failure): [0-9]{1,19} bytes",
    r"Mod apply phase (?:index|resources|packing|folders|tables|mapping|verification): [0-9]{1,12} ms",
    r"Mod buffered writes: [0-9]{1,19} bytes in [0-9]{1,12} ms",
    r"Mod audio streams added: [0-9]{1,8}",
    r"Mod packs: [0-9]{1,10} reused \([0-9]{1,19} bytes\), [0-9]{1,10} written \([0-9]{1,19} bytes\)",
    r"Mod manifest (?:ZIP|RAR|7Z|7z|folder|Folder): \d+ files, \d+\.\d{2} s",
    r"Mod selection: \d+\.\d{2} s\. Extracting \d+ files, \d+ bytes",
    r"Mod extraction (?:ZIP|RAR|7Z|7z|folder|Folder): \d+ bytes, \d+\.\d{2} s, \d+\.\d{2} MB/s, (?:serial|pipelined(?: x[1-4])?), \d+\.\d{2} s waiting for writes",
    r"Mod archive verified in \d+\.\d{2} s including redirects and transfer",
    r"Mod removal: (?:complete|pending restart)",
    r"Applied \d+ mod changes together in \d+\.\d{2} s",
    r"FTP import installed|FTP import failed \([a-zA-Z]+Error\)",
    r"(?:Checking|Cancelled|Timed out|Installed|Download failed for|Rejected) GameBanana submission \d{1,9}, file \d{1,9}(?: \([A-Za-z]+Error\)| as costume only)?",
    r"(?:Stock|Mounted) fighter motion directory (?:ready|unavailable \([a-zA-Z]+Error\))",
    r"GameBanana menu label prepared in \d+ languages",
    r"Mod selection cancelled before extraction",
    r"Shadow roster entry pending\. Reopen SSU before using this fighter\.",
    r"Lobby check completed",
    r"Service (?:mods|library|tools|browse|patch|toggle|apply_mods|discard_mods|online|account) failed \([A-Za-z]+Error\)",
)), re.ASCII)


def diagnostic(text):
    if not isinstance(text, str) or not text or len(text) > 640:
        return None
    if _EVENTS.fullmatch(text):
        return text
    if text.startswith("Archive motion "):
        from arc_index import NRO_NAMES
        motion = re.fullmatch(r"Archive motion ([a-z0-9_]{1,16}) c([0-9]{2}|[1-9][0-9]{2}) "
                              r"(ready|missing|invalid-entry|budget|short-read|read-error|invalid-data) "
                              r"bytes=([0-9]{1,6})", text)
        if (motion and (motion[1] in NRO_NAMES or motion[1] in ("ptrainer_low", "custom"))
                and int(motion[2]) <= 255 and int(motion[4]) <= 262144):
            return text
        return None
    if text.startswith("DLC package "):
        return "DLC package " + dlc_label(text[12:])
    archive = re.fullmatch(r"DLC archive (.+): ([0-9]+) packages checked", text)
    if archive:
        return f"DLC archive {dlc_label(archive[1])}: {archive[2]} packages checked"
    failed = "DLC scan interrupted. Keeping the previous list."
    if text == failed:
        return failed
    if text.startswith(failed + " "):
        labels = text[len(failed)+1:].split(": ", 1)
        return failed + " " + ": ".join(map(dlc_label, labels))
    return None


def report(message):
    if native:
        text = diagnostic(message)
        if text:
            native.log(text)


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
