"""Make archive-contained game packages available to the PS5 data preparation step."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import zipfile


PACKAGES = (".xci", ".nsp", ".nsz", ".nca")


def seven_zip():
    exe = shutil.which("7zz") or shutil.which("7z")
    if not exe and os.name == "nt":
        for variable in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
            if folder := os.environ.get(variable):
                path = Path(folder) / "7-Zip" / "7z.exe"
                if path.is_file():
                    return str(path)
    return exe


def seven_zip_members(exe, archive):
    listing = subprocess.run([exe, "l", "-slt", "-ba", "-sccUTF-8", "--", str(archive)], check=True,
                             capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL)
    for block in listing.stdout.strip().split("\n\n"):
        fields = dict(line.split(" = ", 1) for line in block.splitlines() if " = " in line)
        name = fields.get("Path", "")
        if name.lower().endswith(PACKAGES) and not fields.get("Attributes", "").startswith("D"):
            yield name, int(fields["Size"]), fields.get("CRC", "")


def expand_archives(folder, cache, exclude_dir=None):
    """Return private cached paths to the packages. Loose inputs are read at their original locations."""
    folder, cache = Path(folder).resolve(), Path(cache).resolve()
    excluded = {cache}
    if exclude_dir is not None:
        excluded.add(Path(exclude_dir).resolve())
    packages = []
    for directory, dirs, names in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not Path(directory, d).is_symlink()
                         and Path(directory, d).resolve() not in excluded)
        for name in sorted(names):
            archive = Path(directory, name)
            if archive.suffix.lower() in (".zip", ".7z") and not archive.is_symlink() and archive.is_file():
                packages.extend(expand_archive(archive, cache))
    return packages


def expand_archive(archive, cache):
    before = archive.stat()
    identity = f"{archive.resolve()}\0{before.st_size}\0{before.st_mtime_ns}"
    dest = cache / hashlib.sha256(os.fsencode(identity)).hexdigest()
    paths = []
    member_names = set()

    def unpack(name, size, crc, write):
        # Choose the cache location here. Member paths cannot address files outside it.
        token = hashlib.sha256(f"{name}\0{size}\0{crc}".encode("utf-8")).hexdigest()
        path = dest / (token + Path(name).suffix.lower())
        # A loose NCA's canonical filename links it to its content metadata.
        leaf = name.replace("\\", "/").rsplit("/", 1)[-1].lower()
        if re.fullmatch(r"[0-9a-f]{32}(?:\.cnmt)?\.nca", leaf):
            path = dest / token / leaf
        if name in member_names:
            raise ValueError(f"Repeated package member in {archive.name}: {name}")
        member_names.add(name)
        paths.append(path)
        if path.is_file() and path.stat().st_size == size:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        out = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
        partial = Path(out.name)
        try:
            with out:
                write(out)
                if out.tell() != size:
                    raise ValueError(f"Incomplete archive member in {archive.name}: {name}")
            after = archive.stat()
            if (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
                raise ValueError(f"{archive.name} changed while it was being read")
            os.replace(partial, path)
        finally:
            partial.unlink(missing_ok=True)

    if archive.suffix.lower() == ".zip":
        with zipfile.ZipFile(archive) as z:
            for member in z.infolist():
                if member.is_dir() or not member.filename.lower().endswith(PACKAGES):
                    continue
                def write_zip(out):
                    with z.open(member) as source:
                        shutil.copyfileobj(source, out, 1024 * 1024)
                unpack(member.filename, member.file_size, member.CRC, write_zip)
    else:
        exe = seven_zip()
        if not exe:
            raise ValueError(f"Opening {archive.name} requires 7-Zip")
        for name, size, crc in seven_zip_members(exe, archive):
            if name.startswith("@") or "\n" in name or "\r" in name:
                raise ValueError(f"Unsupported package member name in {archive.name}")
            def write_7z(out):
                subprocess.run([exe, "x", "-so", "-spd", "--", str(archive), name], check=True,
                               stdin=subprocess.DEVNULL, stdout=out)
            unpack(name, size, crc, write_7z)
    return paths
