/* RAR reader for the mod installer. All names and destinations are checked by
 * service_mods. libarchive only supplies bytes, never filesystem operations. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <archive.h>
#include <archive_entry.h>
#include <stdint.h>
#include <stdio.h>

typedef struct { FILE *fp; unsigned char in[65536], out[65536]; } RarStream;

static la_ssize_t rar_read(struct archive *a, void *opaque, const void **p) {
    RarStream *s = opaque;
    (void)a;
    *p = s->in;
    size_t n = fread(s->in, 1, sizeof s->in, s->fp);
    return ferror(s->fp) ? -1 : (la_ssize_t)n;
}

static int copy_entry(struct archive *a, RarStream *s, int64_t left, PyObject *dst) {
    for (;;) {
        la_ssize_t n = archive_read_data(a, s->out, sizeof s->out);
        if (n < 0 || n > left || (!n && left)) {
            PyErr_SetString(PyExc_ValueError, "RAR member is damaged or has an unexpected size.");
            return 0;
        }
        if (!n) return 1;
        PyObject *w = PyObject_CallMethod(dst, "write", "y#", (char *)s->out, (Py_ssize_t)n);
        if (!w) return 0;
        Py_ssize_t count = PyLong_AsSsize_t(w);
        Py_DECREF(w);
        if (count != n) {
            if (!PyErr_Occurred()) PyErr_SetString(PyExc_OSError, "Could not save a RAR member.");
            return 0;
        }
        left -= n;
    }
}

/* visit(name, size) -> None to skip or an exclusive file owned by the caller.
 * Reopen for a single sequential extraction after the manifest is approved,
 * including solid RAR5 files that share a dictionary across entries. */
PyObject *smash_rar_visit(PyObject *self, PyObject *args) {
    const char *path;
    PyObject *visit;
    if (!PyArg_ParseTuple(args, "sO", &path, &visit)) return NULL;
    RarStream *s = PyMem_Malloc(sizeof *s);
    if (!s) return PyErr_NoMemory();
    s->fp = fopen(path, "rb");
    if (!s->fp) {
        PyMem_Free(s);
        return PyErr_SetFromErrno(PyExc_OSError);
    }
    struct archive *a = archive_read_new();
    struct archive_entry *e;
    int count = 0, ok = 0, rc;
    int64_t total = 0;
    if (!a || archive_read_support_format_rar(a) != ARCHIVE_OK ||
        archive_read_support_format_rar5(a) != ARCHIVE_OK ||
        archive_read_open(a, s, NULL, rar_read, NULL) != ARCHIVE_OK) goto done;
    while ((rc = archive_read_next_header(a, &e)) == ARCHIVE_OK) {
        if (++count > 16000 || archive_entry_is_encrypted(e) ||
            archive_entry_hardlink(e) || archive_entry_symlink(e)) goto done;
        if (archive_entry_filetype(e) == AE_IFDIR) continue;
        int64_t size = archive_entry_size(e);
        if (archive_entry_filetype(e) != AE_IFREG || !archive_entry_size_is_set(e) ||
            size < 0 || size > (384LL << 20) || (total += size) > (2LL << 30)) goto done;
        const char *name = archive_entry_pathname_utf8(e);
        if (!name) name = archive_entry_pathname(e);
        if (!name || !*name) goto done;
        PyObject *dst = PyObject_CallFunction(visit, "sL", name, (long long)size);
        if (!dst) goto done;
        int copied = dst == Py_None ? archive_read_data_skip(a) == ARCHIVE_OK :
                                     copy_entry(a, s, size, dst);
        Py_DECREF(dst);
        if (!copied) goto done;
    }
    ok = count && rc == ARCHIVE_EOF && archive_read_has_encrypted_entries(a) <= 0;
done:
    if (a) archive_read_free(a);
    fclose(s->fp);
    PyMem_Free(s);
    if (!ok) {
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError,
            "Cannot read this RAR. Use a complete, unencrypted, single-volume archive.");
        return NULL;
    }
    Py_RETURN_NONE;
}
