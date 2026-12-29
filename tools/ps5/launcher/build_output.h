/* One setup thread owns each scratch name. Use the same positional I/O
 * as the resource cache. Save the first error before close or cleanup. */
#ifndef SSU_BUILD_OUTPUT_H
#define SSU_BUILD_OUTPUT_H

static int ssu_output_error(int64_t rc) {
    if (((uint32_t)rc >> 16) == 0x8002u) return (int)((uint32_t)rc & 0xffffu);
    if (rc < -1 && rc >= -255) return (int)-rc;
    return errno ? errno : EIO;
}

static int ssu_save_output(const char *path, const char *tmp, const void *bytes, size_t size) {
    const char *stage = "open";
    const char *name = strrchr(path, '/');
    name = name ? name + 1 : path;
    /* Sync finished modules and their receipts, not thousands of reusable
     * unit cache entries. A failed sync cannot publish a new receipt. */
    int sync_file = !strncmp(name, "main.", 5) || !strncmp(name, "subsdk0.", 8) ||
                    !strncmp(name, "sdk.", 4) || !strcmp(name, "game.so") ||
                    !strcmp(name, "ssu-build.json") || !strcmp(name, "plugins-build.json");
    size_t done = 0;
    errno = 0;
    int fd = sceKernelOpen(tmp, O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW, 0600);
    int saved = fd < 0 ? ssu_output_error(fd) : 0;
    if (fd >= 0) {
        stage = "write";
        unsigned retries = 0;
        while (done < size) {
            size_t count = size - done;
            if (count > 1048576) count = 1048576;
            errno = 0;
            int64_t n = sceKernelPwrite(fd, (const char *)bytes + done, count, (int64_t)done);
            if (n < 0) {
                int code = ssu_output_error(n);
                if (code == EINTR && retries++ < 8) continue;
                saved = code;
                break;
            }
            if (!n || (uint64_t)n > count) { saved = EIO; break; }
            done += (size_t)n;
            retries = 0;
        }
        if (!saved && sync_file) {
            int rc = sceKernelFsync(fd);
            if (rc < 0) { saved = ssu_output_error(rc); stage = "sync"; }
        }
        int rc = sceKernelClose(fd);
        if (!saved && rc < 0) { saved = ssu_output_error(rc); stage = "close"; }
        if (!saved && rename(tmp, path) != 0) {
            saved = errno ? errno : EIO;
            stage = "rename";
        }
        /* Return the reserved space before logging, especially on ENOSPC. */
        if (saved && unlink(tmp) && errno != ENOENT)
            opensmash_log("Build scratch cleanup failed (errno %d)", errno);
    }
    if (saved)
        opensmash_log("Build output %s failed (errno %d, %zu of %zu bytes)", stage, saved, done, size);
    return saved;
}
#endif
