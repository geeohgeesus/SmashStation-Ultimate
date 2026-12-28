#include "online_http.h"
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>

int sceNetInit(void);
int sceNetPoolCreate(const char *, int, int);
int sceNetPoolDestroy(int);
int sceSslInit(size_t);
int sceSslTerm(int);
int sceHttpInit(int, int, size_t);
int sceHttpCreateTemplate(int, const char *, int, int);
int sceHttpDeleteTemplate(int);
int sceHttpCreateConnectionWithURL(int, const char *, int);
int sceHttpDeleteConnection(int);
int sceHttpCreateRequestWithURL(int, int, const char *, uint64_t);
int sceHttpDeleteRequest(int);
int sceHttpSendRequest(int, const void *, size_t);
int sceHttpAddRequestHeader(int, const char *, const char *, int);
int sceHttpGetStatusCode(int, int *);
int sceHttpGetAllResponseHeaders(int, char **, size_t *);
int sceHttpSetResponseHeaderMaxSize(int, unsigned);
int sceHttpSetRecvBlockSize(int, unsigned);
int sceHttpReadData(int, void *, size_t);
int sceHttpSetAutoRedirect(int, int);
int sceHttpSetConnectTimeOut(int, unsigned);
int sceHttpSetRecvTimeOut(int, unsigned);
int sceHttpSetResolveTimeOut(int, unsigned);
int sceHttpsEnableOption(int, unsigned);

static pthread_mutex_t init_lock = PTHREAD_MUTEX_INITIALIZER;
static int http = -1;

static int ready(SmashHttpResult *r) {
    pthread_mutex_lock(&init_lock);
    if (http < 0) {
        sceNetInit();
        r->step = "network pool";
        int pool = sceNetPoolCreate("OpenSmash Online", 512 * 1024, 0);
        r->error = pool;
        if (pool >= 0) {
            r->step = "TLS initialization";
            int ssl = sceSslInit(1024 * 1024);
            r->error = ssl;
            if (ssl >= 0) {
                r->step = "HTTP initialization";
                r->error = http = sceHttpInit(pool, ssl, 1024 * 1024);
                if (http < 0) sceSslTerm(ssl);
            }
            if (http < 0) sceNetPoolDestroy(pool);
        }
    }
    int ok = http >= 0;
    pthread_mutex_unlock(&init_lock);
    return ok;
}

static int response_header(int request, const char *name, char *out, size_t cap) {
    size_t key = strlen(name);
    char *headers = NULL;
    size_t size = 0;
    if (sceHttpGetAllResponseHeaders(request, &headers, &size) < 0 || !headers) return 0;
    for (const char *p = headers, *end = p + size; p < end;) {
        const char *next = memchr(p, '\n', (size_t)(end - p));
        const char *last = next ? next : end;
        if ((size_t)(last - p) >= key && !strncasecmp(p, name, key)) {
            p += key;
            while (p < last && (*p == ' ' || *p == '\t')) ++p;
            while (last > p && (last[-1] == '\r' || last[-1] == ' ' || last[-1] == '\0')) --last;
            size_t n = (size_t)(last - p);
            if (n >= cap || memchr(p, 0, n)) return 0;
            memcpy(out, p, n);
            out[n] = '\0';
            return 1;
        }
        if (!next) break;
        p = next + 1;
    }
    return 0;
}

enum BodySize { SIZE_LIMIT, EXACT_ARCHIVE_SIZE };
enum { ARCHIVE_BLOCK = 64 * 1024, ARCHIVE_READ = 128 * 1024 };
typedef struct { size_t first, end, total; } ByteRange; /* end exclusive */

static int request_url(const char *url, const char *key, const char *bearer, const char *body,
                       size_t limit, enum BodySize mode, SmashHttpWriter write, void *target,
                       SmashHttpResult *r, const ByteRange *part) {
    memset(r, 0, sizeof(*r));
    if (!ready(r)) return 0;
    int connection = -1, request = -1, ok = 0;
    r->step = "HTTP template";
    int tpl = sceHttpCreateTemplate(http, "OpenSmash-PS5/0.6", 2, 0);
    if ((r->error = tpl) < 0) return 0;
    /* The system keeps its normal certificate and hostname verification. */
    if (!strncmp(url, "https://", 8)) {
        r->step = "TLS server name";
        /* Verify the peer, hostname, dates and trusted CA, and send SNI. */
        if ((r->error = sceHttpsEnableOption(tpl, 0x01|0x04|0x08|0x10|0x20|0x80)) < 0) goto done;
    }
    r->step = "redirect policy";
    if ((r->error = sceHttpSetAutoRedirect(tpl, 0)) < 0) goto done;
    sceHttpSetResolveTimeOut(tpl, 4000000);
    sceHttpSetConnectTimeOut(tpl, 7000000);
    sceHttpSetRecvTimeOut(tpl, mode == EXACT_ARCHIVE_SIZE ? 30000000 : 12000000);
    r->step = "connection";
    connection = sceHttpCreateConnectionWithURL(tpl, url, 0);
    if ((r->error = connection) < 0) goto done;
    r->step = "request";
    size_t length = body ? strlen(body) : 0;
    request = sceHttpCreateRequestWithURL(connection, body ? 1 : 0, url, length);
    if ((r->error = request) < 0) goto done;
    /* Release downloads can start with a redirect whose headers alone
     * exceed 5 KiB. The archive size only bounds the response body. */
    if (mode == EXACT_ARCHIVE_SIZE) {
        r->step = "download header limit";
        if (sceHttpSetResponseHeaderMaxSize(request, 32 * 1024u) < 0)
            (void)sceHttpSetResponseHeaderMaxSize(request, 8 * 1024u);
        /* The receive block is a hint. Preserve the system default if this
         * firmware cannot allocate a larger block. Small catalog requests
         * and sign-in keep their existing buffer sizes. */
        if (limit >= ARCHIVE_BLOCK)
            (void)sceHttpSetRecvBlockSize(request, ARCHIVE_BLOCK);
    }
    if (part) {
        char range[80];
        snprintf(range, sizeof range, "bytes=%zu-%zu", part->first, part->end - 1);
        r->step = "range request";
        if ((r->error = sceHttpAddRequestHeader(request, "Range", range, 0)) < 0) goto done;
    }
    if (body) {
        r->step = "request headers";
        if ((r->error = sceHttpAddRequestHeader(request, "Content-Type", "application/json", 0)) < 0 ||
            (r->error = sceHttpAddRequestHeader(request, "apikey", key, 0)) < 0) goto done;
        if (bearer && *bearer) {
            char auth[8192];
            if (strlen(bearer) + 8 > sizeof(auth) || strpbrk(bearer, "\r\n")) goto done;
            snprintf(auth, sizeof(auth), "Bearer %s", bearer);
            if ((r->error = sceHttpAddRequestHeader(request, "Authorization", auth, 0)) < 0) goto done;
        }
    }
    r->step = "send";
    if ((r->error = sceHttpSendRequest(request, body, length)) < 0) goto done;
    r->step = "response status";
    if ((r->error = sceHttpGetStatusCode(request, &r->status)) < 0) goto done;
    if (r->status >= 300 && r->status < 400)
        response_header(request, "Location:", r->location, sizeof r->location);
    if (part && r->status == 206) {
        char wanted[96], got[96];
        snprintf(wanted, sizeof wanted, "bytes %zu-%zu/%zu", part->first, part->end - 1, part->total);
        r->step = "response range";
        if (!response_header(request, "Content-Range:", got, sizeof got) || strcasecmp(got, wanted)) goto done;
    } else if (part && !part->first && r->status == 200) {
        /* The host ignored Range. Keep this connection and consume it once. */
        limit = part->total;
    } else if (part && part->first) {
        r->step = "range status";
        goto done;
    }
    if (r->status >= 200 && r->status < 300) {
        char small[16384];
        char *large = mode == EXACT_ARCHIVE_SIZE && limit >= ARCHIVE_BLOCK ? malloc(ARCHIVE_READ) : NULL;
        char *buffer = large ? large : small;
        size_t capacity = large ? ARCHIVE_READ : sizeof small;
        int complete = 0;
        for (;;) {
            r->step = "read";
            int n = sceHttpReadData(request, buffer, capacity);
            if ((r->error = n) < 0) break;
            if (!n) { complete = 1; break; }
            r->step = "response size";
            if ((size_t)n > limit - r->received) break;
            r->step = "store response";
            if (!write(target, buffer, (size_t)n)) break;
            r->received += (size_t)n;
            /* GameBanana supplies an exact byte count and checksum. A final
             * read can time out on an open connection after the last byte. */
            if (mode == EXACT_ARCHIVE_SIZE && (r->status == 200 || (part && r->status == 206)) && r->received == limit) {
                complete = 1;
                break;
            }
        }
        free(large);
        if (!complete) goto done;
    }
    ok = 1;
    r->error = 0;
    r->step = "complete";
done:
    if (request >= 0) sceHttpDeleteRequest(request);
    if (connection >= 0) sceHttpDeleteConnection(connection);
    sceHttpDeleteTemplate(tpl);
    return ok;
}

int smash_http_get(const char *url, size_t limit, SmashHttpWriter write, void *target, SmashHttpResult *r) {
    return request_url(url, NULL, NULL, NULL, limit, SIZE_LIMIT, write, target, r, NULL);
}

int smash_http_download(const char *url, size_t expected, SmashHttpWriter write, void *target,
                        SmashHttpResult *r) {
    return request_url(url, NULL, NULL, NULL, expected, EXACT_ARCHIVE_SIZE, write, target, r, NULL);
}

int smash_http_can_split(const char *url, size_t expected) {
    static const char prefix[] = "https://filecache";
    if (expected < 8u * 1024 * 1024 || expected > 0x7fffffffu ||
        strncasecmp(url, prefix, sizeof prefix - 1)) return 0;
    const char *number = url + sizeof prefix - 1;
    size_t n = strspn(number, "0123456789");
    return n && !strncasecmp(number + n, ".gamebanana.com/", sizeof ".gamebanana.com/" - 1);
}

enum { PARTS = SMASH_DOWNLOAD_PARTS };
typedef struct Transfer Transfer;
typedef struct {
    Transfer *transfer;
    ByteRange range;
    SmashHttpResult result;
    pthread_t thread;
    int launched, ok, resumable;
} Part;
struct Transfer {
    const char *url;
    SmashHttpOffsetWriter write;
    void *target;
    pthread_mutex_t lock;
    int split, cancelled;
    Part part[PARTS];
};

static void *read_part(void *arg);

static int write_part(void *arg, const void *bytes, size_t count) {
    Part *p = arg;
    Transfer *t = p->transfer;
    pthread_mutex_lock(&t->lock);
    int ok = !t->cancelled && t->write(t->target, p->range.first + p->result.received, bytes, count);
    if (!ok) t->cancelled = 1;
    pthread_mutex_unlock(&t->lock);
    /* Only start more connections once the first server reply confirms the
     * exact range and total, and the first write succeeded. No extra probe. */
    if (ok && p == t->part && p->result.status == 206 && !t->split) {
        t->split = 1;
        for (int i = 1; i < PARTS; ++i) {
            Part *next = &t->part[i];
            next->launched = !pthread_create(&next->thread, NULL, read_part, next);
        }
    }
    return ok;
}

static void *read_part(void *arg) {
    Part *p = arg;
    ByteRange original = p->range;
    size_t prior = p->result.received, last = original.end;
    const size_t chunk = 8u * 1024 * 1024;
    p->resumable = 0;
    p->range.first += prior;
    if (prior && last - p->range.first > chunk) p->range.end = p->range.first + chunk;
    int retries = 0;
    for (;;) {
        size_t wanted = p->range.end - p->range.first;
        SmashHttpResult *r = &p->result;
        p->ok = request_url(p->transfer->url, NULL, NULL, NULL, wanted, EXACT_ARCHIVE_SIZE,
                            write_part, p, r, &p->range);
        if (r->status != 206) {
            if (!p->ok && !r->status && (unsigned)r->error == 0x80431068u) p->resumable = 1;
            break;
        }
        if (p->ok && r->received == wanted) {
            if (p->range.end == last) break;
        } else {
            /* On a short read continue at the first missing byte. Limit
             * subsequent requests on this lane to 8 MiB. A bad range, a
             * cancel, or a failed disk write is never a retryable read. */
            int interrupted = p->ok || !strcmp(r->step, "read");
            if (p->ok) r->step = "short range";
            p->ok = 0;
            if (!interrupted || r->received >= wanted) break;
            if (!r->received || retries++ >= 2) {
                p->resumable = 1;
                break;
            }
        }
        prior += r->received;
        p->range.first += r->received;
        p->range.end = last - p->range.first > chunk ? p->range.first + chunk : last;
        pthread_mutex_lock(&p->transfer->lock);
        int cancelled = p->transfer->cancelled;
        pthread_mutex_unlock(&p->transfer->lock);
        if (cancelled) {
            r->step = "download cancelled";
            r->received = 0;
            p->ok = 0;
            break;
        }
    }
    p->result.received += prior;
    p->range = original;
    return NULL;
}

int smash_http_download_parts(const char *url, size_t expected, SmashHttpOffsetWriter write,
                              void *target, SmashHttpResult *r, unsigned *parts, SmashHttpRetry retry) {
    Transfer t = {.url = url, .write = write, .target = target};
    *parts = 1;
    if (!smash_http_can_split(url, expected) || pthread_mutex_init(&t.lock, NULL)) {
        memset(r, 0, sizeof *r);
        r->step = "prepare file ranges";
        return 0;
    }
    for (size_t i = 0; i < PARTS; ++i) {
        t.part[i].transfer = &t;
        t.part[i].range = (ByteRange){i * expected / PARTS, (i + 1) * expected / PARTS, expected};
    }
    read_part(t.part);
    if (t.split) {
        *parts = PARTS;
        for (int i = 1; i < PARTS; ++i) {
            Part *p = &t.part[i];
            if (p->launched) pthread_join(p->thread, NULL);
            else if (t.part[0].ok) read_part(p);
        }
    }
    *r = t.part[0].result;
    int ok = t.part[0].ok;
    /* An ignored Range or a redirect never enters the resume path. */
    while (t.split) {
        size_t received = 0;
        int resumable = !t.cancelled;
        ok = 1;
        for (int i = 0; i < PARTS; ++i) {
            Part *p = &t.part[i];
            received += p->result.received;
            if (!p->ok) {
                if (ok) *r = p->result;
                ok = 0;
                if (!p->resumable) resumable = 0;
            }
        }
        r->received = received;
        if (ok) {
            if (received != expected) { r->step = "assembled size"; ok = 0; }
            else { r->status = 200; r->step = "complete"; r->error = 0; }
            break;
        }
        if (!resumable || !retry || !received || !retry(received, expected)) break;
        /* No workers are running while the user decides. Finish only missing
         * parts, serially, so a struggling server has one connection to serve. */
        for (int i = 0; i < PARTS && !t.cancelled; ++i)
            if (!t.part[i].ok) read_part(&t.part[i]);
    }
    pthread_mutex_destroy(&t.lock);
    return ok;
}

int smash_account_post(const char *path, const char *key, const char *bearer,
                       const char *body, size_t limit, SmashHttpWriter write, void *target, SmashHttpResult *r) {
    if (strcmp(path, "/auth/v1/token?grant_type=refresh_token") &&
        strcmp(path, "/rest/v1/rpc/lobby_ticket") && strcmp(path, "/auth/v1/logout")) {
        memset(r, 0, sizeof(*r)); r->step = "account endpoint"; return 0;
    }
    char url[256];
    snprintf(url, sizeof(url), "https://gnufjvqwynxmudpgrded.supabase.co%s", path);
    return request_url(url, key, bearer, body, limit, SIZE_LIMIT, write, target, r, NULL);
}
