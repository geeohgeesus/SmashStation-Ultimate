"""Exercise the actual native save loop with synthetic file I/O, including ENOSPC."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("cc"), "Linux C compiler required")
class StorageErrors(unittest.TestCase):
    def test_atomic_output_failure_matrix(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as folder:
            exe = Path(folder) / "writer"
            subprocess.run([os.environ.get("CC", "cc"), "-std=c11", "-O2", "-Wall", "-Werror",
                            "-I", str(root/"tools/ps5/launcher"), "-x", "c", "-", "-o", str(exe)],
                           input=WRITER, text=True, check=True)
            subprocess.run([str(exe)], cwd=folder, check=True, timeout=30)


WRITER = r"""
#define _GNU_SOURCE
#include <assert.h>
#include <fcntl.h>
#include <errno.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

enum Mode { OK, FULL, ZERO, SHORT, INTERRUPT, SYNC, CLOSE, RENAME, OPEN, REPEATED };
static enum Mode mode;
static size_t calls;
static char diagnostic[300];
static void opensmash_log(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(diagnostic, sizeof diagnostic, fmt, ap);
    va_end(ap);
}
static int sceKernelOpen(const char *path, int flags, unsigned perms) {
    if (mode == OPEN) return -ENOSPC;
    return open(path, flags, perms);
}
static int64_t sceKernelPwrite(int fd, const void *bytes, size_t n, int64_t pos) {
    assert(n && n <= 1048576);
    ++calls;
    if (mode == FULL) {
        if (pos == 465567744) return (int32_t)(0x80020000u | ENOSPC);
        return n; /* virtual prefix, no need to fill a test volume */
    }
    if (mode == ZERO) return 0;
    if (mode == REPEATED || (mode == INTERRUPT && calls == 1)) return -EINTR;
    if (mode == SHORT && n > 99) n = 99;
    return pwrite(fd, bytes, n, pos);
}
static int sceKernelFsync(int fd) {
    if (mode == SYNC) { errno = ENOSPC; return -1; }
    return fsync(fd);
}
static int sceKernelClose(int fd) {
    int rc = close(fd);
    if (mode == CLOSE) return -ENOSPC;
    errno = EACCES; /* cleanup must not replace the original error */
    return rc;
}
static int publish(const char *a, const char *b) {
    if (mode == RENAME) { errno = EIO; return -1; }
    return rename(a,b);
}
#define rename publish
#include "build_output.h"
#undef rename
int main(void) {
    const char *final = "game.so", *tmp = "game.so.partial";
    char *data = calloc(1, 584695680);
    assert(data);
    for (size_t i=0; i<8192; ++i) data[i]=(char)i;
    for (mode = OK; mode <= REPEATED; mode++) {
        int old = open(final, O_WRONLY|O_CREAT|O_TRUNC, 0600);
        assert(old>=0 && write(old, "old", 3)==3 && !close(old));
        diagnostic[0]=0;
        calls=0;
        int rc = ssu_save_output(final, tmp, data, mode == FULL ? 584695680 : 8192);
        assert(access(tmp, F_OK) && errno == ENOENT);
        char buf[8193];
        int fd = open(final,O_RDONLY);
        int n = read(fd,buf,sizeof buf);
        close(fd);
        if (mode == OK || mode == SHORT || mode == INTERRUPT) {
            assert(!rc && n==8192 && !memcmp(buf,data,n) && !diagnostic[0]);
        } else {
            int expected = mode==REPEATED ? EINTR : (mode==ZERO || mode==RENAME ? EIO : ENOSPC);
            assert(rc==expected && n==3 && !memcmp(buf,"old",3));
            assert(strstr(diagnostic, "errno") && !strstr(diagnostic, final));
            if (mode==FULL) {
                assert(calls==445 && strstr(diagnostic,"465567744 of 584695680"));
                puts(diagnostic);
            }
        }
    }
    free(data);
    return 0;
}
"""
