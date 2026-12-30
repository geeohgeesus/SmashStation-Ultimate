/* PS5 launcher UI, official account callback, and streamed catalog downloads. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include "screen.h"
#ifdef OPENSMASH_GAME_PLAYER
#include "../../../runtime/ps5/services.h"
#endif
#include "online_http.h"
#include "Hacl_Hash_MD5.h"
#include <arpa/inet.h>
#include <errno.h>
#include <netinet/in.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/sysctl.h>
#include <time.h>
#include <unistd.h>

int scePadReadState(int, void *);
int sceSystemServiceLaunchWebBrowser(const char *, const void *);
uint64_t sceKernelGetProcessTime(void);
void opensmash_log(const char *, ...);
static int pad = -1;
void opensmash_services_pad(int handle) { pad = handle; }

static uint32_t buttons(void) {
    _Alignas(16) unsigned char state[256] = {0};
    uint32_t mask = 0;
    if (pad >= 0 && scePadReadState(pad, state) >= 0) memcpy(&mask, state, sizeof(mask));
    return mask;
}

static int64_t now_ms(void) {
    return (int64_t)(sceKernelGetProcessTime()/1000);
}

PyObject *smash_choose(PyObject *self, PyObject *args) {
    const char *heading, *hint, *rows[64];
    PyObject *choices;
    int index = 0, timeout = 0;
    if (!PyArg_ParseTuple(args, "sOs|ii", &heading, &choices, &hint, &index, &timeout)) return NULL;
    PyObject *items = PySequence_Fast(choices, "Expected menu entries");
    if (!items) return NULL;
    Py_ssize_t n = PySequence_Fast_GET_SIZE(items);
    if (n > 64) { Py_DECREF(items); return PyErr_Format(PyExc_ValueError, "Too many entries"); }
    for (int i = 0; i < n; ++i) {
        rows[i] = PyUnicode_AsUTF8(PySequence_Fast_GET_ITEM(items, i));
        if (!rows[i]) { Py_DECREF(items); return NULL; }
    }
    if (index < 0 || index >= n) index = 0;
    int result = 0;
#ifdef OPENSMASH_GAME_PLAYER
    if (ps5_service_active()) {
        Py_BEGIN_ALLOW_THREADS
        result = ps5_service_choose(heading, rows, (int)n, hint, &index);
        Py_END_ALLOW_THREADS
        Py_DECREF(items);
        return Py_BuildValue("(ii)", result, index);
    }
#endif
    int64_t end = now_ms() + timeout;
    uint32_t previous = buttons();
    show_services(heading, rows, (int)n, n ? index : -1, hint);
    Py_BEGIN_ALLOW_THREADS
    while (n && pad >= 0) {
        usleep(16000);
        uint32_t current = buttons(), press = current & ~previous;
        previous = current;
        if (n > 1 && (press & (0x10 | 0x40))) {
            index = (index + ((press & 0x10) ? (int)n-1 : 1)) % (int)n;
            timeout = 0;
            show_services(heading, rows, (int)n, index, hint);
        } else if (press & (0x4000 | 0x2000 | 0x80 | 0x20)) {
            result = press & (0x4000 | 0x2000 | 0x80 | 0x20); break;
        } else if (timeout > 0 && now_ms() >= end) break;
    }
    Py_END_ALLOW_THREADS
    Py_DECREF(items);
    return Py_BuildValue("(ii)", result, index);
}

#ifdef OPENSMASH_GAME_PLAYER
static void mod_text(char *out, size_t size, const char *in) {
    size_t n = strlen(in);
    if (n >= size) {
        n = size-1;
        while (n && (in[n]&0xc0) == 0x80) --n;
    }
    for (size_t i = 0; i < n; ++i) out[i] = (unsigned char)in[i] < 32 ? ' ' : in[i];
    out[n] = 0;
}

PyObject *smash_mod_view(PyObject *self, PyObject *args) {
    Ps5ServiceView v = {0};
    PyObject *cards, *rows, *warnings = NULL, *details = NULL;
    const char *query, *hint;
    if (!PyArg_ParseTuple(args, "isiiiO!O!s|O!O!", &v.kind, &query, &v.page, &v.pages, &v.index,
                          &PyList_Type, &cards, &PyList_Type, &rows, &hint, &PyList_Type, &warnings,
                          &PyList_Type, &details)) return NULL;
    if (v.kind < MOD_CATALOG || v.kind > MOD_TOOLS || PyList_GET_SIZE(cards) > MOD_CARDS ||
        PyList_GET_SIZE(rows) > PS5_SERVICE_ROWS)
        return PyErr_Format(PyExc_ValueError, "Invalid mod page");
    mod_text(v.query, sizeof v.query, query);
    mod_text(v.hint, sizeof v.hint, hint);
    v.card_count = (int)PyList_GET_SIZE(cards);
    v.count = (int)PyList_GET_SIZE(rows);
    if (warnings) {
        int grid = v.kind == MOD_CATALOG || v.kind == MOD_LIBRARY;
        int count = grid ? v.card_count : v.count;
        if (count > MOD_CARDS || count != PyList_GET_SIZE(warnings) ||
            (!grid && v.kind != MOD_FILES && v.kind != MOD_CONFIRM && v.kind != MOD_MANAGE))
            return PyErr_Format(PyExc_ValueError, "Invalid mod warning list");
        for (int j = 0; j < count; ++j) {
            const char *note = PyUnicode_AsUTF8(PyList_GET_ITEM(warnings, j));
            if (!note) return NULL;
            mod_text(v.rows[PS5_WARNING_ROW(j)], sizeof v.rows[0], note);
        }
    }
    if (details) {
        if (v.kind != MOD_FILES || v.count < 1 || v.count > 5 || PyList_GET_SIZE(details) != v.count)
            return PyErr_Format(PyExc_ValueError, "Invalid download details");
        for (int j=0; j<v.count; ++j) {
            PyObject *lines = PyList_GET_ITEM(details,j);
            int start = PS5_DETAIL_ROW(v.count,j);
            if (!PyList_Check(lines) || !PyList_GET_SIZE(lines) ||
                PyList_GET_SIZE(lines) > 1 + PS5_DETAIL_LINES(v.count) ||
                start + PyList_GET_SIZE(lines) > PS5_WARNING_ROW(0))
                return PyErr_Format(PyExc_ValueError, "Invalid download details block");
            for (int k=0; k<PyList_GET_SIZE(lines); ++k) {
                const char *line = PyUnicode_AsUTF8(PyList_GET_ITEM(lines,k));
                if (!line) return NULL;
                mod_text(v.rows[start+k], sizeof v.rows[0], line);
            }
        }
    }
    for (int j=0; j<v.card_count; ++j) {
        const char *name, *author, *category;
        Ps5ModCard *c = &v.cards[j];
        if (!PyArg_ParseTuple(PyList_GET_ITEM(cards,j), "isssi", &c->id, &name, &author, &category, &c->installed))
            return NULL;
        mod_text(c->name, sizeof c->name, name);
        mod_text(c->author, sizeof c->author, author);
        mod_text(c->category, sizeof c->category, category);
    }
    for (int j=0; j<v.count; ++j) {
        PyObject *row = PyList_GET_ITEM(rows,j);
        const char *line;
        if (v.kind == MOD_FILES && j < 5 && PyTuple_Check(row)) {
            const char *label, *action;
            if (!PyArg_ParseTuple(row, "sss", &line, &label, &action)) return NULL;
            mod_text(v.downloads[j].label, sizeof v.downloads[j].label, label);
            mod_text(v.downloads[j].action, sizeof v.downloads[j].action, action);
        } else {
            line = PyUnicode_AsUTF8(row);
        }
        if (!line) return NULL;
        mod_text(v.rows[j], sizeof v.rows[j], line);
    }
    int result;
    Py_BEGIN_ALLOW_THREADS
    result = ps5_mod_choose(&v);
    Py_END_ALLOW_THREADS
    return Py_BuildValue("(iis)", result, v.index, v.query);
}

PyObject *smash_mod_image(PyObject *self, PyObject *args) {
    int id, ok;
    const unsigned char *bytes = NULL;
    Py_ssize_t length = 0;
    if (!PyArg_ParseTuple(args, "i|y#", &id, &bytes, &length)) return NULL;
    Py_BEGIN_ALLOW_THREADS
    ok = bytes ? ps5_mod_preview(id, bytes, (size_t)length) : ps5_mod_cached(id);
    Py_END_ALLOW_THREADS
    return PyBool_FromLong(ok);
}
#endif

typedef struct { char *bytes; size_t size, capacity; } Body;
static int collect(void *ctx, const void *bytes, size_t size) {
    Body *body = ctx;
    if (body->size + size > body->capacity) {
        size_t cap = 2*(body->size + size);
        char *p = realloc(body->bytes, cap);
        if (!p) return 0;
        body->bytes = p;
        body->capacity = cap;
    }
    memcpy(body->bytes + body->size, bytes, size);
    body->size += size;
    return 1;
}

static PyObject *http_error(const SmashHttpResult *r) {
    return PyErr_Format(PyExc_OSError, "%s failed (0x%x)", r->step, (unsigned)r->error);
}

PyObject *smash_get_json(PyObject *self, PyObject *args) {
    const char *url;
    if (!PyArg_ParseTuple(args, "s", &url)) return NULL;
    Body body = {0}; SmashHttpResult r;
    int ok;
    Py_BEGIN_ALLOW_THREADS
    ok = smash_http_get(url, 4 << 20, collect, &body, &r);
    Py_END_ALLOW_THREADS
    PyObject *value = ok ? Py_BuildValue("(iy#)", r.status, body.bytes ? body.bytes : "", (Py_ssize_t)body.size) : http_error(&r);
    free(body.bytes);
    return value;
}

PyObject *smash_post_account(PyObject *self, PyObject *args) {
    const char *path, *key, *bearer, *data;
    if (!PyArg_ParseTuple(args, "ssss", &path, &key, &bearer, &data)) return NULL;
    Body body = {0}; SmashHttpResult r;
    int ok;
    Py_BEGIN_ALLOW_THREADS
    ok = smash_account_post(path, key, bearer, data, 128 << 10, collect, &body, &r);
    Py_END_ALLOW_THREADS
    PyObject *value = ok ? Py_BuildValue("(iy#)",r.status,body.bytes ? body.bytes : "",(Py_ssize_t)body.size) : http_error(&r);
    if (body.bytes) memset(body.bytes, 0, body.size);
    free(body.bytes);
    return value;
}

typedef struct {
    FILE *file;
    Hacl_Hash_MD5_state_t *hash;
    size_t written, limit, cursor;
    int ranges;
    uint64_t first, write_us, hash_us, progress_at, chunks, writes;
    uint8_t *buffers;
    struct { size_t at, used; } part[SMASH_DOWNLOAD_PARTS];
} Download;

enum { RANGE_BUFFER = 2 * 1024 * 1024 };

static int write_bytes(Download *d, size_t offset, const void *bytes, size_t size) {
    if (offset != d->cursor && fseeko(d->file, (off_t)offset, SEEK_SET)) return 0;
    if (fwrite(bytes, 1, size, d->file) != size) return 0;
    d->cursor = offset + size;
    ++d->writes;
    return 1;
}

static int flush_part(Download *d, size_t i) {
    if (!d->part[i].used) return 1;
    if (!write_bytes(d, d->part[i].at, d->buffers + i * RANGE_BUFFER, d->part[i].used)) return 0;
    d->part[i].used = 0;
    return 1;
}

/* The HTTP writer serializes callbacks. Keep one contiguous block per
 * connection so interleaved reads don't force a seek and flush each time. */
static int stage_bytes(Download *d, size_t offset, const uint8_t *bytes, size_t size) {
    if (!d->buffers || !d->ranges || d->chunks == 1)
        return write_bytes(d, offset, bytes, size);
    size_t i = 0;
    while (i+1 < SMASH_DOWNLOAD_PARTS && offset >= (i+1)*d->limit/SMASH_DOWNLOAD_PARTS) ++i;
    if (d->part[i].used && d->part[i].at + d->part[i].used != offset && !flush_part(d, i))
        return 0;
    while (size) {
        if (!d->part[i].used) d->part[i].at = offset;
        size_t n = RANGE_BUFFER - d->part[i].used;
        if (n > size) n = size;
        memcpy(d->buffers + i * RANGE_BUFFER + d->part[i].used, bytes, n);
        d->part[i].used += n;
        if (d->part[i].used == RANGE_BUFFER && !flush_part(d, i)) return 0;
        offset += n;
        bytes += n;
        size -= n;
    }
    return 1;
}

static int save_at(void *ctx, size_t offset, const void *bytes, size_t size) {
    Download *d = ctx;
#ifdef OPENSMASH_GAME_PLAYER
    if (ps5_mod_download_cancelled()) return 0;
#endif
    uint64_t start = sceKernelGetProcessTime();
    if (!d->chunks++) d->first = start;
    if (offset > d->limit || size > d->limit - offset || size > d->limit - d->written) return 0;
    if (!stage_bytes(d, offset, bytes, size)) return 0;
    d->written += size;
    if (d->written == d->limit && d->buffers) {
        for (size_t i = 0; i < SMASH_DOWNLOAD_PARTS; ++i)
            if (!flush_part(d, i)) return 0;
        if (fflush(d->file)) return 0;
    }
    uint64_t saved = sceKernelGetProcessTime();
    d->write_us += saved - start;
    if (!d->ranges) Hacl_Hash_MD5_update(d->hash, (uint8_t *)bytes, (uint32_t)size);
    uint64_t hashed = sceKernelGetProcessTime();
    d->hash_us += hashed - saved;
#ifdef OPENSMASH_GAME_PLAYER
    /* Keep cancellation responsive on every chunk, but publish at 10 Hz. */
    if (hashed >= d->progress_at || d->written == d->limit) {
        ps5_mod_progress(d->written, d->limit);
        d->progress_at = hashed + 100000;
    }
    /* Also catch a cancel that arrived while writing the final chunk. */
    if (ps5_mod_download_cancelled()) return 0;
#endif
    return 1;
}

static int save_chunk(void *ctx, const void *bytes, size_t size) {
    return save_at(ctx, ((Download *)ctx)->written, bytes, size);
}

static int verify_assembled(Download *d) {
    uint8_t bytes[65536];
    if (d->written != d->limit || fseeko(d->file, 0, SEEK_SET)) return 0;
    for (size_t left = d->limit; left;) {
#ifdef OPENSMASH_GAME_PLAYER
        if (ps5_mod_download_cancelled()) return 0;
#endif
        size_t n = left < sizeof bytes ? left : sizeof bytes;
        if (fread(bytes, 1, n, d->file) != n) return 0;
        Hacl_Hash_MD5_update(d->hash, bytes, (uint32_t)n);
        left -= n;
    }
    return 1;
}

PyObject *smash_download(PyObject *self, PyObject *args) {
    const char *url, *path;
    Py_ssize_t limit;
    if (!PyArg_ParseTuple(args, "ssn", &url, &path, &limit)) return NULL;
    if (limit <= 0 || limit > 0x7fffffffLL) return PyErr_Format(PyExc_ValueError, "Invalid download size");
    Download d = {0};
    d.limit = (size_t)limit;
    d.ranges = smash_http_can_split(url, d.limit);
    unsigned parts = 1;
#ifdef OPENSMASH_GAME_PLAYER
    int cancelled;
    ps5_mod_download_begin();
    ps5_mod_progress(0, d.limit);
#endif
    d.file = fopen(path, d.ranges ? "w+b" : "wb");
    if (!d.file) {
#ifdef OPENSMASH_GAME_PLAYER
        ps5_mod_download_finish(0);
#endif
        return PyErr_SetFromErrno(PyExc_OSError);
    }
    d.hash = Hacl_Hash_MD5_malloc();
    if (!d.hash) {
        fclose(d.file);
#ifdef OPENSMASH_GAME_PLAYER
        ps5_mod_download_finish(0);
#endif
        return PyErr_NoMemory();
    }
    SmashHttpResult r;
    int ok;
    uint8_t hash[16];
    /* Keep sequential writes large even when the HTTP library yields short
     * chunks. stdio owns the buffer only until the file has been closed. */
    if (d.ranges) d.buffers = malloc(SMASH_DOWNLOAD_PARTS * RANGE_BUFFER);
    size_t capacity = 256 * 1024;
    char *buffer = d.limit >= capacity ? malloc(capacity) : NULL;
    if (buffer) (void)setvbuf(d.file, buffer, _IOFBF, capacity);
    uint64_t started = sceKernelGetProcessTime();
    Py_BEGIN_ALLOW_THREADS
#ifdef OPENSMASH_GAME_PLAYER
    if (ps5_mod_download_cancelled()) {
        /* Cancelled before this hop started (for example between redirects). */
        memset(&r, 0, sizeof r);
        r.step = "download cancelled";
        ok = 0;
    } else
#endif
    if (d.ranges) {
        SmashHttpRetry retry = NULL;
#ifdef OPENSMASH_GAME_PLAYER
        retry = ps5_mod_retry_transfer;
#endif
        ok = smash_http_download_parts(url, d.limit, save_at, &d, &r, &parts, retry);
        if (ok && !d.written && (r.status == 400 || r.status == 416)) {
            d.ranges = 0;
            ok = smash_http_download(url, d.limit, save_chunk, &d, &r);
        }
        if (d.ranges && ok && r.status == 200) {
            uint64_t verifying = sceKernelGetProcessTime();
            if (!verify_assembled(&d)) { r.step = "read assembled archive"; r.error = errno; ok = 0; }
            d.hash_us += sceKernelGetProcessTime() - verifying;
        }
    } else {
        ok = smash_http_download(url, d.limit, save_chunk, &d, &r);
    }
    uint64_t closing = sceKernelGetProcessTime();
    if (fclose(d.file) && ok) { r.step = "save download"; r.error = errno; ok = 0; }
    d.write_us += sceKernelGetProcessTime() - closing;
    free(buffer);
    free(d.buffers);
#ifdef OPENSMASH_GAME_PLAYER
    /* A redirect starts the next hop at zero. Error bodies are not stored,
     * and a failed transfer must not look finished. */
    if (!ok || r.status != 200) ps5_mod_progress(0, d.limit);
#endif
    Hacl_Hash_MD5_digest(d.hash, hash);
    Hacl_Hash_MD5_free(d.hash);
#ifdef OPENSMASH_GAME_PLAYER
    /* Checked after the transfer and close, so a cancel at the last byte
     * still fails. Redirect hops keep a pending cancel for the next hop. */
    int redirect = ok && (r.status == 301 || r.status == 302 || r.status == 303 ||
                          r.status == 307 || r.status == 308);
    cancelled = ps5_mod_download_finish(redirect);
#endif
    Py_END_ALLOW_THREADS
#ifdef OPENSMASH_GAME_PLAYER
    if (cancelled) {
        opensmash_log("Mod download: cancelled, %zu of %zu bytes", r.received, d.limit);
        return PyErr_Format(PyExc_InterruptedError, "Download cancelled");
    }
#endif
    if (!ok) {
        opensmash_log("Mod download: %s failed (0x%x), %zu of %zu bytes",
                      r.step, (unsigned)r.error, r.received, d.limit);
        if ((unsigned)r.error == 0x80431068u && !strcmp(r.step, "read"))
            return PyErr_Format(PyExc_TimeoutError, "Download timed out at %u%%. Select the file to retry.",
                                (unsigned)(100ULL * r.received / d.limit));
        return http_error(&r);
    }
    if (r.status == 200 && d.chunks) {
        uint64_t elapsed = sceKernelGetProcessTime() - started;
        opensmash_log("Mod transfer: %zu bytes, %.2f MB/s, %.0f ms total, %.0f ms to first byte, "
                      "%.0f ms saving, %.0f ms hashing, %llu chunks, %u parts, %llu writes",
                      d.written, elapsed ? d.written / (double)elapsed : 0., elapsed / 1000.,
                      (d.first - started) / 1000., d.write_us / 1000., d.hash_us / 1000.,
                      (unsigned long long)d.chunks, parts, (unsigned long long)d.writes);
    }
    return Py_BuildValue("(isny#)", r.status, r.location, (Py_ssize_t)r.received, hash, (Py_ssize_t)16);
}

/* The official sign-in page returns to the same device. No LAN interface
 * accepts credentials and opening another app never leaves a listener behind. */
static int callback_fd = -1;
PyObject *smash_region_times(PyObject *self, PyObject *unused) {
    int ms[3] = {-1, -1, -1};
#ifdef OPENSMASH_GAME_PLAYER
    void net_region_measure(int *, int);
    Py_BEGIN_ALLOW_THREADS
    net_region_measure(ms, 1600);
    Py_END_ALLOW_THREADS
#endif
    /* NET_REGION_TABLE uses EU, NA East, South America. */
    return Py_BuildValue("(iii)", ms[1], ms[0], ms[2]);
}
static char expected_state[49];
static int64_t cancel_since;
static void close_callback(void) {
    if (callback_fd >= 0) close(callback_fd);
    callback_fd = -1;
    cancel_since = 0;
    memset(expected_state, 0, sizeof(expected_state));
}
PyObject *smash_signin_cancel(PyObject *self, PyObject *unused) {
    close_callback();
    Py_RETURN_NONE;
}

PyObject *smash_signin_start(PyObject *self, PyObject *unused) {
    close_callback();
    unsigned char entropy[24];
    opensmash_log("Sign-in: obtaining a request nonce");
    size_t got = 0;
    FILE *random = fopen("/dev/urandom", "rb");
    if (random) { got = fread(entropy, 1, sizeof(entropy), random); fclose(random); }
    if (got != sizeof(entropy)) {
        got = sizeof(entropy);
        if (sysctlbyname("kern.arandom", entropy, &got, NULL, 0) || got != sizeof(entropy))
            return PyErr_Format(PyExc_OSError, "The PS5 random source is unavailable");
    }
    for (int i = 0; i < 24; ++i) snprintf(expected_state + i*2, 3, "%02x", entropy[i]);
    opensmash_log("Sign-in: opening the local callback");
    callback_fd = socket(AF_INET, SOCK_STREAM, 0);
    struct sockaddr_in local = {0};
    local.sin_len = sizeof(local);
    local.sin_family = AF_INET;
    local.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    socklen_t size = sizeof(local);
    if (callback_fd < 0 || bind(callback_fd, (struct sockaddr *)&local, size) ||
        listen(callback_fd, 4) || getsockname(callback_fd, (struct sockaddr *)&local, &size)) {
        PyErr_SetFromErrno(PyExc_OSError); close_callback(); return NULL;
    }
    char url[256];
    snprintf(url, sizeof(url), "https://account.opensmashultimate.com/launcher?port=%u&state=%s&provider=discord",
             (unsigned)ntohs(local.sin_port), expected_state);
    opensmash_log("Sign-in: requesting the account page");
    int rc = sceSystemServiceLaunchWebBrowser(url, NULL);
    opensmash_log("Sign-in: browser request returned 0x%x", (unsigned)rc);
    if (rc < 0) { close_callback(); return PyErr_Format(PyExc_OSError, "PS5 browser returned 0x%x", (unsigned)rc); }
    return PyUnicode_FromString(expected_state);
}

PyObject *smash_signin_poll(PyObject *self, PyObject *unused) {
    if (callback_fd < 0) Py_RETURN_NONE;
    struct pollfd server = {callback_fd, POLLIN, 0};
    int ready;
    Py_BEGIN_ALLOW_THREADS
    ready = poll(&server, 1, 200);
    Py_END_ALLOW_THREADS
    if (ready < 0 && errno != EINTR) return PyErr_SetFromErrno(PyExc_OSError);
    if (ready <= 0 || !(server.revents & POLLIN)) {
        /* Leave navigation, typing, and Circle to the foreground system browser. */
        if (buttons() & 0x08) {
            int64_t now = now_ms();
            if (!cancel_since) cancel_since = now;
            else if (now - cancel_since >= 1000) Py_RETURN_FALSE;
        } else {
            cancel_since = 0;
        }
        Py_RETURN_NONE;
    }
    int fd = accept(callback_fd, NULL, NULL);
    if (fd < 0) Py_RETURN_NONE;
    char line[8193] = {0};
    size_t used = 0;
    int64_t end = now_ms() + 1500;
    while (used < sizeof(line)-1 && now_ms() < end) {
        struct pollfd client = {fd,POLLIN,0};
        if (poll(&client, 1, (int)(end-now_ms())) <= 0) break;
        ssize_t n = recv(fd, line+used, sizeof(line)-1-used, 0);
        if (n <= 0) break;
        used += (size_t)n;
        if (strstr(line, "\r\n")) break;
    }
    const char *target = !strncmp(line, "GET /callback?", 14) ? line + 14 : NULL;
    char *tail = target ? strchr(target, ' ') : NULL;
    if (tail) *tail = '\0';
    char state_field[64];
    snprintf(state_field, sizeof(state_field), "state=%s", expected_state);
    const char *state = target ? strstr(target, state_field) : NULL;
    int valid = tail && state && (state == target || state[-1] == '&') &&
                (state[strlen(state_field)] == '&' || !state[strlen(state_field)]);
    const char *reply = valid ? "HTTP/1.1 200 OK\r\nCache-Control: no-store\r\nReferrer-Policy: no-referrer\r\nConnection: close\r\n\r\nReturn to OpenSmash on your PS5 to finish signing in." :
                                "HTTP/1.1 400 Bad Request\r\nCache-Control: no-store\r\nConnection: close\r\n\r\nThis callback does not match the sign-in request.";
    send(fd, reply, strlen(reply), MSG_NOSIGNAL);
    close(fd);
    if (!valid) Py_RETURN_NONE;
    close_callback();
    return PyUnicode_FromString(target);
}
