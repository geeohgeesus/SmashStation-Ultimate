/* Bounded compile workers for the PS5 launcher. Only the setup thread owns
 * Python references, filesystem writes, progress displays and LLD. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#ifdef __PROSPERO__
#include <ps5platform/kernel.h>
#endif

#define MAX_WORKERS 10
#define MAX_TICKETS (MAX_WORKERS + MAX_WORKERS/2)
#define TICKET "ssu.compile.unit"
#define MIB (1024u * 1024u)
extern void *opensmash_compile_unit(const char *, size_t, size_t *, int, int);
extern void opensmash_log(const char *, ...);

typedef struct {
    char *source;
    size_t size, length;
    void *object;
    int cpp, compact, done, consumed;
} Unit;

static struct {
    pthread_mutex_t lock;
    pthread_cond_t work, completed;
    pthread_t threads[MAX_WORKERS];
    Unit *queue[MAX_TICKETS];
    int started, count, head, queued, stopping, outstanding, slots, wide;
    unsigned finished, busy, peak;
    uint64_t start_ms, sum_ms;
} pool = {
    .lock = PTHREAD_MUTEX_INITIALIZER,
    .work = PTHREAD_COND_INITIALIZER,
    .completed = PTHREAD_COND_INITIALIZER
};

static uint64_t millis(void) {
    struct timespec t = {0};
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint64_t)t.tv_sec*1000 + t.tv_nsec/1000000;
}

static void *compile_loop(void *arg) {
    (void)arg;
    pthread_mutex_lock(&pool.lock);
    for (;;) {
        while (!pool.queued && !pool.stopping) pthread_cond_wait(&pool.work, &pool.lock);
        if (!pool.queued) break;
        Unit *u = pool.queue[pool.head];
        pool.head = (pool.head+1) % MAX_TICKETS;
        --pool.queued;
        if (++pool.busy > pool.peak) pool.peak = pool.busy;
        pthread_mutex_unlock(&pool.lock);

        uint64_t begin = millis();
        u->object = opensmash_compile_unit(u->source,u->length,&u->size,u->cpp,u->compact);
        free(u->source);
        u->source = NULL;
        uint64_t elapsed = millis() - begin;

        pthread_mutex_lock(&pool.lock);
        --pool.busy;
        pool.sum_ms += elapsed;
        ++pool.finished;
        u->done = 1;
        pthread_cond_broadcast(&pool.completed);
    }
    pthread_mutex_unlock(&pool.lock);
    return NULL;
}

static int worker_count(void) {
    if (pool.started) return pool.count;
    unsigned cpus = MAX_WORKERS+1;
    uint64_t available = UINT64_C(8) << 30;
#ifdef __PROSPERO__
    int64_t offset = 0;
    size_t bytes = 0;
    uint64_t mask = 0;
    cpus = scePthreadGetaffinity(pthread_self(), &mask) == 0 ? __builtin_popcountll(mask) : 1;
    available = sceKernelAvailableDirectMemorySize(0, sceKernelGetDirectMemorySize(),
                    PS5_KERNEL_DIRECT_ALIGNMENT, &offset, &bytes) == 0 ? bytes : 0;
#endif
    /* Match BRPS64's headroom policy. Keep a CPU for the lifter and reserve
     * 1.5 GiB beyond the space already occupied by the loaded modules. */
    unsigned wanted = cpus > 1 ? cpus-1 : 1;
    if (wanted > MAX_WORKERS) wanted = MAX_WORKERS;
    while (wanted > 1 && available < (1536ULL + 512ULL*wanted)*MIB) --wanted;
    pool.started = 1;
    pool.start_ms = millis();
    pthread_attr_t attr;
    if (wanted > 1 && !pthread_attr_init(&attr)) {
        if (!pthread_attr_setstacksize(&attr,16u*MIB)) {
            while ((unsigned)pool.count < wanted &&
                   !pthread_create(&pool.threads[pool.count],&attr,compile_loop,NULL))
                ++pool.count;
        }
        pthread_attr_destroy(&attr);
    }
    /* Keep a short backlog to feed bursts of completions. An extra-large unit
     * is allowed alongside normal jobs only with another GiB in reserve. */
    pool.slots = pool.count + pool.count/2;
    pool.wide = available >= (2560ULL + 512ULL*pool.count)*MIB;
    opensmash_log("Compiler: %d workers, %u allowed CPUs, %llu MiB free at start, %d slots, wide %d",
                  pool.count, cpus, (unsigned long long)(available/MIB), pool.slots, pool.wide);
    return pool.count;
}

PyObject *ssu_compiler_workers(PyObject *self, PyObject *unused) {
    int count = worker_count();
    return PyLong_FromLong(count > 1 ? count : 1);
}

PyObject *ssu_compiler_window(PyObject *self, PyObject *unused) {
    worker_count();
    return Py_BuildValue("ii", pool.slots, pool.wide);
}

/* Only the Python setup thread owns/consumes these tickets. The workers
 * signal under pool.lock and never need the GIL to complete a job. */
PyObject *ssu_wait_compiled(PyObject *self, PyObject *args) {
    Py_ssize_t n = PyTuple_Size(args);
    Unit *units[MAX_TICKETS];
    if (n < 0) return NULL;
    if (!n || n > MAX_TICKETS)
        return PyErr_Format(PyExc_ValueError,"Invalid compiler wait set");
    for (Py_ssize_t i=0;i<n;i++) {
        units[i] = PyCapsule_GetPointer(PyTuple_GET_ITEM(args,i),TICKET);
        if (!units[i]) return NULL;
        if (units[i]->consumed)
            return PyErr_Format(PyExc_ValueError,"Compiler result already collected");
    }
    pthread_mutex_lock(&pool.lock);
    for (;;) {
        for (Py_ssize_t i=0;i<n;i++) {
            if (units[i]->done) {
                pthread_mutex_unlock(&pool.lock);
                return PyLong_FromSsize_t(i);
            }
        }
        pthread_cond_wait(&pool.completed,&pool.lock);
    }
}

/* Wait even on exception unwinding. No worker is allowed to keep a pointer
 * into a dropped ticket or touch the Python interpreter. */
static void collect(Unit *u) {
    if (u->consumed) return;
    pthread_mutex_lock(&pool.lock);
    while (!u->done) pthread_cond_wait(&pool.completed,&pool.lock);
    u->consumed = 1;
    --pool.outstanding;
    unsigned n = pool.finished, peak = pool.peak;
    uint64_t sum = pool.sum_ms;
    pthread_mutex_unlock(&pool.lock);
    static unsigned last;
    if (n && (n <= 3 || n/10 != last/10)) {
        opensmash_log("Compiler batch %u, %llu ms elapsed, %llu ms Clang total, peak %u",
            n,(unsigned long long)(millis()-pool.start_ms),(unsigned long long)sum,peak);
    }
    last = n;
}

static void destroy_ticket(PyObject *ticket) {
    Unit *u = PyCapsule_GetPointer(ticket,TICKET);
    if (u) {
        collect(u);
        free(u->object);
        free(u);
    }
}

PyObject *ssu_submit_unit(PyObject *self, PyObject *args) {
    const char *source;
    Py_ssize_t size;
    int cpp, compact;
    if (!PyArg_ParseTuple(args,"s#pp",&source,&size,&cpp,&compact)) return NULL;
    if (worker_count() < 2 || pool.outstanding >= pool.slots)
        return PyErr_Format(PyExc_RuntimeError,"PS5 compiler queue is full or unavailable");
    Unit *u = calloc(1,sizeof(*u));
    if (!u) return PyErr_NoMemory();
    u->length = (size_t)size;
    u->cpp = cpp;
    u->compact = compact;
    u->source = malloc(u->length+1);
    if (!u->source) { free(u); return PyErr_NoMemory(); }
    memcpy(u->source,source,u->length);
    u->source[u->length] = 0;
    PyObject *ticket = PyCapsule_New(u,TICKET,destroy_ticket);
    if (!ticket) { free(u->source); free(u); return NULL; }
    pthread_mutex_lock(&pool.lock);
    pool.queue[(pool.head+pool.queued) % MAX_TICKETS] = u;
    ++pool.outstanding;
    ++pool.queued;
    pthread_cond_signal(&pool.work);
    pthread_mutex_unlock(&pool.lock);
    return ticket;
}

PyObject *ssu_finish_unit(PyObject *self, PyObject *ticket) {
    Unit *u = PyCapsule_GetPointer(ticket,TICKET);
    if (!u) return NULL;
    if (u->consumed) return PyErr_Format(PyExc_ValueError,"Compiler result already collected");
    collect(u);
    if (!u->object) return PyErr_Format(PyExc_RuntimeError,"PS5 Clang could not compile this unit");
    PyObject *bytes = PyBytes_FromStringAndSize(u->object,(Py_ssize_t)u->size);
    free(u->object);
    u->object = NULL;
    return bytes;
}

void ssu_stop_compilers(void) {
    if (!pool.started) return;
    pthread_mutex_lock(&pool.lock);
    pool.stopping = 1;
    pthread_cond_broadcast(&pool.work);
    pthread_mutex_unlock(&pool.lock);
    for (int i=0;i<pool.count;i++) pthread_join(pool.threads[i],NULL);
    opensmash_log("Compiler stopped after %u units in %llu ms",pool.finished,
                  (unsigned long long)(millis()-pool.start_ms));
    pool.stopping = pool.started = pool.count = pool.head = pool.queued = 0;
    pool.busy = pool.peak = pool.finished = 0;
    pool.sum_ms = 0;
}
