/* Read the selected backups through the PS5 application's ordinary file API.
 * PFS0 and game-card offsets routinely exceed 4 GiB. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include "Hacl_Hash_SHA2.h"
#include "zstd.h"
#include "mod_index.h"

int sceKernelOpen(const char *, int, unsigned);
int sceKernelClose(int);
int64_t sceKernelLseek(int, int64_t, int);
int64_t sceKernelPread(int, void *, size_t, int64_t);
int64_t sceKernelPwrite(int, const void *, size_t, int64_t);
int sceKernelFsync(int);

static PyObject *io_error(int64_t rc, const char *path) {
    if (((uint32_t)rc >> 16) == 0x8002u) errno = (uint32_t)rc & 0xffffu;
    else if (rc < -1 && rc >= -255) errno = (int)-rc;
    return PyErr_SetFromErrnoWithFilename(PyExc_OSError, path);
}

/* Round-trip os.listdir() names through the filesystem codec, including
 * escaped bytes. Keep the bytes alive through I/O and error reporting. */
static PyObject *file_size_path(const char *path) {
    int fd = sceKernelOpen(path, 0, 0);
    if (fd < 0) return io_error(fd, path);
    int64_t end = sceKernelLseek(fd, 0, SEEK_END);
    sceKernelClose(fd);
    if (end < 0) return io_error(end, path);
    return PyLong_FromLongLong(end);
}

static PyObject *file_size(PyObject *self, PyObject *args) {
    PyObject *name;
    if (!PyArg_ParseTuple(args, "O&", PyUnicode_FSConverter, &name)) return NULL;
    PyObject *result = file_size_path(PyBytes_AS_STRING(name));
    Py_DECREF(name);
    return result;
}

static PyObject *file_read_path(const char *path, long long offset, Py_ssize_t size) {
    if (size < 0 || size > (64 << 20) || offset < 0 || offset > INT64_MAX - size) {
        PyErr_SetString(PyExc_ValueError, "Invalid file read range");
        return NULL;
    }
    PyObject *result = PyBytes_FromStringAndSize(NULL, size);
    if (!result) return NULL;
    /* This result belongs only to this call. Other loaders can run Python
     * while a positional read waits on the console's file system. */
    char *dst = PyBytes_AS_STRING(result);
    Py_ssize_t done = 0;
    int64_t error = 0;
    int saved_errno = 0;
    Py_BEGIN_ALLOW_THREADS
    int fd = sceKernelOpen(path, 0, 0);
    if (fd < 0) {
        error = fd;
        saved_errno = errno;
    } else {
        while (done < size) {
            size_t chunk = (size_t)(size - done);
            if (chunk > 1048576) chunk = 1048576;
            int64_t n = sceKernelPread(fd, dst + done, chunk, offset + done);
            if (n < 0) {
                error = n;
                saved_errno = errno;
                break;
            }
            if (!n) break;
            done += (Py_ssize_t)n;
        }
        sceKernelClose(fd);
    }
    Py_END_ALLOW_THREADS
    if (error) {
        Py_DECREF(result);
        errno = saved_errno;
        return io_error(error, path);
    }
    if (done != size && _PyBytes_Resize(&result, done) < 0) return NULL;
    return result;
}

static PyObject *file_read(PyObject *self, PyObject *args) {
    PyObject *name;
    long long offset;
    Py_ssize_t size;
    if (!PyArg_ParseTuple(args, "O&Ln", PyUnicode_FSConverter, &name, &offset, &size)) return NULL;
    PyObject *result = file_read_path(PyBytes_AS_STRING(name), offset, size);
    Py_DECREF(name);
    return result;
}

static PyObject *store_cache_block(PyObject *self, PyObject *args) {
    const char *path, *data;
    long long offset;
    Py_ssize_t size;
    if (!PyArg_ParseTuple(args, "sLy#", &path, &offset, &data, &size)) return NULL;
    if (offset < 0 || size > (64 << 20) || offset > (64 << 20) - size)
        return PyErr_Format(PyExc_ValueError, "Resource cache write exceeds its size limit");
    int fd = sceKernelOpen(path, O_RDWR | O_CREAT, 0600);
    if (fd < 0) return io_error(fd, path);
    Py_ssize_t done = 0;
    while (done < size) {
        int64_t written = sceKernelPwrite(fd, data + done, (size_t)(size - done), offset + done);
        if (written <= 0) {
            sceKernelClose(fd);
            if (!written) errno = EIO;
            return io_error(written, path);
        }
        done += written;
    }
    int rc = sceKernelClose(fd);
    if (rc < 0) return io_error(rc, path);
    return PyLong_FromSsize_t(done);
}

void opensmash_log(const char *format, ...);
static PyObject *sha256(PyObject *self, PyObject *data) {
    Py_buffer view;
    if (PyObject_GetBuffer(data, &view, PyBUF_SIMPLE) < 0) return NULL;
    if (view.len > UINT32_MAX) {
        PyBuffer_Release(&view);
        PyErr_SetString(PyExc_OverflowError, "SDK segment exceeds the hash input limit");
        return NULL;
    }
    unsigned char hash[32];
    Hacl_Hash_SHA2_hash_256(hash, (uint8_t *)view.buf, (uint32_t)view.len);
    PyBuffer_Release(&view);
    return PyBytes_FromStringAndSize((const char *)hash, sizeof(hash));
}

static PyObject *file_sha256_path(const char *path) {
    FILE *file = fopen(path, "rb");
    if (!file) return PyErr_SetFromErrnoWithFilename(PyExc_OSError, path);
    Hacl_Streaming_MD_state_32 *state = Hacl_Hash_SHA2_malloc_256();
    if (!state) { fclose(file); return PyErr_NoMemory(); }
    uint8_t block[32768], digest[32];
    size_t n;
    int error = 0;
    Py_BEGIN_ALLOW_THREADS
    while ((n = fread(block, 1, sizeof block, file)) != 0) {
        if (Hacl_Hash_SHA2_update_256(state, block, (uint32_t)n) != 0) {
            error = EOVERFLOW;
            break;
        }
    }
    if (!error && ferror(file)) error = errno ? errno : EIO;
    if (fclose(file) && !error) error = errno ? errno : EIO;
    if (!error) Hacl_Hash_SHA2_digest_256(state, digest);
    Hacl_Hash_SHA2_free_256(state);
    Py_END_ALLOW_THREADS
    if (error) { errno = error; return PyErr_SetFromErrnoWithFilename(PyExc_OSError, path); }
    return PyBytes_FromStringAndSize((const char *)digest, sizeof digest);
}

static PyObject *file_sha256(PyObject *self, PyObject *args) {
    PyObject *name;
    if (!PyArg_ParseTuple(args, "O&", PyUnicode_FSConverter, &name)) return NULL;
    PyObject *result = file_sha256_path(PyBytes_AS_STRING(name));
    Py_DECREF(name);
    return result;
}

#ifndef OPENSMASH_GAME_PLAYER
int opensmash_compile_entry(const char *source, size_t length);
static PyObject *save_entry(PyObject *self, PyObject *args) {
    const char *body;
    Py_ssize_t length;
    if (!PyArg_ParseTuple(args, "s#", &body, &length)) return NULL;
    const char *tmp = "/data/opensmash/boot-entry.c.partial";
    FILE *file = fopen(tmp,"wb");
    if (!file) return PyErr_SetFromErrno(PyExc_OSError);
    int written = fwrite(body, 1, (size_t)length, file) == (size_t)length;
    int closed = fclose(file) == 0;
    if (!written || !closed || rename(tmp, "/data/opensmash/boot-entry.c") < 0)
        return PyErr_SetFromErrno(PyExc_OSError);
    int rc = opensmash_compile_entry(body, (size_t)length);
    if (rc) {
        PyErr_Format(PyExc_RuntimeError,"The PS5 compiler could not build the SDK entry (%d)",rc);
        return NULL;
    }
    Py_RETURN_NONE;
}
#endif

static PyObject *message(PyObject *self, PyObject *args) {
    /* All Python callers, including callbacks used by mod tools, pass this
     * boundary. A missing formatter drops the line, never the operation. */
    PyObject *text;
    if (!PyArg_ParseTuple(args, "U", &text)) return NULL;
    PyObject *io = PyImport_ImportModule("launch_io");
    PyObject *event = io ? PyObject_CallMethod(io, "diagnostic", "O", text) : NULL;
    if (event && PyUnicode_Check(event)) {
        const char *safe = PyUnicode_AsUTF8(event);
        if (safe) opensmash_log("%s", safe);
    }
    Py_XDECREF(event);
    Py_XDECREF(io);
    PyErr_Clear();
    Py_RETURN_NONE;
}

#include "build_output.h"

static PyObject *write_atomic_file(PyObject *self, PyObject *args) {
    const char *path;
    Py_buffer data;
    if (!PyArg_ParseTuple(args, "sy*", &path, &data)) return NULL;
    size_t plen = strlen(path);
    char *tmp = malloc(plen + sizeof ".partial");
    if (!tmp) { PyBuffer_Release(&data); return PyErr_NoMemory(); }
    memcpy(tmp, path, plen);
    memcpy(tmp + plen, ".partial", sizeof ".partial");
    int saved = ssu_save_output(path, tmp, data.buf, (size_t)data.len);
    free(tmp);
    PyBuffer_Release(&data);
    if (saved) { errno = saved; return PyErr_SetFromErrnoWithFilename(PyExc_OSError, path); }
    Py_RETURN_NONE;
}

void opensmash_build_progress(const char *);
static PyObject *progress(PyObject *self, PyObject *args) {
    const char *text;
    if (!PyArg_ParseTuple(args, "s", &text)) return NULL;
    opensmash_build_progress(text);
    Py_RETURN_NONE;
}
#if !defined(OPENSMASH_GAME_PLAYER) || defined(SSU_CONSOLE_BUILD)
PyObject *opensmash_compile_python(PyObject *, PyObject *);
PyObject *ssu_link_player(PyObject *, PyObject *);
PyObject *ssu_compiler_workers(PyObject *, PyObject *);
PyObject *ssu_compiler_window(PyObject *, PyObject *);
PyObject *ssu_wait_compiled(PyObject *, PyObject *);
PyObject *ssu_submit_unit(PyObject *, PyObject *);
PyObject *ssu_finish_unit(PyObject *, PyObject *);
PyObject *opensmash_link_python(PyObject *, PyObject *);
PyObject *opensmash_link_fighter_python(PyObject *, PyObject *);
#endif
PyObject *opensmash_aes128(PyObject *, PyObject *);
PyObject *opensmash_open_card(PyObject *, PyObject *);
PyObject *opensmash_read_card(PyObject *, PyObject *);

/* Only the decompressed prefix of the game's file table contains its version. */
static PyObject *zstd_prefix(PyObject *self, PyObject *args) {
    Py_buffer compressed;
    Py_ssize_t size;
    if (!PyArg_ParseTuple(args, "y*n", &compressed, &size)) return NULL;
    PyObject *result = NULL;
    ZSTD_DCtx *context = NULL;
    if (size < 0 || size > (1 << 20)) {
        PyErr_SetString(PyExc_ValueError, "Invalid Zstandard prefix length");
        goto done;
    }
    result = PyBytes_FromStringAndSize(NULL, size);
    if (!result || !size) goto done;
    context = ZSTD_createDCtx();
    if (!context) { Py_CLEAR(result); PyErr_NoMemory(); goto done; }
    ZSTD_inBuffer in = {compressed.buf, (size_t)compressed.len, 0};
    ZSTD_outBuffer out = {PyBytes_AS_STRING(result), (size_t)size, 0};
    size_t rc = ZSTD_DCtx_setParameter(context, ZSTD_d_windowLogMax, 27);
    while (!ZSTD_isError(rc) && out.pos < out.size) {
        size_t before_in = in.pos, before_out = out.pos;
        rc = ZSTD_decompressStream(context, &out, &in);
        if (!rc || (in.pos == before_in && out.pos == before_out)) break;
    }
    if (ZSTD_isError(rc) || out.pos != out.size) {
        Py_CLEAR(result);
        PyErr_SetString(PyExc_ValueError, "Incomplete or invalid compressed file table");
    }
done:
    ZSTD_freeDCtx(context);
    PyBuffer_Release(&compressed);
    return result;
}

/* 13.0.5's full archive directory expands to just under 50 MiB. */
static PyObject *zstd_table(PyObject *self, PyObject *args) {
    Py_buffer frame;
    Py_ssize_t size;
    if (!PyArg_ParseTuple(args, "y*n", &frame, &size)) return NULL;
    PyObject *table = NULL;
    if (size <= 0 || size > (64 << 20)) {
        PyErr_SetString(PyExc_ValueError, "Invalid Smash resource table size");
    } else {
        table = PyBytes_FromStringAndSize(NULL, size);
        if (table) {
            size_t decoded = ZSTD_decompress(PyBytes_AS_STRING(table), (size_t)size,
                                            frame.buf, (size_t)frame.len);
            if (ZSTD_isError(decoded) || decoded != (size_t)size) {
                Py_CLEAR(table);
                PyErr_SetString(PyExc_ValueError, "Incomplete or damaged Smash resource table");
            }
        }
    }
    PyBuffer_Release(&frame);
    return table;
}

static PyObject *sort_mod_hashes(PyObject *self, PyObject *arg) {
    Py_buffer data;
    if (PyObject_GetBuffer(arg, &data, PyBUF_SIMPLE)) return NULL;
    if (data.len % 8 || data.len > (64 << 20)) {
        PyBuffer_Release(&data);
        return PyErr_Format(PyExc_ValueError, "Invalid mod index length");
    }
    PyObject *result = PyBytes_FromStringAndSize(NULL, data.len);
    if (result && data.len) {
        unsigned char *out = (unsigned char *)PyBytes_AS_STRING(result);
        unsigned char *scratch = malloc((size_t)data.len);
        if (!scratch) {
            Py_DECREF(result);
            PyBuffer_Release(&data);
            return PyErr_NoMemory();
        }
        Py_BEGIN_ALLOW_THREADS
        ssu_sort_hashes(data.buf, (size_t)data.len, out, scratch);
        free(scratch);
        Py_END_ALLOW_THREADS
    }
    PyBuffer_Release(&data);
    return result;
}

static PyObject *compress_mod(PyObject *self, PyObject *args) {
    Py_buffer data;
    int game = 0, level = 1;
    if (!PyArg_ParseTuple(args, "y*|pi", &data, &game, &level)) return NULL;
    size_t cap = ZSTD_compressBound((size_t)data.len);
    PyObject *result = PyBytes_FromStringAndSize(NULL, cap);
    ZSTD_CCtx *c = result ? ZSTD_createCCtx() : NULL;
    if (!c) { Py_XDECREF(result); PyBuffer_Release(&data); return PyErr_NoMemory(); }
    size_t n = ZSTD_CCtx_setParameter(c, ZSTD_c_compressionLevel, level);
    if (game && !ZSTD_isError(n)) {
        n = ZSTD_CCtx_setParameter(c, ZSTD_c_windowLog, 21);
        if (!ZSTD_isError(n)) n = ZSTD_CCtx_setParameter(c, ZSTD_c_contentSizeFlag, 0);
        if (!ZSTD_isError(n)) n = ZSTD_CCtx_setParameter(c, ZSTD_c_checksumFlag, 0);
    }
    char *dest = PyBytes_AS_STRING(result);
    /* A large file/table can take seconds. Let game-resource reads run while
     * the mod worker owns the private destination and the pinned input. */
    Py_BEGIN_ALLOW_THREADS
    if (!ZSTD_isError(n)) n = ZSTD_compress2(c, dest, cap, data.buf, data.len);
    ZSTD_freeCCtx(c);
    Py_END_ALLOW_THREADS
    PyBuffer_Release(&data);
    if (ZSTD_isError(n)) { Py_DECREF(result); return PyErr_Format(PyExc_ValueError, "Could not compress mod resource"); }
    if (_PyBytes_Resize(&result, (Py_ssize_t)n) < 0) return NULL;
    return result;
}

static PyObject *decompress_mod(PyObject *self, PyObject *args) {
    Py_buffer data;
    if (!PyArg_ParseTuple(args, "y*", &data)) return NULL;
    unsigned long long expected = ZSTD_getFrameContentSize(data.buf, data.len);
    size_t limit = 384u << 20;
    size_t cap = expected == ZSTD_CONTENTSIZE_UNKNOWN ? 65536 : (size_t)expected;
    if (expected == ZSTD_CONTENTSIZE_ERROR || cap > limit) {
        PyBuffer_Release(&data); return PyErr_Format(PyExc_ValueError, "Invalid compressed mod resource");
    }
    ZSTD_DCtx *ctx = ZSTD_createDCtx();
    PyObject *result = ctx ? PyBytes_FromStringAndSize(NULL, cap) : NULL;
    if (!ctx || !result) { ZSTD_freeDCtx(ctx); PyBuffer_Release(&data); return PyErr_NoMemory(); }
    ZSTD_inBuffer in = {data.buf, data.len, 0};
    size_t n = 1, used = 0;
    while (n) {
        ZSTD_outBuffer out = {PyBytes_AS_STRING(result), cap, used};
        size_t prior = in.pos;
        Py_BEGIN_ALLOW_THREADS
        n = ZSTD_decompressStream(ctx, &out, &in);
        Py_END_ALLOW_THREADS
        if (ZSTD_isError(n) || (n && prior == in.pos && out.pos == used && used < cap)) break;
        used = out.pos;
        if (n && used == cap) {
            if (cap >= limit) break;
            cap = cap ? (cap > limit/2 ? limit : cap*2) : 1;
            if (_PyBytes_Resize(&result, cap) < 0) break;
        }
    }
    ZSTD_freeDCtx(ctx);
    PyBuffer_Release(&data);
    if (!result) return NULL;
    if (n || in.pos != in.size) { Py_DECREF(result); return PyErr_Format(PyExc_ValueError, "Incomplete mod resource"); }
    if (_PyBytes_Resize(&result, used) < 0) return NULL;
    return result;
}

PyObject *smash_choose(PyObject *, PyObject *);
#ifdef OPENSMASH_GAME_PLAYER
PyObject *smash_mod_view(PyObject *, PyObject *);
PyObject *smash_mod_image(PyObject *, PyObject *);
#include "../../../runtime/ps5/live_skins.h"
#include "../../../runtime/ps5/mod_rules.h"
#include "../../../runtime/ps5/net_mods.h"
static int scan_net_mod(PyObject *entry, PyObject *walk, SsuNetMod *mod) {
    PyObject *root;
    if (!PyArg_ParseTuple(entry, "Us", &root, &mod->name)) return 0;
    PyObject *files = PyObject_CallOneArg(walk, root);
    if (!files) return 0;
    PyObject *it = PyObject_GetIter(files);
    Py_DECREF(files);
    if (!it) return 0;
    PyObject *pair;
    while ((pair = PyIter_Next(it))) {
        const char *path;
        long long size;
        int valid = PyArg_ParseTuple(pair, "sL", &path, &size) && size >= 0 &&
                    ssu_net_mod_file(mod, path, (uint64_t)size);
        Py_DECREF(pair);
        if (!valid) {
            if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "Invalid online mod file");
            break;
        }
    }
    Py_DECREF(it);
    if (PyErr_Occurred()) return 0;
    /* A completed walk may contain only excluded metadata. Desktop keeps
     * this folder in the JOIN list with a zero sum. Failed walks fail above. */
    return 1;
}

static PyObject *online_mods(PyObject *self, PyObject *args) {
    PyObject *entries, *walk;
    int patches;
    if (!PyArg_ParseTuple(args, "O!iO", &PyList_Type, &entries, &patches, &walk)) return NULL;
    Py_ssize_t n = PyList_GET_SIZE(entries);
    if (n > 4096) Py_RETURN_FALSE;
    SsuNetMod *roots = calloc((size_t)n + 1, sizeof *roots);
    if (!roots) return PyErr_NoMemory();
    for (Py_ssize_t i = 0; i < n; ++i) {
        if (!scan_net_mod(PyList_GET_ITEM(entries, i), walk, &roots[i])) {
            free(roots);
            return NULL;
        }
    }
    int ok = ssu_prepare_net_mods(roots, (int)n, patches);
    if (ok) {
        int files = 0;
        for (Py_ssize_t i = 0; i < n; i++) files += roots[i].files;
        opensmash_log("Online mod check verified %d folders, %d files", (int)n, files);
    }
    free(roots);
    return PyBool_FromLong(ok);
}
static PyObject *local_skins(PyObject *self, PyObject *arg) {
    if (!ssu_local_set() || !PyList_Check(arg) || PyList_GET_SIZE(arg) > SSU_MAX_SKINS) Py_RETURN_FALSE;
    Ps5Skin pairs[SSU_MAX_SKINS];
    size_t count = (size_t)PyList_GET_SIZE(arg);
    for (size_t i = 0; i < count; ++i) {
        PyObject *pair = PyList_GET_ITEM(arg, i);
        if (!PyTuple_Check(pair) || PyTuple_GET_SIZE(pair) != 2) Py_RETURN_FALSE;
        PyObject *a = PyTuple_GET_ITEM(pair,0), *b = PyTuple_GET_ITEM(pair,1);
        if (!PyBytes_Check(a) || !PyBytes_Check(b) || PyBytes_GET_SIZE(a) != PyBytes_GET_SIZE(b)) Py_RETURN_FALSE;
        pairs[i] = (Ps5Skin){(const uint8_t *)PyBytes_AS_STRING(a), (const uint8_t *)PyBytes_AS_STRING(b),
                              (size_t)PyBytes_GET_SIZE(a)};
    }
    return PyBool_FromLong(ps5_publish_skins(pairs,count));
}
#endif
PyObject *smash_rar_visit(PyObject *, PyObject *);
PyObject *smash_mod_7z(PyObject *, PyObject *);
PyObject *smash_mod_members(PyObject *, PyObject *);
PyObject *smash_unpack_member(PyObject *, PyObject *);
PyObject *smash_get_json(PyObject *, PyObject *);
PyObject *smash_post_account(PyObject *, PyObject *);
PyObject *smash_download(PyObject *, PyObject *);
PyObject *smash_signin_start(PyObject *, PyObject *);
PyObject *smash_region_times(PyObject *, PyObject *);
PyObject *smash_signin_poll(PyObject *, PyObject *);
PyObject *smash_signin_cancel(PyObject *, PyObject *);
#ifdef SSU_CONSOLE_BUILD
PyObject *ssu_submit_lift(PyObject *, PyObject *);
PyObject *ssu_finish_lift(PyObject *, PyObject *);
PyObject *ssu_next_lift(PyObject *, PyObject *);

/* The isolated translator needs the frozen console rules and a stateless
 * digest. Do not import the main interpreter's device and service bindings. */
int ssu_lift_io(void) {
    static PyMethodDef methods[] = {{"sha256",sha256,METH_O,NULL},{NULL}};
    PyObject *m = PyImport_AddModule("_opensmash_io");
    return m ? PyModule_AddFunctions(m, methods) : -1;
}
#endif

static PyMethodDef functions[] = {
#ifdef OPENSMASH_GAME_PLAYER
    {"mod_view",smash_mod_view,METH_VARARGS,NULL}, {"mod_image",smash_mod_image,METH_VARARGS,NULL},
    {"local_skins",local_skins,METH_O,NULL},
    {"online_mods",online_mods,METH_VARARGS,NULL},
#endif
    {"choose",smash_choose,METH_VARARGS,NULL}, {"http",smash_get_json,METH_VARARGS,NULL},
    {"zstd_compress",compress_mod,METH_VARARGS,NULL}, {"zstd_decompress",decompress_mod,METH_VARARGS,NULL},
    {"sort_hashes",sort_mod_hashes,METH_O,NULL},
    {"rar_visit",smash_rar_visit,METH_VARARGS,NULL},
    {"mod_7z",smash_mod_7z,METH_VARARGS,NULL}, {"mod_members",smash_mod_members,METH_O,NULL},
    {"unpack_member",smash_unpack_member,METH_VARARGS,NULL},
    {"account_post",smash_post_account,METH_VARARGS,NULL}, {"download",smash_download,METH_VARARGS,NULL},
    {"signin_start",smash_signin_start,METH_NOARGS,NULL}, {"signin_poll",smash_signin_poll,METH_NOARGS,NULL},
    {"signin_cancel",smash_signin_cancel,METH_NOARGS,NULL},
    {"region_times",smash_region_times,METH_NOARGS,NULL},
    {"size",file_size,METH_VARARGS,NULL}, {"read",file_read,METH_VARARGS,NULL},
    {"store_cache_block",store_cache_block,METH_VARARGS,NULL},
    {"log",message,METH_VARARGS,NULL}, {"sha256",sha256,METH_O,NULL},
    {"file_sha256",file_sha256,METH_VARARGS,NULL},
#ifndef OPENSMASH_GAME_PLAYER
    {"save_entry",save_entry,METH_VARARGS,NULL},
#endif
#ifdef SSU_CONSOLE_BUILD
    {"link_player",ssu_link_player,METH_O,NULL},
    {"compiler_workers",ssu_compiler_workers,METH_NOARGS,NULL},
    {"compiler_window",ssu_compiler_window,METH_NOARGS,NULL},
    {"wait_compiled",ssu_wait_compiled,METH_O,NULL},
    {"submit_lift",ssu_submit_lift,METH_VARARGS,NULL},
    {"finish_lift",ssu_finish_lift,METH_O,NULL},
    {"next_lift",ssu_next_lift,METH_VARARGS,NULL},
    {"submit_unit",ssu_submit_unit,METH_VARARGS,NULL},
    {"finish_unit",ssu_finish_unit,METH_O,NULL},
#endif
#if !defined(OPENSMASH_GAME_PLAYER) || defined(SSU_CONSOLE_BUILD)
    {"compile_unit",opensmash_compile_python,METH_VARARGS,NULL},
    {"link_objects",opensmash_link_python,METH_O,NULL},
    {"link_fighter",opensmash_link_fighter_python,METH_O,NULL},
#endif
    {"aes128",opensmash_aes128,METH_VARARGS,NULL},
    {"write_atomic",write_atomic_file,METH_VARARGS,NULL},
    {"open_7z_card",opensmash_open_card,METH_VARARGS,NULL}, {"read_7z_card",opensmash_read_card,METH_VARARGS,NULL},
    {"zstd_prefix",zstd_prefix,METH_VARARGS,NULL}, {"zstd_table",zstd_table,METH_VARARGS,NULL},
    {"progress",progress,METH_VARARGS,NULL}, {NULL,NULL,0,NULL}
};
static PyModuleDef files = {PyModuleDef_HEAD_INIT, "_opensmash_io", NULL, -1, functions};
PyObject *PyInit__opensmash_io(void) { return PyModule_Create(&files); }
