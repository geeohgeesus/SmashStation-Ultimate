#include "online_http.h"
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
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
                r->error = http = sceHttpInit(pool, ssl, 512 * 1024);
                if (http < 0) sceSslTerm(ssl);
            }
            if (http < 0) sceNetPoolDestroy(pool);
        }
    }
    int ok = http >= 0;
    pthread_mutex_unlock(&init_lock);
    return ok;
}

static void read_location(int request, SmashHttpResult *r) {
    char *headers = NULL;
    size_t size = 0;
    if (sceHttpGetAllResponseHeaders(request, &headers, &size) < 0 || !headers) return;
    for (const char *p = headers, *end = p + size; p < end;) {
        const char *next = memchr(p, '\n', (size_t)(end - p));
        const char *last = next ? next : end;
        if (last - p >= 9 && !strncasecmp(p, "Location:", 9)) {
            p += 9;
            while (p < last && (*p == ' ' || *p == '\t')) ++p;
            while (last > p && (last[-1] == '\r' || last[-1] == ' ' || last[-1] == '\0')) --last;
            size_t n = (size_t)(last - p);
            if (n < sizeof(r->location)) {
                memcpy(r->location, p, n);
                r->location[n] = '\0';
            }
            return;
        }
        if (!next) break;
        p = next + 1;
    }
}

enum BodySize { SIZE_LIMIT, EXACT_ARCHIVE_SIZE };

static int request_url(const char *url, const char *key, const char *bearer, const char *body,
                       size_t limit, enum BodySize mode, SmashHttpWriter write, void *target,
                       SmashHttpResult *r) {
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
    if (r->status >= 300 && r->status < 400) read_location(request, r);
    if (r->status >= 200 && r->status < 300) {
        char buffer[16384];
        for (;;) {
            r->step = "read";
            int n = sceHttpReadData(request, buffer, sizeof(buffer));
            if ((r->error = n) < 0) goto done;
            if (!n) break;
            r->step = "response size";
            if ((size_t)n > limit - r->received) goto done;
            r->step = "store response";
            if (!write(target, buffer, (size_t)n)) goto done;
            r->received += (size_t)n;
            /* GameBanana supplies an exact byte count and checksum. A final
             * read can time out on an open connection after the last byte. */
            if (mode == EXACT_ARCHIVE_SIZE && r->status == 200 && r->received == limit) break;
        }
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
    return request_url(url, NULL, NULL, NULL, limit, SIZE_LIMIT, write, target, r);
}

int smash_http_download(const char *url, size_t expected, SmashHttpWriter write, void *target,
                        SmashHttpResult *r) {
    return request_url(url, NULL, NULL, NULL, expected, EXACT_ARCHIVE_SIZE, write, target, r);
}

int smash_account_post(const char *path, const char *key, const char *bearer,
                       const char *body, size_t limit, SmashHttpWriter write, void *target, SmashHttpResult *r) {
    if (strcmp(path, "/auth/v1/token?grant_type=refresh_token") &&
        strcmp(path, "/rest/v1/rpc/lobby_ticket") && strcmp(path, "/auth/v1/logout")) {
        memset(r, 0, sizeof(*r)); r->step = "account endpoint"; return 0;
    }
    char url[256];
    snprintf(url, sizeof(url), "https://gnufjvqwynxmudpgrded.supabase.co%s", path);
    return request_url(url, key, bearer, body, limit, SIZE_LIMIT, write, target, r);
}
