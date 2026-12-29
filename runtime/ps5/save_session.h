#pragma once
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <sys/file.h>
#include <unistd.h>

/* The journal's .lock protects a single commit. This separate lock covers
 * the whole mount and the OS drops it even on an abrupt process exit. Never
 * unlink the lock file: another instance could still be holding its inode. */
static inline int ps5_save_session(const char *root) {
    char path[1024];
    int len = snprintf(path, sizeof path, "%s.session", root);
    if (len < 0 || (size_t)len >= sizeof path) { errno = ENAMETOOLONG; return -1; }
    int fd = open(path, O_RDWR | O_CREAT | O_CLOEXEC, 0644);
    if (fd < 0) return -1;
    while (flock(fd, LOCK_EX | LOCK_NB)) {
        if (errno == EINTR) continue;
        int error = errno;
        close(fd);
        errno = error;
        return -1;
    }
    return fd;
}
