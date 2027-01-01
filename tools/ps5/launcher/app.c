#include <Python.h>
#include "screen.h"
#include <errno.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <ps5platform/heap.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include "../../../runtime/ps5/session_log.h"

#ifndef SSU_PLAYER_DIR
#define SSU_PLAYER_DIR "/data/opensmash/build/13.0.5/player"
#endif

int opensmash_cpu_check(void);
PyObject *PyInit_pyexpat(void);
PyObject *PyInit__opensmash_io(void);
PyObject *PyInit_zlib(void);
PyObject *PyInit_binascii(void);
PyObject *PyInit_math(void);
void opensmash_services_pad(int);
extern const struct _frozen opensmash_modules[];
int sceUserServiceInitialize(const void *);
int sceUserServiceGetInitialUser(int *);
int scePadInit(void);
int scePadOpen(int, int, int, const void *);
int scePadReadState(int, void *);
#ifdef OPENSMASH_PRIVATE_STARTUP_CHECK
void boot_open_gamepads(void);
int scePadGetHandle(int, int, int);
#endif
int scePadClose(int);

int brp_python_isatty(int fd) { (void)fd; errno = ENOTTY; return 0; }

/* OpenSmash's x86-64 target uses SSE for floating point. The SDK headers use
 * the FreeBSD FLT_ROUNDS interface in CPython's decimal conversion. */
int __flt_rounds(void) {
    static const int c_modes[] = {1, 3, 2, 0};
    unsigned mxcsr;
    __asm__ volatile("stmxcsr %0" : "=m"(mxcsr));
    return c_modes[(mxcsr >> 13) & 3];
}

static FILE *logfile;
#ifdef OPENSMASH_PRIVATE_STARTUP_CHECK
const char *opensmash_check_startup(const char *path);
#include "gpu_vulkan.h"
#endif
#ifdef OPENSMASH_GAME_PLAYER
#include "../../../runtime/ps5/roster.h"
#include "../../../runtime/ps5/services.h"
#include "../../../runtime/ps5/stock_image.h"
#include "resource_trace.h"
int opensmash_player_main(int argc, char **argv);
uint64_t rt_now_ns(void);
static int time_resource_reads;
static int online_play;

/* Use the title's own FILE objects for the PC player's console output. The
 * launcher can start with no inherited host streams when opened from Home. */
FILE *__wrap___stdoutp, *__wrap___stderrp;
static FILE *player_metrics, *player_events;

int __wrap_fprintf(FILE *stream, const char *format, ...) {
    va_list args;
    va_start(args, format);
    if (stream && stream == __wrap___stderrp && player_metrics && ssu_performance_format(format))
        stream = player_metrics;
    int count = vfprintf(stream, format, args);
    va_end(args);
    return count;
}

int __wrap_printf(const char *format, ...) {
    va_list args;
    va_start(args, format);
    int count = vfprintf(__wrap___stdoutp, format, args);
    va_end(args);
    return count;
}

int __wrap_puts(const char *s) {
    return fputs(s, __wrap___stdoutp) == EOF ? EOF : fputc('\n', __wrap___stdoutp);
}

int __wrap_putchar(int c) { return fputc(c, __wrap___stdoutp); }
#endif
#if defined(OPENSMASH_GAME_PLAYER) || defined(OPENSMASH_PRIVATE_STARTUP_CHECK)
#include "../../../runtime/ps5/romfs.h"
#endif
void opensmash_log(const char *format, ...) {
    if (!logfile) return;
    va_list ap;
    va_start(ap, format);
    vfprintf(logfile, format, ap);
    va_end(ap);
    fputc('\n', logfile);
    fflush(logfile);
}

static int start_python(void) {
    /* PS5 open() accepts O_CLOEXEC. Its fcntl(F_GETFD) returns EINVAL, which
     * makes CPython close the successfully opened file while probing support. */
    extern int _Py_open_cloexec_works;
    _Py_open_cloexec_works = 1;
    if (PyImport_AppendInittab("pyexpat", PyInit_pyexpat) < 0) return -1;
    if (PyImport_AppendInittab("_opensmash_io", PyInit__opensmash_io) < 0) return -1;
    if (PyImport_AppendInittab("zlib", PyInit_zlib) < 0 ||
        PyImport_AppendInittab("binascii", PyInit_binascii) < 0 ||
        PyImport_AppendInittab("math", PyInit_math) < 0) return -1;
    PyImport_FrozenModules = opensmash_modules;
    PyConfig cfg;
    PyConfig_InitIsolatedConfig(&cfg);
    cfg.install_signal_handlers = cfg.write_bytecode = cfg.site_import = cfg.user_site_directory = 0;
    cfg.parse_argv = cfg.configure_c_stdio = 0;
    cfg.use_hash_seed = 1;
    cfg.hash_seed = 1;
    cfg.module_search_paths_set = 1;
    PyStatus status = PyConfig_SetString(&cfg, &cfg.program_name, L"/app0/eboot.bin");
    /* Directory entries come from the console, independent of the C locale. */
    if (!PyStatus_Exception(status)) status = PyConfig_SetString(&cfg, &cfg.filesystem_encoding, L"utf-8");
    if (!PyStatus_Exception(status)) status = PyConfig_SetString(&cfg, &cfg.filesystem_errors, L"surrogateescape");
    wchar_t **roots[] = {&cfg.prefix, &cfg.exec_prefix, &cfg.base_prefix, &cfg.base_exec_prefix,
                         &cfg.stdlib_dir, &cfg.home};
    for (unsigned i = 0; i < sizeof(roots)/sizeof(*roots) && !PyStatus_Exception(status); ++i)
        status = PyConfig_SetString(&cfg, roots[i], L"/app0");
    if (!PyStatus_Exception(status)) status = PyConfig_SetString(&cfg, &cfg.executable, L"/app0/eboot.bin");
    if (!PyStatus_Exception(status)) status = PyConfig_SetString(&cfg, &cfg.base_executable, L"/app0/eboot.bin");
    if (!PyStatus_Exception(status)) status = PyWideStringList_Append(&cfg.argv, L"/app0/eboot.bin");
    if (!PyStatus_Exception(status)) status = Py_InitializeFromConfig(&cfg);
    int failed = PyStatus_Exception(status);
    if (failed) opensmash_log("Interpreter initialization failed");
    PyConfig_Clear(&cfg);
    return failed ? -1 : 0;
}

static int log_python_error(void) {
    PyObject *e = PyErr_GetRaisedException();
    if (!e) return 0;
    int os_error = 0;
    if (PyErr_GivenExceptionMatches(e, PyExc_OSError)) {
        PyObject *code = PyObject_GetAttrString(e, "errno");
        long value = code && PyLong_Check(code) ? PyLong_AsLong(code) : 0;
        if (value > 0 && value < 4096) os_error = (int)value;
        Py_XDECREF(code);
        PyErr_Clear();
    }
    PyObject *trace = PyException_GetTraceback(e);
    while (trace && PyTraceBack_Check(trace)) {
        PyTracebackObject *tb = (PyTracebackObject *)trace;
        PyCodeObject *code = PyFrame_GetCode(tb->tb_frame);
        if (code) {
            opensmash_log("Frame %s at line %d", PyUnicode_AsUTF8(code->co_name), PyFrame_GetLineNumber(tb->tb_frame));
            Py_DECREF(code);
        }
        PyObject *next = Py_XNewRef((PyObject *)tb->tb_next);
        Py_DECREF(trace); trace = next;
    }
    Py_XDECREF(trace);
    /* Exceptions can contain entire local paths, URLs or server responses. */
    opensmash_log("Exception type: %s", Py_TYPE(e)->tp_name);
    if (os_error) opensmash_log("OS error number: %d", os_error);
    Py_DECREF(e);
    PyErr_Clear();
    return os_error;
}

#if defined(OPENSMASH_GAME_PLAYER) || defined(OPENSMASH_PRIVATE_STARTUP_CHECK)
/* The game supplies the original NRO and matches it to its compiled module. */
#ifdef OPENSMASH_GAME_PLAYER
/* GIL held. Make one consistent copy for the renderer, including the
 * generation actually mounted, independently of next launch's switches. */
static int refresh_mod_list(void) {
    PyObject *module = PyImport_ImportModule("services");
    PyObject *snapshot = module ? PyObject_CallMethod(module, "settings_snapshot", "i", 1) : NULL;
    PyObject *entries;
    Ps5ModList list = {0};
    int ok = snapshot && PyArg_ParseTuple(snapshot, "iO!", &list.patches, &PyList_Type, &entries);
    if (ok) {
        list.installed = (int)PyList_GET_SIZE(entries);
        for (int i = 0; i < list.installed; ++i) {
            const char *title;
            int enabled, running, pending, status;
            if (!PyArg_ParseTuple(PyList_GET_ITEM(entries, i), "spppi", &title, &enabled, &running, &pending, &status)) {
                ok = 0;
                break;
            }
            list.enabled += enabled;
            list.running += running;
            list.pending += pending;
            if (i >= PS5_MOD_PREVIEW) continue;
            snprintf(list.mods[i].title, sizeof list.mods[i].title, "%s", title);
            list.mods[i].enabled = enabled;
            list.mods[i].running = running;
            list.mods[i].status = pending ? SSU_MOD_EDIT : status;
        }
    }
    if (ok) ps5_publish_mods(&list);
    else log_python_error();
    Py_XDECREF(snapshot);
    Py_XDECREF(module);
    return ok;
}

static int game_service(const char *page, int index) {
    opensmash_log("Service opened: %s", page);
    PyGILState_STATE gil = PyGILState_Ensure();
    PyObject *module = PyImport_ImportModule("services");
    PyObject *result = module ? PyObject_CallMethod(module, "in_game", "si", page, index) : NULL;
    int ok = result && PyObject_IsTrue(result) == 1;
    if (PyErr_Occurred()) {
        /* Never include account responses or browser URLs in diagnostics. */
        opensmash_log("In-game service %s failed", page);
        PyErr_Clear();
    }
    Py_XDECREF(result);
    Py_XDECREF(module);
    refresh_mod_list();
    PyGILState_Release(gil);
    opensmash_log("Service closed: %s, result %d", page, ok);
    return ok;
}

static int unlock_game_roster(void *save, size_t size) {
    PyGILState_STATE gil = PyGILState_Ensure();
    PyObject *module = PyImport_ImportModule("addons");
    PyObject *view = module ? PyMemoryView_FromMemory(save, (Py_ssize_t)size, PyBUF_WRITE) : NULL;
    PyObject *result = view ? PyObject_CallMethod(module, "unlock_live_roster", "Os", view, getenv("SSBU_DATA_ROOT")) : NULL;
    int added = result ? (int)PyLong_AsLong(result) : -1;
    if (PyErr_Occurred()) { log_python_error(); added = -1; }
    Py_XDECREF(result);
    Py_XDECREF(view);
    Py_XDECREF(module);
    PyGILState_Release(gil);
    return added;
}

static int prepare_mod_files(int finished) {
    PyGILState_STATE gil = PyGILState_Ensure();
    PyObject *module = PyImport_ImportModule("skyline_callbacks");
    PyObject *result = module ? PyObject_CallMethod(module, finished ? "finish" : "begin", NULL) : NULL;
    int ok = result != NULL;
    if (!ok) log_python_error();
    Py_XDECREF(result);
    Py_XDECREF(module);
    PyGILState_Release(gil);
    return ok;
}

static int prepare_game_nro(void *image, const char *name, const char *id, uint64_t base,
                            size_t image_size, const void *raw, size_t raw_size) {
    opensmash_log("Preparing game module (%zu bytes)", raw_size);
    const char *error = ssu_stock_image(image, image_size, raw, raw_size, id, base);
    opensmash_log(error ? "Game module preparation failed" : "Game module prepared");
    return !error;
}
#endif
static int read_player_files(void *source, uint64_t offset, void *dst, size_t size) {
#ifdef OPENSMASH_GAME_PLAYER
    const size_t total = size;
    const uint64_t begin = offset;
    uint64_t start = rt_now_ns();
    struct ssu_pending *pending = ssu_begin_read(start, offset, size);
#endif
    PyGILState_STATE gil = PyGILState_Ensure();
#ifdef OPENSMASH_GAME_PLAYER
    ssu_read_acquired(pending);
    uint64_t acquired = time_resource_reads ? rt_now_ns() : 0;
#endif
    unsigned char *out = dst;
    int ok = 1;
    while (size) {
        size_t take = size < (1u << 20) ? size : (1u << 20);
        PyObject *data = PyObject_CallFunction((PyObject *)source, "Kn", (unsigned long long)offset, (Py_ssize_t)take);
        ok = data && PyBytes_Check(data) && PyBytes_GET_SIZE(data) == (Py_ssize_t)take;
        if (ok) memcpy(out, PyBytes_AS_STRING(data), take);
        Py_XDECREF(data);
        if (!ok) {
            opensmash_log("Game resource read failed at byte %llu", (unsigned long long)offset);
            log_python_error();
            break;
        }
        out += take;
        offset += take;
        size -= take;
    }
#ifdef OPENSMASH_GAME_PLAYER
    uint64_t completed = rt_now_ns();
    ssu_record_read(completed, begin, total, ok);
    ssu_end_read(pending);
#endif
    PyGILState_Release(gil);
#ifdef OPENSMASH_GAME_PLAYER
    if (time_resource_reads) {
        uint64_t end = completed;
        if (end - start >= 100000000)
            opensmash_log("[ps5-perf] game-data read at %.3f s, %zu bytes in %.2f ms (%.2f ms waiting for Python)",
                          end / 1e9, total, (end - start) / 1e6, (acquired - start) / 1e6);
    }
#endif
    return ok;
}

#ifdef OPENSMASH_GAME_PLAYER
/* Held through unmount. The motion reader caches every successful bytes
 * object for the session, so native reads need neither the GIL nor more IO. */
static PyObject *motion_reader;
static const unsigned char *read_stock_motion(const char *relative, size_t *size) {
    const unsigned char *data = NULL;
    PyGILState_STATE gil = PyGILState_Ensure();
    PyObject *raw = PyObject_CallFunction(motion_reader, "s", relative);
    if (raw && PyBytes_Check(raw)) {
        *size = (size_t)PyBytes_GET_SIZE(raw);
        data = (const unsigned char *)PyBytes_AS_STRING(raw);
    }
    Py_XDECREF(raw);
    if (PyErr_Occurred()) {
        PyErr_Clear();
        opensmash_log("Archive motion lookup failed validation or read");
    }
    PyGILState_Release(gil);
    return data;
}

static void load_mod_ranges(PyObject *fs, uint64_t bytes) {
    ssu_mod_count = 0;
    PyObject *index = PyObject_GetAttrString(fs, "mod_read_ranges");
    if (index && PyTuple_Check(index) && PyTuple_GET_SIZE(index) <= SSU_MOD_RANGES) {
        for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(index); ++i) {
            PyObject *row = PyTuple_GET_ITEM(index, i);
            if (!PyTuple_Check(row) || PyTuple_GET_SIZE(row) != 5) {
                ssu_mod_count = 0;
                break;
            }
            uint64_t v[5];
            for (int j = 0; j < 5; ++j)
                v[j] = PyLong_AsUnsignedLongLong(PyTuple_GET_ITEM(row, j));
            if (PyErr_Occurred() || v[0] >= v[1] || v[1] > bytes ||
                v[2] > 65535 || v[3] > SSU_MOD_RANGES || v[4] > 7 ||
                (!!v[2] != !!v[3]) || (!!v[2] != !!v[4]) ||
                (i && v[0] < ssu_mod_ranges[i-1].end)) {
                ssu_mod_count = 0;
                break;
            }
            ssu_mod_ranges[ssu_mod_count++] = (struct ssu_mod_range){
                v[0], v[1], (unsigned)v[2], (unsigned)v[3], (unsigned)v[4]};
        }
    }
    Py_XDECREF(index);
    PyErr_Clear();
}

static void load_stage_ranges(PyObject *fs, uint64_t bytes) {
    ssu_range_count = 0;
    PyObject *ranges = PyObject_GetAttrString(fs, "stage_ranges");
    /* Wrappers can rebuild the tuple index as a list. Accept either form
     * without materializing arbitrary iterables on the launch thread. */
    if (ranges && (PyTuple_Check(ranges) || PyList_Check(ranges))
        && PySequence_Fast_GET_SIZE(ranges) <= SSU_STAGE_RANGES) {
        for (Py_ssize_t i = 0; i < PySequence_Fast_GET_SIZE(ranges); ++i) {
            PyObject *row = PySequence_Fast_GET_ITEM(ranges, i);
            if ((!PyTuple_Check(row) && !PyList_Check(row)) || PySequence_Fast_GET_SIZE(row) != 3) {
                ssu_range_count = 0;
                break;
            }
            unsigned long long begin = PyLong_AsUnsignedLongLong(PySequence_Fast_GET_ITEM(row, 0));
            unsigned long long end = PyLong_AsUnsignedLongLong(PySequence_Fast_GET_ITEM(row, 1));
            unsigned long long kind = PyLong_AsUnsignedLongLong(PySequence_Fast_GET_ITEM(row, 2));
            if (PyErr_Occurred() || begin >= end || end > bytes || !kind || kind > SSU_STAGE_MIXED
                || (i && begin < ssu_ranges[i-1].end)) {
                ssu_range_count = 0;
                break;
            }
            ssu_ranges[ssu_range_count++] = (struct ssu_stage_range){begin, end, (unsigned)kind};
        }
    }
    Py_XDECREF(ranges);
    PyErr_Clear(); /* Optional on stock images and pre-index selections. */
}

static void log_resource_read(const char *label, struct ssu_resource_read r, uint64_t now) {
    if (!r.time) return;
    static const char *const types[] = {"unclassified", "stage", "stage effect", "stage UI", "patched stage UI", "mixed stage"};
    opensmash_log("Resource %s: %s, byte %llu, length %llu, %s, %llu ms ago",
                  label, types[r.kind], (unsigned long long)r.offset, (unsigned long long)r.bytes,
                  r.ok ? "ok" : "failed", (unsigned long long)(now > r.time ? (now - r.time) / 1000000 : 0));
}

static void log_recent_reads(void) {
    struct ssu_history h;
    int captured = ssu_read_snapshot(&h);
    uint64_t now = rt_now_ns();
    log_resource_read("on stopped worker", ssu_worker_last, now);
    if (!captured) return;
    opensmash_log("Resource history: %u reads, %u stage ranges indexed", h.count, ssu_range_count);
    log_resource_read("last stage overlap", h.last_stage, now);
    if (ssu_range_count) {
        opensmash_log("Stage reads: files=%u effects=%u UI=%u patch-UI=%u mixed=%u",
                      h.stage_reads[1], h.stage_reads[2], h.stage_reads[3], h.stage_reads[4], h.stage_reads[5]);
        if (h.last_stage.kind != 1) log_resource_read("last stage file", h.last_stage_file, now);
    }
    for (unsigned i = 0; i < h.count; ++i)
        log_resource_read("recent", h.reads[(h.next + SSU_READ_HISTORY - h.count + i) % SSU_READ_HISTORY], now);
}

static void startup_note(const char *message) {
    struct ps5_heap_stats heap = {0};
    ps5_heap_stats(&heap);
    opensmash_log("Player +%.3f s, heap %zu MiB, peak %zu MiB, fallbacks %llu: %s", (double)rt_now_ns() / 1e9,
                  heap.in_use_bytes >> 20, heap.peak_bytes >> 20, heap.libc_fallbacks, message);
    if (!strncmp(message, "the guest called svcBreak", 25) || !strncmp(message, "the guest aborted", 17)
        || !strcmp(message, "Guest trap") || !strcmp(message, "Resource open failed") || !strcmp(message, "Runtime stopped"))
        log_recent_reads();
    if (strstr(message, "frames presented") && (ssu_range_count || ssu_mod_count))
        ssu_load_sample(message, rt_now_ns(), opensmash_log);
    /* Only reviewed player milestones come here. Free-form guest output
     * and the launcher's status display are deliberately separate. */
    if (!strncmp(message, "Match watch sample=", sizeof("Match watch sample=")-1)) {
        struct ssu_wait w=ssu_read_wait();
        opensmash_log("Match IO active=%u reading=%u age_ms=%llu overflow=%u", (unsigned)w.count,
                      (unsigned)w.reading, (unsigned long long)(w.start?ssu_age_ms(rt_now_ns(),w.start):0),
                      (unsigned)w.overflow);
    }
    FILE *log = strstr(message, "frames presented") ? player_metrics : player_events;
    fprintf(log, "[status] %s\n", message);
    fflush(player_metrics);
    fflush(player_events);
}
#endif

static const char *run_mounted_player(PyObject *setup, const char **program) {
    const char *action = "Could not open game resources. See launch.log";
#ifdef OPENSMASH_GAME_PLAYER
    PyObject *entry_check = Py_False;
#else
    PyObject *entry_check = Py_True;
#endif
    PyObject *session = PyObject_CallMethod(setup, "player_filesystem", "sO", "/app0", entry_check);
    PyObject *fs = session ? PyObject_CallMethod(session, "__enter__", NULL) : NULL;
    if (fs) {
        PyObject *size = PyObject_GetAttrString(fs, "size");
        PyObject *read = size ? PyObject_GetAttrString(fs, "read") : NULL;
        uint64_t bytes = size ? PyLong_AsUnsignedLongLong(size) : 0;
        if (!PyErr_Occurred() && read && PyCallable_Check(read) && ps5_mount_romfs(read, bytes, read_player_files)) {
            *program = "Version 13.0.5 identified";
            opensmash_log("Native player mounted %llu bytes from the player's backup and update", (unsigned long long)bytes);
#ifdef OPENSMASH_GAME_PLAYER
            load_stage_ranges(fs, bytes);
            load_mod_ranges(fs, bytes);
            motion_reader = PyObject_GetAttrString(fs, "stock_motion");
            if (!motion_reader) PyErr_Clear();
            else if (PyCallable_Check(motion_reader)) ps5_stock_motion = read_stock_motion;
            opensmash_log("Load trace index: %u added ranges, %u stage ranges", ssu_mod_count, ssu_range_count);
            refresh_mod_list();
#endif
            Py_BEGIN_ALLOW_THREADS
#ifdef OPENSMASH_GAME_PLAYER
            ps5_loading_screen = player_loading_screen;
            ps5_prepare_nro = prepare_game_nro;
            ps5_startup_note = startup_note;
            ps5_mod_files = prepare_mod_files;
            ps5_unlock_roster = unlock_game_roster;
            char *player_dir = SSU_PLAYER_DIR;
#ifdef SSU_CONSOLE_BUILD
            extern int ssu_plugin_player(void);
            if (ssu_plugin_player()) player_dir = SSU_PLAYER_DIR "/skyline/dump/modules";
#endif
            char *args[] = {"OpenSmash", player_dir, "--status", "5",
                            online_play ? "--online" : NULL, NULL};
            int rc = opensmash_player_main(online_play ? 5 : 4, args);
            ps5_loading_screen = NULL;
            ps5_startup_note = NULL;
            opensmash_log("OpenSmash player returned %d", rc);
            open_screen();
            action = rc == 4 ? "Player startup failed. See launch.log and player.log" : "Game stopped. See player.log";
#ifdef SSU_CONSOLE_BUILD
            extern int ssu_player_memory_denied(void);
            if (rc == 4 && ssu_player_memory_denied()) {
                *program = "Player memory permission denied";
                action = "The build is intact. See the loader results in launch.log.";
            }
#endif
#else
            action = opensmash_check_startup("/app0/startup-check.img");
#endif
            Py_END_ALLOW_THREADS
            ps5_unmount_romfs();
#ifdef OPENSMASH_GAME_PLAYER
            Py_CLEAR(motion_reader);
#endif
        }
        log_python_error();
        Py_XDECREF(read);
        Py_XDECREF(size);
        PyObject *closed = PyObject_CallMethod(session, "__exit__", "OOO", Py_None, Py_None, Py_None);
        Py_XDECREF(closed);
        Py_DECREF(fs);
    }
    log_python_error();
    Py_XDECREF(session);
    return action;
}
#endif

static const char *progress_base, *progress_update;
void opensmash_build_progress(const char *message) {
    const char *step = !strncmp(message, "Opening ", 8) ? "Opening game files" :
                       !strncmp(message, "Checking ", 9) ? "Checking inputs" :
                       !strncmp(message, "Compiling ", 10) ? "Compiling modules" :
                       !strncmp(message, "Linking ", 8) ? "Linking" :
                       !strncmp(message, "Reading ", 8) ? "Reading resources" : "Preparing";
    static const char *previous;
    if (step != previous) opensmash_log("PS5 build: %s", step);
    previous = step;
    if (!progress_base || !progress_update) return;
    if (!strncmp(message, "Opening the verified update", 27))
        show_boot(BOOT_UPDATE, "Checking the game update");
    else if (!strncmp(message, "Checking supplied DLC", 21))
        show_boot(BOOT_DLC, "Checking add-ons");
    else if (!strcmp(message, "Checking your local game build"))
        show_boot(BOOT_VERIFY, "Verifying local game files");
    else
        show_boot(BOOT_BUILD, message);
}

#ifdef OPENSMASH_GAME_PLAYER
/* The compiler can publish a new overlay for a stage or a fighter's CSK
 * registrations. Capture the actual final selection once, before mounting. */
static void prepare_services(int pad) {
    opensmash_services_pad(pad);
    int account_user = -1;
    sceUserServiceGetInitialUser(&account_user);
    PyObject *services = PyImport_ImportModule("services");
    PyObject *mode = services ? PyObject_CallMethod(services, "home", "i", account_user) : NULL;
    int signed_in = mode && PyUnicode_Check(mode) && PyUnicode_CompareWithASCIIString(mode, "online") == 0;
    online_play = signed_in || (mode && PyUnicode_Check(mode) && PyUnicode_CompareWithASCIIString(mode, "ready") == 0);
    ps5_services_bind(game_service, signed_in);
    if (!mode) log_python_error();
    Py_XDECREF(mode);
    Py_XDECREF(services);
    opensmash_log("Launch selection: %s", signed_in ? "online" : online_play ? "offline until sign-in" : "local");
}
#endif

static void refresh(PyObject *setup, int pad) {
    PyObject *result = PyObject_CallMethod(setup, "inspect_inputs", "sO", "/app0", Py_False);
    const char *base, *update, *program;
    if (result && PyArg_ParseTuple(result, "sss", &base, &update, &program)) {
        opensmash_log("Finished checking game inputs");
        opensmash_log("Setup frame scanout: %d", show_boot(BOOT_UPDATE, "Checking the game update"));
        const char *action = pad >= 0 ? "Press X to rescan" : "Controller unavailable";
#if defined(OPENSMASH_GAME_PLAYER) || defined(OPENSMASH_PRIVATE_STARTUP_CHECK)
#ifdef SSU_CONSOLE_BUILD
        extern void ssu_stop_compilers(void);
        progress_base = base;
        progress_update = update;
        PyObject *linked = PyObject_CallMethod(setup, "console_player", "ss", base, update);
        ssu_stop_compilers();
        progress_base = progress_update = NULL;
        int ready = 0;
        if (!linked || !PyArg_ParseTuple(linked, "is", &ready, &action)) {
            int error = log_python_error();
            action = error == ENOSPC || error == EDQUOT
                ? "Storage full. Free space on the console and press X to resume."
                : "Local build interrupted. See launch.log";
        }
        if (ready) {
        /* Release unreachable build objects before starting the renderer. */
        PyGC_Collect();
        struct ps5_heap_stats after_build = {0};
        ps5_heap_stats(&after_build);
        opensmash_log("After build: title heap %zu MiB in use, peak %zu MiB, libc fallbacks %llu",
                      after_build.in_use_bytes >> 20, after_build.peak_bytes >> 20, after_build.libc_fallbacks);
#endif
#ifdef OPENSMASH_GAME_PLAYER
        prepare_services(pad);
#endif
        show_boot(BOOT_PLAY, "Starting the game");
        action = run_mounted_player(setup, &program);
#ifdef SSU_CONSOLE_BUILD
        }
#endif
#else
        progress_base = base;
        progress_update = update;
        PyObject *translated = PyObject_CallMethod(setup, "build_from_backup", "ss", base, update);
        progress_base = progress_update = NULL;
        if (!translated || !PyArg_ParseTuple(translated, "ss", &program, &action)) {
            log_python_error();
            action = "Local build interrupted. See launch.log";
        }
#endif
        struct ps5_heap_stats heap = {0};
        ps5_heap_stats(&heap);
        opensmash_log("Title heap peak %zu MiB, libc fallbacks %llu", heap.peak_bytes >> 20, heap.libc_fallbacks);
        opensmash_log("Result frame scanout: %d", show_screen(base, update, program, action));
#ifdef SSU_CONSOLE_BUILD
        Py_XDECREF(linked);
#endif
#if !defined(OPENSMASH_GAME_PLAYER) && !defined(OPENSMASH_PRIVATE_STARTUP_CHECK)
        Py_XDECREF(translated);
#endif
#ifdef OPENSMASH_PRIVATE_STARTUP_CHECK
        static int gpu_checked;
        if (!gpu_checked) {
            char gpu[512];
            gpu_checked = 1;
            opensmash_log("Checking the OpenSmash Vulkan device");
            int ready = vk_probe(NULL, gpu, sizeof gpu);
            opensmash_log("OpenSmash Vulkan device check %d: %s", ready, gpu);
        }
#endif
    } else {
        log_python_error();
        opensmash_log("Error frame scanout: %d", show_screen("Scan interrupted", "See launch.log for details", "Pending", "Check the backup folder, then reopen the app"));
    }
    Py_XDECREF(result);
}

/* Some mounts expose /app0 read-only. Keep all streams in one folder. */
static const char *open_log_folder(void) {
    const char *folders[] = {
        "/app0/SSU Log", "/data/homebrew/PPSA96505/SSU Log", "/data/SSU Log"
    };
    for (size_t i = 0; i < sizeof(folders) / sizeof(*folders); ++i) {
        const char *dir = folders[i];
        mkdir(dir, 0755);
        FILE *launch = ssu_session_log(dir, "launch.log");
        if (!launch) continue;
#ifdef OPENSMASH_GAME_PLAYER
        FILE *err = ssu_session_log(dir, "player.log");
        FILE *out = err ? ssu_session_log(dir, "player-stdout.log") : NULL;
        if (!out) {
            fprintf(launch, "Could not open player logs (errno %d). Trying next folder.\n", errno);
            if (err) fclose(err);
            fclose(launch);
            continue;
        }
        FILE *sink = ssu_discard_stream(dir);
        if (!sink) {
            fclose(out);
            fclose(err);
            fclose(launch);
            continue;
        }
        __wrap___stderrp = __wrap___stdoutp = sink;
        player_metrics = err;
        player_events = out;
#endif
        logfile = launch;
        return dir;
    }
    return NULL;
}

static void ensure_dlc_folder(void) {
    /* Updates that only replace the executable can omit the packaged folder. */
    if (mkdir("/app0/dlc", 0755) == 0 || errno == EEXIST) return;
    if (mkdir("/data/homebrew/PPSA96505/dlc", 0755) == 0 || errno == EEXIST) return;
    opensmash_log("Could not create dlc folder (errno %d). Scanning existing files.", errno);
}

int main(void) {
    mkdir("/data/opensmash", 0755);
    const char *log_dir = open_log_folder();
    if (!log_dir) return 1;
    opensmash_log("SSU " SSU_RELEASE ". Filtered diagnostics");
    ensure_dlc_folder();
#ifdef OPENSMASH_GAME_PLAYER
    /* Several game and renderer threads log through these streams. On PS5 an
     * unbuffered shader message can issue one disk write per character while
     * the renderer lock is held. The periodic status and fatal paths flush. */
    static char error_buffer[32768], output_buffer[8192];
    setvbuf(player_metrics, error_buffer, _IOFBF, sizeof error_buffer);
    setvbuf(player_events, output_buffer, _IOLBF, sizeof output_buffer);
    unsigned long long run = (unsigned long long)time(NULL);
    int recording = ps5_begin_reports(log_dir, run);
    opensmash_log("Run %llu, fault log %s", run, recording ? "ready" : "unavailable");
    fprintf(player_metrics, "SSU " SSU_RELEASE " run=%llu filtered metrics\n", run);
    fprintf(player_events, "SSU " SSU_RELEASE " run=%llu filtered events\n", run);
    fflush(player_metrics);
    fflush(player_events);
    opensmash_log("Player streams ready");
    const char *save_root = "/data/opensmash/build";
    time_resource_reads = access("/data/opensmash/performance.enabled", R_OK) == 0;
    const char *test_matches = "/data/opensmash/playtest/matches.txt";
    if (access(test_matches, R_OK) == 0) {
        save_root = "/data/opensmash/playtest";
        if (setenv("SSBU_DEBUG_MATCH_LIST", test_matches, 1)) {
            opensmash_log("Could not select the offline test matches (errno %d)", errno);
            return 1;
        }
        opensmash_log("Offline roster test using a separate save");
    }
    /* SSU_PLAYER_DIR in Python changes to the linked module directory.
     * Keep the menu and the relay on the same settings across both players. */
    if (setenv("SSU_CONFIG_ROOT", SSU_PLAYER_DIR, 1)) {
        opensmash_log("Could not set the shared configuration root (errno %d)", errno);
        return 1;
    }
    if (setenv("SSBU_DATA_ROOT", save_root, 1)) {
        opensmash_log("Could not set save folder (errno %d)", errno);
        return 1;
    }
    if (access("/data/opensmash/roster-report.enabled", R_OK) == 0)
        setenv("SSBU_CSS_LOG", "1", 1);
    if (access("/data/opensmash/input-trace.enabled", F_OK) == 0) {
        char trace[128];
        snprintf(trace, sizeof trace, "%s/input-trace.log", log_dir);
        if (setenv("SSBU_LAT_TRACE", trace, 1) != 0)
            opensmash_log("Could not enable the input trace (errno %d)", errno);
    }
    if (chdir("/data/opensmash") != 0)
        opensmash_log("Cannot set the player working directory (errno %d)", errno);
#endif
    int rc = open_screen();
    opensmash_log("VideoOut registration: %d", rc);
    if (rc < 0) { close_screen(); return 1; }
    opensmash_log("First frame scanout: %d", show_boot(BOOT_FILES, "Checking game files"));
    int user, pad = -1;
#ifdef OPENSMASH_PRIVATE_STARTUP_CHECK
    boot_open_gamepads();
    if (sceUserServiceGetInitialUser(&user) >= 0) pad = scePadGetHandle(user, 0, 0);
#else
    sceUserServiceInitialize(NULL);
    if (sceUserServiceGetInitialUser(&user) >= 0 && scePadInit() >= 0) pad = scePadOpen(user, 0, 0, NULL);
#endif
    rc = opensmash_cpu_check();
    opensmash_log("Native translated test failed cases (zero means pass): %d, pad available: %d", rc, pad >= 0);
    PyObject *setup = NULL, *check = NULL;
    if (rc == 0 && start_python() == 0) {
        setup = PyImport_ImportModule("launch_setup");
        if (setup) check = PyObject_CallMethod(setup, "translator_check", NULL);
        if (!check) log_python_error();
    }
    if (check) {
        opensmash_log("On-console OpenSmash ARM64 lifter completed");
        refresh(setup, pad);
    } else {
        opensmash_log("Initialization error frame scanout: %d", show_screen("Pending", "Pending", "Setup could not start", "See the app's launch.log for details"));
    }
    uint32_t previous = 0;
    for (;;) {
        usleep(33000);
        _Alignas(16) unsigned char sample[256] = {0};
        uint32_t buttons = 0;
        if (pad >= 0 && scePadReadState(pad, sample) >= 0) memcpy(&buttons, sample, sizeof(buttons));
        if (check && ((buttons & ~previous) & 0x4000)) refresh(setup, pad);
        previous = buttons;
    }
}
