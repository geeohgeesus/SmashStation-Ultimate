#pragma once
#include <stddef.h>

/* The callback consumes the entire chunk or returns zero to stop. */
typedef int (*SmashHttpWriter)(void *target, const void *bytes, size_t length);
typedef struct {
    int status;
    int error;
    const char *step;
    char location[2048];
    size_t received;
} SmashHttpResult;

int smash_http_get(const char *url, size_t limit, SmashHttpWriter write, void *target,
                   SmashHttpResult *result);
/* Archive only. The caller must check the returned length and digest before unpacking. */
int smash_http_download(const char *url, size_t expected, SmashHttpWriter write, void *target,
                        SmashHttpResult *result);
int smash_account_post(const char *path, const char *key, const char *bearer,
                       const char *body, size_t limit, SmashHttpWriter write, void *target,
                       SmashHttpResult *result);
