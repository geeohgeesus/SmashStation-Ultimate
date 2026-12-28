/* No network. Model a host which delivers the archive and keeps the socket open. */
#include "online_http.h"
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define TIMEOUT ((int)0x80431068u)
static int chunks[4], reads, stored, reject_write;
static char headers[6400];
static size_t header_limit;
static unsigned block_size;
static int header_error;
static void response(int a, int b, int c) {
    chunks[0] = a; chunks[1] = b; chunks[2] = c;
    headers[0] = 0; header_limit = 4096; header_error = 0; block_size = 0;
    reads = stored = reject_write = 0;
}

int sceNetInit(void) { return 0; }
int sceNetPoolCreate(const char *s, int n, int flags) { return 1; }
int sceNetPoolDestroy(int id) { return 0; }
int sceSslInit(size_t n) { return 2; }
int sceSslTerm(int id) { return 0; }
int sceHttpInit(int pool, int ssl, size_t n) { return 3; }
int sceHttpCreateTemplate(int id, const char *ua, int ver, int flags) { return 4; }
int sceHttpDeleteTemplate(int id) { return 0; }
int sceHttpCreateConnectionWithURL(int id, const char *url, int flags) { return 5; }
int sceHttpDeleteConnection(int id) { return 0; }
int sceHttpCreateRequestWithURL(int id, int method, const char *url, uint64_t n) { return 6; }
int sceHttpDeleteRequest(int id) { return 0; }
int sceHttpSetRecvBlockSize(int id, unsigned size) {
    assert(id == 6);
    block_size = size;
    return 0;
}
int sceHttpSetResponseHeaderMaxSize(int id, unsigned limit) {
    assert(id == 6 && limit <= 64 * 1024);
    if (header_error && limit > 8192) return header_error;
    header_limit = limit;
    return 0;
}
int sceHttpSendRequest(int id, const void *p, size_t n) {
    return strlen(headers) <= header_limit ? 0 : -1;
}
int sceHttpAddRequestHeader(int id, const char *name, const char *value, int flags) { return 0; }
int sceHttpGetStatusCode(int id, int *status) { *status = headers[0] ? 302 : 200; return 0; }
int sceHttpGetAllResponseHeaders(int id, char **out, size_t *n) {
    *out = headers; *n = strlen(headers); return 0;
}
int sceHttpSetAutoRedirect(int id, int value) { return 0; }
int sceHttpSetConnectTimeOut(int id, unsigned us) { return 0; }
int sceHttpSetRecvTimeOut(int id, unsigned us) { return 0; }
int sceHttpSetResolveTimeOut(int id, unsigned us) { return 0; }
int sceHttpsEnableOption(int id, unsigned flags) { return 0; }
int sceHttpReadData(int id, void *buf, size_t len) {
    assert(reads < 4);
    int n = chunks[reads++];
    if (n > 0) {
        assert((size_t)n <= len);
        memset(buf, 'x', n);
    }
    return n;
}
static int store(void *ctx, const void *bytes, size_t size) {
    if (reject_write) return 0;
    stored += size;
    return 1;
}

int main(void) {
    const char *url = "https://example.invalid/archive";
    SmashHttpResult r;
    /* Larger than the default header buffer. The redirect is handled by
     * the caller, without treating the redirect body as archive bytes. */
    response(TIMEOUT, 0, 0);
    char target[2600];
    snprintf(target, sizeof target, "https://cdn.example.invalid/%02500d", 1);
    snprintf(headers, sizeof headers, "X-Info: %03200d\r\nLocation: %s\r\n\r\n", 1, target);
    assert(strlen(headers) > header_limit);
    assert(smash_http_download(url, 53248, store, NULL, &r));
    assert(r.status == 302 && !strcmp(r.location, target));
    assert(!reads && !stored && !r.received);
    response(8, TIMEOUT, 0);
    header_error = -19;
    assert(smash_http_download(url, 8, store, NULL, &r));
    assert(header_limit == 8192 && reads == 1);
    response(131072, 65536, TIMEOUT);
    assert(smash_http_download(url, 196608, store, NULL, &r));
    assert(block_size == 65536 && r.received == 196608 && stored == 196608 && reads == 2);
    response(3, 5, TIMEOUT);
    if (!smash_http_download(url, 8, store, NULL, &r)) {
        fprintf(stderr, "%s failed (0x%x) after %zu/8 bytes, %d reads\n",
                r.step, (unsigned)r.error, r.received, reads);
        return 1;
    }
    assert(reads == 2 && stored == 8 && r.received == 8);
    response(3, TIMEOUT, 0);
    assert(!smash_http_download(url, 8, store, NULL, &r));
    assert(r.error == TIMEOUT && r.received == 3 && !strcmp(r.step, "read"));
    response(3, 6, 0);
    assert(!smash_http_download(url, 8, store, NULL, &r));
    assert(stored == 3 && !strcmp(r.step, "response size"));
    response(8, 0, 0);
    reject_write = 1;
    assert(!smash_http_download(url, 8, store, NULL, &r));
    assert(!r.received && !strcmp(r.step, "store response"));
    /* Generic GETs and account POSTs have a ceiling, not a known file size. */
    response(8, 1, 0);
    assert(!smash_http_get(url, 8, store, NULL, &r));
    assert(header_limit == 4096 && !block_size);
    assert(reads == 2 && !strcmp(r.step, "response size"));
    response(8, TIMEOUT, 0);
    assert(!smash_account_post("/rest/v1/rpc/lobby_ticket", "test", NULL,
                               "{}", 8, store, NULL, &r));
    assert(reads == 2 && r.error == TIMEOUT);
    assert(header_limit == 4096);
    return 0;
}
