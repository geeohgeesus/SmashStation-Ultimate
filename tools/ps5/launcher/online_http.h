#pragma once
#include <stddef.h>

/* The callback consumes the entire chunk or returns zero to stop. */
typedef int (*SmashHttpWriter)(void *target, const void *bytes, size_t length);
typedef struct {
    int status;
    int error;
    const char *step;
    char location[4096];
    size_t received;
} SmashHttpResult;

int smash_http_get(const char *url, size_t limit, SmashHttpWriter write, void *target,
                   SmashHttpResult *result);
/* Archive only. The caller must check the returned length and digest before unpacking. */
int smash_http_download(const char *url, size_t expected, SmashHttpWriter write, void *target,
                        SmashHttpResult *result);
/* On the file CDN, validated byte ranges may reach the writer out of order.
 * Writer calls are serialized and all workers finish before this returns. */
typedef int (*SmashHttpOffsetWriter)(void *target, size_t offset, const void *bytes, size_t length);
enum { SMASH_DOWNLOAD_PARTS = 3 };
/* Called only after all workers have joined. Return nonzero to resume the
 * unfinished ranges in this same open, unverified staging file. */
typedef int (*SmashHttpRetry)(size_t received, size_t expected);
int smash_http_can_split(const char *url, size_t expected);
int smash_http_download_parts(const char *url, size_t expected, SmashHttpOffsetWriter write,
                              void *target, SmashHttpResult *result, unsigned *parts, SmashHttpRetry retry);
int smash_account_post(const char *path, const char *key, const char *bearer,
                       const char *body, size_t limit, SmashHttpWriter write, void *target,
                       SmashHttpResult *result);
