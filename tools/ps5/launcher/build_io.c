/* CPython bindings to the PS5 app's in-process Clang, LLD and FFmpeg libraries. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#if !defined(OPENSMASH_GAME_PLAYER) || defined(SSU_CONSOLE_BUILD)
void opensmash_log(const char *, ...);
void *opensmash_compile_unit(const char *, size_t, size_t *, int, int);
void lld_mem_input(const char *, const void *, size_t);
void lld_mem_output(const char *);
void *lld_take_output(const char *, size_t *);
void lld_mem_clear(void);
int lld_link(const char *const *, int, char **);

static PyObject *owned_bytes(void *data, size_t size) {
    PyObject *result = PyBytes_FromStringAndSize(data, (Py_ssize_t)size);
    free(data);
    return result;
}

PyObject *opensmash_compile_python(PyObject *self, PyObject *args) {
    const char *source;
    Py_ssize_t length;
    int cpp = 0, compact = 0;
    if (!PyArg_ParseTuple(args, "s#|pp", &source, &length, &cpp, &compact)) return NULL;
    size_t size = 0;
    void *object = opensmash_compile_unit(source, (size_t)length, &size, cpp, compact);
    if (!object) return PyErr_Format(PyExc_RuntimeError, "PS5 Clang could not compile the boot unit");
    return owned_bytes(object, size);
}

static PyObject *link_objects(PyObject *objects, int fighter_library) {
    if (!PyList_Check(objects)) return PyErr_Format(PyExc_TypeError, "Expected a list of objects");
    Py_ssize_t count = PyList_Size(objects);
    if (count < 1 || count > 512) return PyErr_Format(PyExc_ValueError, "Invalid link input count");
    const char *output = fighter_library == 2 ? "/br/ssu.so" : fighter_library ? "/br/fighter.so" : "/br/startup.o";
    const char *args[544] = {"--threads=1", "-m", "elf_x86_64", "-o", output};
    int argc = 5;
    char paths[512][24];
    lld_mem_clear();
    if (fighter_library == 2) {
        /* LLD's -T and --version-script search for physical files before
         * opening them. A positional script goes through the same memory
         * input path as the objects. Its bytes stay alive through lld_link. */
        static const char script[] =
            "VERSION { { global: rt_game_tables; ssu_eh_start; local: *; }; }\n"
            "SECTIONS { ssu_eh_start = ADDR(.eh_frame); } INSERT AFTER .eh_frame;\n";
        lld_mem_input("/br/player.ld", script, sizeof script - 1);
        args[argc++] = "-shared";
        args[argc++] = "-Bsymbolic";
        args[argc++] = "--gc-sections";
        args[argc++] = "--eh-frame-hdr";
        args[argc++] = "-z";
        args[argc++] = "max-page-size=0x4000";
        args[argc++] = "-s";
        args[argc++] = "--hash-style=both";
        args[argc++] = "/br/player.ld";
    } else if (fighter_library) {
        static const char exports[] = "VERSION { { global: opensmash_fighter; local: *; }; }\n";
        lld_mem_input("/br/fighter.map", exports, sizeof(exports) - 1);
        args[argc++] = "-shared";
        args[argc++] = "-Bsymbolic";
        args[argc++] = "--gc-sections";
        args[argc++] = "--no-undefined";
        args[argc++] = "/br/fighter.map";
    } else {
        args[argc++] = "-r";
    }
    for (Py_ssize_t i = 0; i < count; i++) {
        PyObject *input = PyList_GET_ITEM(objects, i);
        if (!PyBytes_Check(input)) {
            lld_mem_clear();
            return PyErr_Format(PyExc_TypeError, "Expected a compiled ELF object");
        }
        snprintf(paths[i], sizeof paths[i], "/br/unit%u.o", (unsigned)i);
        args[argc++] = paths[i];
        lld_mem_input(paths[i], PyBytes_AS_STRING(input), (size_t)PyBytes_GET_SIZE(input));
    }
    lld_mem_output(output);
    char *messages = NULL;
    int rc = lld_link(args, argc, &messages);
    if (messages && *messages) opensmash_log("Linker emitted a diagnostic");
    free(messages);
    size_t size = 0;
    void *obj = rc == 0 ? lld_take_output(output, &size) : NULL;
    lld_mem_clear();
    if (!obj) return PyErr_Format(PyExc_RuntimeError, "PS5 LLD could not link the game objects (%d)", rc);
    return owned_bytes(obj, size);
}

PyObject *opensmash_link_python(PyObject *self, PyObject *objects) { return link_objects(objects, 0); }
PyObject *opensmash_link_fighter_python(PyObject *self, PyObject *objects) { return link_objects(objects, 1); }
PyObject *ssu_link_player(PyObject *self, PyObject *objects) { return link_objects(objects, 2); }
#endif

/* Public libavutil interfaces. The console toolchain distributes its static library. */
struct AVAES;
struct AVAESCTR;
struct AVAES *av_aes_alloc(void);
int av_aes_init(struct AVAES *, const uint8_t *, int, int);
void av_aes_crypt(struct AVAES *, uint8_t *, const uint8_t *, int, uint8_t *, int);
void av_free(void *);
struct AVAESCTR *av_aes_ctr_alloc(void);
int av_aes_ctr_init(struct AVAESCTR *, const uint8_t *);
void av_aes_ctr_set_full_iv(struct AVAESCTR *, const uint8_t *);
void av_aes_ctr_crypt(struct AVAESCTR *, uint8_t *, const uint8_t *, int);
void av_aes_ctr_free(struct AVAESCTR *);

PyObject *opensmash_aes128(PyObject *self, PyObject *args) {
    const char *key, *input;
    Py_ssize_t keylen, len;
    int decrypt;
    PyObject *iv;
    if (!PyArg_ParseTuple(args, "y#y#pO", &key, &keylen, &input, &len, &decrypt, &iv)) return NULL;
    if (keylen != 16 || len > INT_MAX || (iv == Py_None ? len % 16 != 0 :
            (!PyBytes_Check(iv) || PyBytes_GET_SIZE(iv) != 16)))
        return PyErr_Format(PyExc_ValueError, "Invalid archive AES input");
    PyObject *out = PyBytes_FromStringAndSize(NULL, len);
    if (!out) return NULL;
    uint8_t *data = (uint8_t *)PyBytes_AS_STRING(out);
    int rc = -1;
    if (iv == Py_None) {
        struct AVAES *ctx = av_aes_alloc();
        if (ctx) {
            rc = av_aes_init(ctx, (const uint8_t *)key, 128, decrypt);
            if (rc == 0) av_aes_crypt(ctx, data, (const uint8_t *)input, (int)(len / 16), NULL, decrypt);
            av_free(ctx);
        }
    } else {
        struct AVAESCTR *ctx = av_aes_ctr_alloc();
        if (ctx) {
            rc = av_aes_ctr_init(ctx, (const uint8_t *)key);
            if (rc == 0) {
                av_aes_ctr_set_full_iv(ctx, (const uint8_t *)PyBytes_AS_STRING(iv));
                av_aes_ctr_crypt(ctx, data, (const uint8_t *)input, (int)len);
            }
            av_aes_ctr_free(ctx);
        }
    }
    if (rc != 0) { Py_DECREF(out); return PyErr_Format(PyExc_RuntimeError, "Archive AES setup failed"); }
    return out;
}
