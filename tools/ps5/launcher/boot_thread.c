/* Run the SDK's first thread queries through OpenSmash's real guest handle
 * table. Like tools/dev/kerneltest.c, this private test shares kernel.c.
 * Only the selected functions are linked into the startup test. */
#include <stdint.h>
#include <sched.h>
extern void *boot_address(uint64_t address);
#define RT_HOST(a) boot_address(a)
#define RT_MEMBASE 0ull
#include "../../../runtime/kernel.c"

static KThread initial_thread;
static int lock_ready, stopping;
static u32 buffer_event, vsync_event;
static u64 last_activity, last_wait_report;
static struct Worker {
    pthread_t native;
    KThread *guest;
    CONDITION_VARIABLE ready;
    int entered;
} workers[sizeof threads / sizeof *threads];
static size_t worker_count;
void boot_ipc_destroy(void *session);
u64 boot_new_tls(void);
int boot_run_worker(Cpu *, u64);
_Noreturn void boot_stop_current_thread(void);
_Noreturn void boot_reached(const char *, ...);
void boot_report(const char *, ...);

u32 boot_display_event(int vsync) {
    u32 *handle = vsync ? &vsync_event : &buffer_event;
    if (!*handle) *handle = kernel_create_event();
    return *handle;
}

void boot_thread_begin(Cpu *cpu) {
    pthread_mutexattr_t attr;
    if (pthread_mutexattr_init(&attr)) rt_fatal("Cannot initialize guest thread lock");
    int rc = pthread_mutexattr_settype(&attr, PTHREAD_MUTEX_RECURSIVE);
    if (!rc) rc = pthread_mutex_init(&klock.m, &attr);
    pthread_mutexattr_destroy(&attr);
    if (rc) rt_fatal("Cannot initialize guest thread lock");
    lock_ready = 1;
    stopping = 0;
    last_activity = now_ns();
    last_wait_report = last_activity;
    EnterCriticalSection(&klock);
    CONDITION_VARIABLE timer;
    InitializeConditionVariable(&timer);
    u64 start = now_ns();
    BOOL woke = SleepConditionVariableCS(&timer, &klock, 10);
    if (woke || GetLastError() != WAIT_TIMEOUT) rt_fatal("The startup timer did not expire normally");
    boot_report("Guest 10 ms wait expired after %llu us", (unsigned long long)((now_ns() - start) / 1000));
    initial_thread = (KThread){.cpu = cpu, .stack_top = cpu->sp, .tlr = cpu->tpidrro, .started = 1};
    InitializeConditionVariable(&initial_thread.woken);
    next_thread_id = 1;
    set_thread_identity(&initial_thread, MAIN_THREAD_PRIORITY, 0);
    initial_thread.handle = new_handle(OBJ_THREAD, &initial_thread);
    threads[0] = &initial_thread;
    nthreads = 1;
    cpu->thread = &initial_thread;
    cpu->x[0] = initial_thread.handle;
}

void boot_thread_query(Cpu *cpu, u32 number) {
    if (number == 0x10) cpu->x[0] = current_guest_processor(cpu->thread);
    else if (number == 0x0F)
        cpu->x[0] = set_thread_core_mask(cpu, (u32)cpu->x[0], (i32)cpu->x[1], cpu->x[2]);
    else read_thread_info(cpu, number);
}

/* Guest code owns klock until a real kernel wait or thread handoff. This keeps
 * the startup mappings stable while a worker and its caller use the same guest heap. */
static void stop_workers(void) {
    stopping = 1;
    for (u32 i = 0; i < nthreads; ++i) WakeAllConditionVariable(&threads[i]->woken);
    for (size_t i = 0; i < worker_count; ++i) WakeAllConditionVariable(&workers[i].ready);
}

int boot_wait_task(KThread *me, u64 deadline) {
    if (stopping) boot_stop_current_thread();
    u64 now = now_ns();
    if (deadline != ~0ull && deadline <= now) return 0;
    DWORD ms = 500;
    if (deadline != ~0ull && deadline - now < 500000000)
        ms = (DWORD)((deadline - now + 999999) / 1000000);
    SleepConditionVariableCS(&me->woken, &klock, ms);
    if (stopping) boot_stop_current_thread();
    now = now_ns();
    if (now - last_activity > 8000000000ull && now - last_wait_report > 15000000000ull) {
        last_wait_report = now;
        for (u32 i = 0; i < nthreads; ++i) {
            KThread *t = threads[i];
            if (t->started && !t->exited)
                boot_report("Guest thread %llu wait %d, return address %#llx", (unsigned long long)t->id,
                            t->wait, (unsigned long long)t->cpu->x[30]);
        }
    }
    if (deadline == ~0ull && me->wait && now_ns() - last_activity > 8000000000ull) {
        int all_waiting = 1;
        for (u32 i = 0; i < nthreads; ++i)
            if (threads[i]->started && !threads[i]->exited && !threads[i]->wait) all_waiting = 0;
        if (all_waiting) boot_reached("Game threads await a runtime event (thread %llu, wait %d)",
                                      (unsigned long long)me->id, me->wait);
    }
    return 1;
}

/* SleepThread returns no value. Surrender the same scheduler lock that the
 * other guest workers acquire before executing their next instruction. */
void boot_thread_sleep(Cpu *cpu) {
    i64 ns = (i64)cpu->x[0];
    if (ns > 0) {
        u64 deadline = now_ns() + (u64)ns;
        while (boot_wait_task(cpu->thread, deadline)) {}
    } else {
        LeaveCriticalSection(&klock);
        sched_yield();
        EnterCriticalSection(&klock);
        if (stopping) boot_stop_current_thread();
    }
}

static void *run_worker(void *arg) {
    struct Worker *worker = arg;
    EnterCriticalSection(&klock);
    worker->entered = 1;
    WakeAllConditionVariable(&worker->ready);
    if (!stopping) {
        KThread *t = worker->guest;
        if (boot_run_worker(t->cpu, t->entry)) {
            t->exited = 1;
            notify(&objects[index_of(t->handle)]);
        } else {
            stop_workers();
        }
    }
    LeaveCriticalSection(&klock);
    return NULL;
}

void boot_thread_lifecycle(Cpu *cpu, u32 number) {
    last_activity = now_ns();
    if (number == 0x08) {
        u64 *x = cpu->x;
        u64 tlr = boot_new_tls();
        KThread *child = register_thread(x[1], x[2], x[3], (i32)x[4], (i32)x[5], tlr);
        kernel_add_region(tlr, 0x1000, GM_TLS, 3);
        boot_report("Created game thread %llu (entry %#llx, priority %d)",
                    (unsigned long long)child->id, (unsigned long long)child->entry, (int)child->priority);
        x[0] = R_OK;
        x[1] = child->handle;
        return;
    }
    KObject *object = object_of(cpu, (u32)cpu->x[0], OBJ_THREAD);
    if (!object) { cpu->x[0] = R_INVALID_HANDLE; return; }
    KThread *child = object->thread;
    if (child->started) { cpu->x[0] = R_INVALID_STATE; return; }
    if (worker_count == sizeof workers / sizeof *workers) rt_fatal("Too many startup workers");
    struct Worker *worker = &workers[worker_count];
    *worker = (struct Worker){.guest = child};
    InitializeConditionVariable(&worker->ready);
    pthread_attr_t attr;
    int rc = pthread_attr_init(&attr);
    if (rc) rt_fatal("Cannot initialize native game thread attributes (%d)", rc);
#ifdef __PROSPERO__
    const size_t host_stack = HOST_STACK;
#else
    const size_t host_stack = 16u << 20;
#endif
    rc = pthread_attr_setstacksize(&attr, host_stack);
    if (!rc) rc = pthread_create(&worker->native, &attr, run_worker, worker);
    pthread_attr_destroy(&attr);
    if (rc) rt_fatal("Cannot start game thread %llu with a %zu MiB stack (%d)",
                     (unsigned long long)child->id, host_stack >> 20, rc);
    ++worker_count;
    child->started = 1;
    while (!worker->entered && !stopping) SleepConditionVariableCS(&worker->ready, &klock, INFINITE);
    if (stopping) boot_stop_current_thread();
    cpu->x[0] = R_OK;
}

void boot_close_handle(Cpu *cpu) {
    close_legacy_handle((u32)cpu->x[0], boot_ipc_destroy);
    cpu->x[0] = R_OK;
}

void boot_signal(Cpu *cpu, u32 number) {
    u64 *x = cpu->x;
    last_activity = now_ns();
    if (number == 0x1C) { x[0] = wait_condition(cpu, x[0], x[1], (u32)x[2], (i64)x[3]); return; }
    if (number == 0x34) { x[0] = wait_for_address(cpu, x[0], (u32)x[1], (i32)x[2], (i64)x[3]); return; }
    if (number == 0x35) { x[0] = signal_to_address(x[0], (u32)x[1], (i32)x[2], (i32)x[3]); return; }
    if (number == 0x1A) arbitrate_lock(cpu->thread, (u32)x[0], x[1], (u32)x[2]);
    else if (number == 0x1D) signal_condition(x[0], (i32)x[1]);
    else mutex_release(x[0]);
    cpu->x[0] = R_OK;
}

GuestRegion boot_region(u64 address) { return guest_query_region(regions, region_count, address); }

void boot_forget_region(u64 address, u64 size) { unmap_range(address, size); }

void boot_thread_end(void) {
    if (lock_ready) {
        stop_workers();
        LeaveCriticalSection(&klock);
        for (size_t i = 0; i < worker_count; ++i)
            if (pthread_join(workers[i].native, NULL)) abort();
        worker_count = 0;
    }
    for (size_t i = 1; i < sizeof objects / sizeof *objects; ++i) {
        if (objects[i].type == OBJ_SESSION) boot_ipc_destroy(objects[i].session);
        objects[i] = (KObject){0};
    }
    for (u32 i = 1; i < nthreads; ++i) {
        _aligned_free(threads[i]->cpu);
        free(threads[i]);
        threads[i] = NULL;
    }
    if (initial_thread.handle) objects[index_of(initial_thread.handle)] = (KObject){0};
    initial_thread = (KThread){0};
    threads[0] = NULL;
    nthreads = 0;
    memset(queues, 0, sizeof queues);
    queues_made = 0;
    spare_queues = NULL;
    buffer_event = vsync_event = 0;
    region_count = 0;
    if (lock_ready) {
        pthread_mutex_destroy(&klock.m);
        lock_ready = 0;
    }
}
