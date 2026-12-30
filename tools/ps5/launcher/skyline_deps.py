"""Get support files from the authors only when installing an opted-in plugin."""
import os
from urllib.parse import urljoin, urlsplit

# Exact network payload size and SHA-256. Check before opening either ZIP.
# The compiler additionally checks every final module, including the CSK port.
DIR = "atmosphere/contents/01006A800016E000/romfs/skyline/plugins/"
DOWNLOADS = {
    "nro_hook": ("https://github.com/ultimate-research/nro-hook-plugin/releases/download/v0.4.0/libnro_hook.nro",
                 53248, None, None),
    "smashline": ("https://github.com/HDR-Development/smashline/releases/download/v2.0.1/libsmashline_plugin.nro",
                  364544, None, None),
    "one_slot_eff": ("https://gamebanana.com/dl/1806494", 139672,
                     "2116f2c20070ea2050bf220717526927ed82786fad801c66a790e4d65729f9be",
                     "one_slot_eff_13-0-5/" + DIR),
    "the_csk_collection": ("https://gamebanana.com/dl/1884395", 3639402,
                           "4174d501b8ff3682f6219e6d4d675e8d2c3e5e364eb7aaf9fab147642624e468", DIR),
}


def location(library, root="/app0"):
    cache = os.path.join(library, "skyline", "plugins")
    # Previously staged plugins are still checked in verified_sources.
    return cache if os.path.isdir(cache) else os.path.join(root, "skyline", "plugins")


def _download(name, url, size, expected, path, native):
    gamebanana = urlsplit(url).hostname == "gamebanana.com"
    for _ in range(6):
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        trusted = (host == "gamebanana.com" or host.endswith(".gamebanana.com")) if gamebanana else (
            host in ("github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"))
        if (not trusted or parsed.scheme != "https" or parsed.port not in (None, 443)
                or "@" in parsed.netloc or "\\" in url or any(ord(c) < 32 for c in url)):
            raise ValueError("Unexpected plugin download destination")
        status, redirect, received, _ = native.download(url, path, size)
        if status in (301, 302, 303, 307, 308) and redirect:
            url = urljoin(url, redirect)
            continue
        if status != 200 or received != size:
            raise OSError("Incomplete support file download")
        if native.file_sha256(path).hex() != expected:
            raise ValueError("Support file verification failed for " + name)
        break
    else:
        raise ValueError("Too many plugin redirects")


def optional_plugin(target, path):
    """Fetch a pinned author release only on explicit request."""
    import _opensmash_io as native
    from mod_requirements import OPTIONAL
    selected = OPTIONAL[target]
    _download(selected.title, selected.url, selected.size, selected.checksum, path, native)


def _fetch(name, filename, digest, path, native):
    import zipfile
    url, size, expected, prefix = DOWNLOADS[name]
    _download(name, url, size, expected or digest, path, native)
    if prefix:
        with zipfile.ZipFile(path) as archive:
            data = archive.read(prefix + filename)
    else:
        with open(path, "rb") as stream:
            data = stream.read(size + 1)
    if name == "the_csk_collection":
        from port_plugin import port
        # Same 13.0.5 map as tools/ports/the_csk_collection-6.0.1.txt.
        data, _, missing = port(data, {0x17939ec: 0x179390c})
        if missing:
            raise ValueError("Unexpected CSK version")
    if native.sha256(data).hex() != digest:
        raise ValueError("Unexpected plugin version for " + name)
    return data


def available(library, names):
    import _opensmash_io as native
    from skyline_build import RELEASES
    ready = set()
    folder = location(library)
    for name in names:
        filename, digest = RELEASES[name]
        path = os.path.join(folder, filename)
        try:
            if os.path.isfile(path) and native.file_sha256(path).hex() == digest:
                ready.add(name)
        except OSError:
            pass
    return ready


def ensure(library, progress=None, *, only=None):
    import _opensmash_io as native
    from skyline_build import RELEASES
    from startup_build import write_atomic
    cache = os.path.join(library, "skyline", "plugins")
    os.makedirs(cache, exist_ok=True)
    for name in (RELEASES if only is None else (only,)):
        filename, digest = RELEASES[name]
        final = os.path.join(cache, filename)
        if os.path.isfile(final) and native.file_sha256(final).hex() == digest:
            continue
        if progress:
            progress("Downloading support file " + name)
        tmp = final + ".download"
        try:
            data = _fetch(name, filename, digest, tmp, native)
            write_atomic(final, data)
        except InterruptedError:
            raise
        except OSError as exc:
            native.log("Could not retrieve support file " + name)
            raise ValueError("Could not download support file " + name + ".") from exc
        finally:
            try:
                os.remove(tmp)
            except FileNotFoundError:
                pass
