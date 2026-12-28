/* Synthetic server. The test driver inserts SSU's real file writer and verifier. */
#include "online_http.h"
#include <assert.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <stdatomic.h>
#include <unistd.h>
#include <stdlib.h>
#include <time.h>
enum { NORMAL, IGNORED, WRONG, TRUNCATE, INTERRUPT, REFUSE, CANCEL, REDIRECT, SHORT, STALLED_8M, STALLED_LARGE };
enum { SMALL = 8 * 1024 * 1024 + 17, LIVE_SIZE = 125418133, CUTOFF = 8388608 };
/* Two observed cutoffs on successive 1.0.8 attempts, then another interruption
 * to exercise the interactive resume path. Only synthetic data is used. */
enum { LARGE_SIZE = 1292302852, STOP1 = 29360128, STOP2 = 45400064, STOP3 = 51000000 };
static int prompts;
static size_t total = SMALL;
static const char *url = "https://filecache13.gamebanana.com/test";
static int mode;
static _Thread_local size_t cursor, first, end;
static atomic_int calls, active, overlap;
static atomic_size_t delivered;
static int cancel;
static unsigned char source(size_t pos) { return (pos * 47 + (pos >> 12)) & 255; }
int sceNetInit(void) { return 0; }
int sceNetPoolCreate(const char *s, int n, int flags) { return 1; }
int sceNetPoolDestroy(int id) { return 0; }
int sceSslInit(size_t n) { return 2; }
int sceSslTerm(int id) { return 0; }
int sceHttpInit(int pool, int ssl, size_t n) { return 3; }
int sceHttpCreateTemplate(int id, const char *ua, int ver, int flags) { return 4; }
int sceHttpDeleteTemplate(int id) { return 0; }
int sceHttpCreateConnectionWithURL(int id, const char *s, int flags) {
    assert(!strcmp(s,url)); return 5;
}
int sceHttpDeleteConnection(int id) { return 0; }
int sceHttpCreateRequestWithURL(int id, int method, const char *s, uint64_t n) {
    cursor = first = end = 0; return 6;
}
int sceHttpDeleteRequest(int id) { --active; return 0; }
int sceHttpSetResponseHeaderMaxSize(int id, unsigned n) { return 0; }
int sceHttpSetRecvBlockSize(int id, unsigned n) { return 0; }
int sceHttpSetAutoRedirect(int id, int v) { assert(!v); return 0; }
int sceHttpSetConnectTimeOut(int id, unsigned us) { return 0; }
int sceHttpSetRecvTimeOut(int id, unsigned us) { return 0; }
int sceHttpSetResolveTimeOut(int id, unsigned us) { return 0; }
int sceHttpsEnableOption(int id, unsigned flags) { return 0; }
int sceHttpAddRequestHeader(int id, const char *name, const char *value, int flags) {
    assert(!strcmp(name, "Range") && sscanf(value, "bytes=%zu-%zu", &first, &end)==2);
    ++end; cursor = first; assert(end > first && end <= total);
    return 0;
}
int sceHttpSendRequest(int id, const void *p, size_t n) {
    ++calls;
    if (++active > 1) overlap = 1;
    assert(first < end);
    return 0;
}
int sceHttpGetStatusCode(int id, int *status) {
    *status = 206;
    if (mode == IGNORED) { *status = 200; end = total; }
    if (mode == REDIRECT) *status = 302;
    if (mode == REFUSE && first) *status = 429;
    return 0;
}
int sceHttpGetAllResponseHeaders(int id, char **headers, size_t *n) {
    static _Thread_local char text[160];
    *headers = text;
    if (mode == REDIRECT)
        *n = snprintf(text,sizeof text,"Location: https://gamebanana.com/test\r\n");
    else *n = snprintf(text,sizeof text,"HTTP/1.1 206 Partial Content\r\ncOnTenT-RAnge: bytes %zu-%zu/%zu\r\n",
                       first+(mode==WRONG),end-1,total);
    return 0;
}
int sceHttpReadData(int id, void *data, size_t len) {
    if (cursor >= end) return 0;
    if ((mode == TRUNCATE || mode == INTERRUPT) && first == total / 3 && cursor > first)
        return mode == TRUNCATE ? 0 : -1;
    if (mode == STALLED_8M && cursor == first + CUTOFF) return (int)0x80431068u;
    if (mode == SHORT && cursor > first) return 0;
    if (!first && cursor && (mode != STALLED_LARGE || cursor < 100000)) usleep(800);
    size_t count = len < end-cursor ? len : end-cursor;
    if (mode == STALLED_LARGE && first < STOP3) {
        size_t stop = first < STOP1 ? STOP1 : first < STOP2 ? STOP2 : STOP3;
        if (cursor == stop) return (int)0x80431068u;
        if (count > stop-cursor) count = stop-cursor;
    }
    if (count > 61727) count = 61727;
    if (mode == STALLED_8M && count > CUTOFF-(cursor-first)) count = CUTOFF-(cursor-first);
    for (size_t i=0; i<count; i++) ((unsigned char *)data)[i]=source(cursor+i);
    delivered += count;
    cursor += count;
    return (int)count;
}

/* The hash stub checks every byte as the real file writer re-reads it. */
typedef size_t Hacl_Hash_MD5_state_t;
static void Hacl_Hash_MD5_update(size_t *at, uint8_t *bytes, uint32_t size) {
    for (uint32_t i=0; i<size; ++i) assert(bytes[i]==source((*at)++));
}
static uint64_t sceKernelGetProcessTime(void) {
    struct timespec now; clock_gettime(CLOCK_MONOTONIC, &now);
    return now.tv_sec*1000000ull+now.tv_nsec/1000;
}
#define OPENSMASH_GAME_PLAYER 1
static int ps5_mod_download_cancelled(void) { return cancel; }
static void ps5_mod_progress(size_t n, size_t total) {
    assert(n<=total); if (mode==CANCEL && n) cancel = 1;
}
#include "range_writer.inc"

static int retry(size_t received, size_t size) {
    assert(!active && received == delivered && size == total && !prompts++);
    if (mode == SHORT) return 0;
    assert(mode == STALLED_LARGE && received == STOP3 + total - total/3);
    return 1;
}

int main(void) {
    /* Reproduce the 222 MB transfer with all three connections interleaved. */
    size_t bytes = 222168167, checked_bytes = 0;
    Download trial = {.file=tmpfile(), .hash=&checked_bytes, .limit=bytes, .ranges=1,
                      .buffers=malloc(SMASH_DOWNLOAD_PARTS * RANGE_BUFFER)};
    assert(trial.file && trial.buffers);
    static uint8_t block[128 * 1024];
    for (size_t n=0; n <= bytes/SMASH_DOWNLOAD_PARTS; n+=sizeof block) {
        for (size_t i=0; i < SMASH_DOWNLOAD_PARTS; ++i) {
            size_t at = bytes*i/SMASH_DOWNLOAD_PARTS + n;
            size_t stop = bytes*(i+1)/SMASH_DOWNLOAD_PARTS;
            if (at >= stop) continue;
            size_t len = stop-at < sizeof block ? stop-at : sizeof block;
            for (size_t b=0; b<len; ++b) block[b] = source(at+b);
            assert(save_at(&trial,at,block,len));
        }
    }
    assert(verify_assembled(&trial) && checked_bytes == bytes && trial.writes < 112);
    printf("Range replay: %llu chunks, %llu writes, %zu checked bytes\n",
           (unsigned long long)trial.chunks,(unsigned long long)trial.writes,checked_bytes);
    assert(!fclose(trial.file));
    /* Failure on the final buffered flush must not report a successful save. */
    trial = (Download){.file=fopen("/dev/full","wb"),.buffers=trial.buffers,.limit=100,.ranges=1};
    assert(trial.file && save_at(&trial,0,block,1));
    assert(!save_at(&trial,1,block,99));
    fclose(trial.file);
    free(trial.buffers);
    assert(!smash_http_can_split(url, total-100));
    assert(!smash_http_can_split("https://gamebanana.com/dl/5",total));
    assert(!smash_http_can_split("https://filecache1.gamebanana.com.example.org/x",total));
    assert(smash_http_can_split(url,total));
    for (mode = NORMAL; mode <= STALLED_LARGE; ++mode) {
        if (mode==STALLED_8M) total=LIVE_SIZE;
        if (mode==STALLED_LARGE) total=LARGE_SIZE;
        size_t checked = 0;
        calls = active = overlap = cancel = prompts = 0; delivered = 0;
        Download d = {.file=tmpfile(),.hash=&checked,.limit=total,.ranges=1};
        assert(d.file);
        if (mode!=TRUNCATE) {
            d.buffers = malloc(SMASH_DOWNLOAD_PARTS * RANGE_BUFFER);
            assert(d.buffers);
        }
        SmashHttpResult r;
        unsigned parts;
        int ok = smash_http_download_parts(url,total,save_at,&d,&r,&parts,retry);
        assert(prompts == (mode==SHORT || mode==STALLED_LARGE));
        assert(!active);
        if (mode==WRONG || mode==CANCEL || mode==REFUSE || mode==SHORT) {
            assert(!ok);
            if (mode==WRONG) assert(!r.received && calls==1);
            if (mode==CANCEL) assert(calls==1 && cancel);
        } else if (mode==REDIRECT) {
            assert(ok && r.status==302 && !d.written && calls==1 && *r.location);
        } else {
            assert(ok && r.status==200 && r.received==total && delivered==total && d.written==total);
            assert(verify_assembled(&d) && checked==total);
            if (d.buffers) assert(d.writes <= total/RANGE_BUFFER + SMASH_DOWNLOAD_PARTS + 1);
            else assert(d.writes == d.chunks);
            if (mode==IGNORED) assert(parts==1 && calls==1);
            else if (mode==STALLED_8M) assert(parts==3 && calls==15);
            else if (mode==STALLED_LARGE) assert(parts==3 && calls>3);
            else assert(parts==3 && overlap && calls==(mode==NORMAL ? 3 : 4));
        }
        assert(!fclose(d.file));
        free(d.buffers);
    }
    return 0;
}
