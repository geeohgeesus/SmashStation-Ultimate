"""Build the two RAR readers from a pinned libarchive source distribution."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib
import os
import subprocess
import tarfile

VERSION = "3.8.11"
SHA256 = "a3dc0872b1b39da34dc18ef1b944f0f11ffd37425d70ae04be679279f1cf43d2"
NAME = "libarchive-" + VERSION
TAR = NAME + ".tar.xz"
URL = "https://github.com/libarchive/libarchive/releases/download/v" + VERSION + "/" + TAR
UNITS = """acl check_magic crc32 time blake2s_ref blake2sp_ref entry entry_sparse entry_stat
entry_xattr options ppmd7 read read_support_format_rar read_support_format_rar5
string string_sprintf util virtual""".split()


def sources(work):
    import urllib.request
    cache = Path(os.environ.get("SSU_SOURCE_CACHE", str(Path.home()/".cache"/"ssu-sources")))
    src = cache/TAR
    if not src.exists():
        with urllib.request.urlopen(URL, timeout=60) as response:
            data = response.read(8 << 20)
        if hashlib.sha256(data).hexdigest() != SHA256:
            raise ValueError("libarchive source checksum mismatch")
        cache.mkdir(parents=True, exist_ok=True)
        tmp = src.with_suffix("." + str(os.getpid()) + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(src)
    if hashlib.sha256(src.read_bytes()).hexdigest() != SHA256:
        raise ValueError("Check " + str(src) + " against the libarchive release checksum")
    lib = work/"rar-reader"
    lib.mkdir(exist_ok=True)
    with tarfile.open(src) as archive:
        for entry in archive:
            path = Path(entry.name)
            if not entry.isfile():
                continue
            if (entry.name == NAME + "/COPYING" or
                    (path.parent.as_posix() == NAME + "/libarchive" and path.suffix in (".c", ".h"))):
                (lib/path.name).write_bytes(archive.extractfile(entry).read())
    return lib


def readers(work, cc, zlib):
    lib = sources(work)
    # Only memory/stream readers. Do not compile any filesystem extraction,
    # external command, encryption, auto-detection or network helpers.
    config = """ERRNO_H FCNTL_H LIMITS_H STDARG_H STDLIB_H STDIO_H STDINT_H INTTYPES_H
    STRING_H STRINGS_H SYS_STAT_H SYS_TYPES_H TIME_H SYS_TIME_H UNISTD_H
    WCHAR_H WCTYPE_H LOCALE_H MBRTOWC WCRTOMB WCSLEN WCSCPY WCSCHR WCSNCPY
    WMEMCPY MEMMOVE STRCHR STRDUP STRERROR STRNCPY STRRCHR EILSEQ ZLIB_H
    DECL_SIZE_MAX DECL_SSIZE_MAX DECL_UINT32_MAX DECL_INT32_MAX DECL_INT32_MIN
    DECL_UINT64_MAX DECL_INT64_MAX DECL_INT64_MIN DECL_UINTMAX_MAX
    DECL_INTMAX_MAX DECL_INTMAX_MIN""".split()
    (lib/"config.h").write_text("".join("#define HAVE_" + item + " 1\n" for item in config)
                               + "#define SIZEOF_INT 4\n#define SIZEOF_LONG 8\n#define SIZEOF_WCHAR_T 4\n")
    def build(unit):
        obj = work/("rar-" + unit + ".o")
        subprocess.run([*cc, "-std=gnu11", "-O2", "-ffunction-sections", "-fdata-sections",
                        "-DHAVE_CONFIG_H=1", "-D__LIBARCHIVE_BUILD", "-DZ_PREFIX",
                        "-I", zlib, "-I", lib, "-c", lib/("archive_" + unit + ".c"), "-o", obj],
                       check=True)
        return obj
    with ThreadPoolExecutor(max_workers=4) as pool:
        objects = list(pool.map(build, UNITS))
    return lib, objects


def write_notices(lib, target):
    """Keep the copyright notices for the compiled readers and their headers."""
    import re
    pending = ["archive_" + unit + ".c" for unit in UNITS]
    seen, blocks = set(), {}
    while pending:
        name = pending.pop()
        if name in seen or name == "config.h" or not (lib/name).is_file():
            continue
        seen.add(name)
        text = (lib/name).read_text(encoding="utf-8")
        pending.extend(re.findall(r'^\s*#\s*include\s*"([\w.-]+)"', text, re.M))
        for comment in re.findall(r'/\*.*?\*/', text, re.S):
            if re.search(r'(?i)copyright|public domain|SPDX-License-Identifier', comment):
                blocks.setdefault(comment, set()).add(name)
    report = [(lib/"COPYING").read_text(encoding="utf-8")]
    for comment, names in sorted(blocks.items(), key=lambda b: sorted(b[1])):
        report.append(", ".join(sorted(names)) + "\n" + comment)
    target.write_text("\n\n".join(report) + "\n", encoding="utf-8")
