/* Run the console compiler's SDK entry and the player's boot modules against
 * OpenSmash's native services. Report the first unsupported operation. */
#include "boot_memory.h"
#include "recomp.h"
#include "guest_info.h"
#include <errno.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

extern GuestFn *boot_resolve(u64);
extern void boot_start(Cpu *);
_Noreturn void rt_fatal(const char *, ...);
void boot_thread_begin(Cpu *);
void boot_thread_query(Cpu *, u32);
void boot_thread_sleep(Cpu *);
void boot_thread_lifecycle(Cpu *, u32);
void boot_thread_end(void);
void boot_release_fibers(void);
void boot_release_game_mounts(void);
void boot_release_game_devices(void);
void boot_ipc_connect(Cpu *);
void boot_ipc_request(Cpu *, u32);
void boot_close_handle(Cpu *);
void boot_signal(Cpu *, u32);
GuestRegion boot_region(u64);
void boot_forget_region(u64, u64);
void kernel_add_region(u64, u64, u32, u32);
#ifdef __PROSPERO__
#include "Hacl_Hash_SHA2.h"
size_t sceKernelGetDirectMemorySize(void);
int sceKernelAllocateDirectMemory(int64_t, int64_t, size_t, size_t, int, int64_t *);
int sceKernelMapDirectMemory(void **, size_t, int, int, int64_t, size_t);
int sceKernelMunmap(void *, size_t);
int sceKernelReleaseDirectMemory(int64_t, size_t);
extern const u8 boot_image_digest[32];
extern const u8 boot_entry_digest[32];
void opensmash_log(const char *, ...);
uint64_t sceKernelGetProcessTime(void);
#else
#define opensmash_log(...) do { printf(__VA_ARGS__); putchar('\n'); } while (0)
#endif

static _Thread_local jmp_buf boundary;
static _Thread_local int in_worker, worker_finished;
static u8 *image;
enum { StackSize = 1024 * 1024, TlsSize = 4096 };
static const u64 stack_top = STACK_BASE + STACK_SIZE - 0x10000;
static _Alignas(16) u8 tls[TlsSize * 1024];
static size_t used_tls;
static u8 *stack;
static char status[96];
static u64 start_time;

/* A private startup has no rollback ring, so positional game-file reads can
 * write directly to the buffers it allocated. */
void rb_guest_writing(void *p, u64 size) { (void)p; (void)size; }
char rt_romfs_warning[320];
#ifdef __PROSPERO__
const char *rt_data_dir = "/data/opensmash";
#else
const char *rt_data_dir;
#endif

/* Reserve only the native pages the SDK touches. The guest map separately
 * tracks the SDK's 4 KiB pages on machines with a larger host page size. */
typedef struct AliasSpan {
    u64 start, end;
    int64_t physical;
    struct AliasSpan *next;
} AliasSpan;
static AliasSpan *alias_spans;

typedef struct StackMap {
    u64 dst, src, size;
    u8 *bytes;
    struct StackMap *next;
} StackMap;
static StackMap *stack_maps;

static _Noreturn void stop_check(void) { longjmp(boundary, 1); }

u64 boot_new_tls(void) {
    if (used_tls == sizeof tls) rt_fatal("Startup ran out of thread-local regions");
    const size_t offset = used_tls;
    memset(tls + offset, 0, TlsSize);
    used_tls += TlsSize;
    return KERNEL_BASE + offset;
}

void boot_report(const char *format, ...) {
    char message[120];
    va_list args;
    va_start(args, format);
    vsnprintf(message, sizeof message, format, args);
    va_end(args);
    opensmash_log("%s", message);
}

_Noreturn void boot_reached(const char *format, ...) {
    char detail[320];
    va_list args;
    va_start(args, format);
    vsnprintf(detail, sizeof detail, format, args);
    va_end(args);
    snprintf(status, sizeof status, "%.95s", detail);
    opensmash_log("Guest runtime boundary: %s", detail);
    stop_check();
}

_Noreturn void rt_fatal(const char *format, ...) {
    va_list args;
    va_start(args, format);
    vsnprintf(status, sizeof status, format, args);
    va_end(args);
    opensmash_log("Guest runtime stopped: %s", status);
    stop_check();
}

/* The two callbacks supplied by guest_main in runtime/host.c. */
static void exception_ready(Cpu *cpu) { (void)cpu; }
void boot_initialize_modules(Cpu *);

void *boot_address(u64 address) {
    for (size_t i = 0; i < boot_segment_count; ++i) {
        const BootSegment *s = &boot_segments[i];
        if (address - s->base < s->size) return image + s->offset + (address - s->base);
    }
    if (address - (uintptr_t)stack < StackSize) return (void *)(uintptr_t)address;
    for (StackMap *m = stack_maps; m; m = m->next)
        if (address - m->dst < m->size) return m->bytes + (address - m->dst);
    if (address - KERNEL_BASE < used_tls) return tls + (address - KERNEL_BASE);
    if (address - ALIAS_BASE < ALIAS_SIZE && boot_region(address).state == 5)
        return (void *)(uintptr_t)address;
    opensmash_log("SDK startup read or write outside the test image at %#llx", (unsigned long long)address);
    snprintf(status, sizeof status, "Guest memory unavailable");
    stop_check();
}

static size_t readable_span(uintptr_t addr, u64 *guest) {
    uintptr_t offset = addr - (uintptr_t)tls;
    if (offset < used_tls) {
        *guest = KERNEL_BASE + offset;
        return used_tls - offset;
    }
    offset = addr - (uintptr_t)stack;
    if (stack && offset < StackSize) {
        *guest = addr;
        return StackSize - offset;
    }
    for (StackMap *m = stack_maps; m; m = m->next) {
        offset = addr - (uintptr_t)m->bytes;
        if (offset < m->size) {
            *guest = m->dst + offset;
            return m->size - offset;
        }
    }
    if (addr - ALIAS_BASE < ALIAS_SIZE) {
        GuestRegion region = boot_region(addr);
        if (region.state == 5 && (region.perm & 1)) {
            *guest = addr;
            return region.size - (addr - region.base);
        }
    }
    for (size_t i = 0; i < boot_segment_count; ++i) {
        const BootSegment *s = &boot_segments[i];
        offset = addr - (uintptr_t)(image + s->offset);
        if (offset < s->size) {
            *guest = s->base + offset;
            return s->size - offset;
        }
    }
    return 0;
}

int boot_guest_buffer_mapped(u64 address, u64 size, int output) {
    if (!size) return 1;
    if (!address || address > UINT64_MAX - (size - 1)) return 0;
    uintptr_t host = (uintptr_t)boot_address(address);
    if (host > UINTPTR_MAX - (size - 1)) return 0;
    for (u64 offset = 0; offset < size;) {
        u64 guest;
        size_t span = readable_span(host + offset, &guest);
        if (!span || guest != address + offset) return 0;
        if (output) {
            if (guest - ALIAS_BASE < ALIAS_SIZE && !(boot_region(guest).perm & 2)) return 0;
            for (size_t i = 0; i < boot_segment_count; ++i)
                if (guest - boot_segments[i].base < boot_segments[i].data) return 0;
        }
        offset += span < size - offset ? span : size - offset;
    }
    return 1;
}

u64 boot_guest_address(const void *ptr) {
    u64 guest;
    if (readable_span((uintptr_t)ptr, &guest)) return guest;
    rt_fatal("Host pointer does not belong to the guest");
}

/* Guest threads hold the startup lock while submitting. Check the complete
 * source before exposing any bytes, including across adjacent allocations. */
int rt_checked_guest_buffer(void *local, const void *source, size_t size, int compare, u64 *fault) {
    uintptr_t start = (uintptr_t)source;
    u64 first = 0;
    for (size_t offset = 0; offset < size;) {
        u64 guest;
        size_t span = offset <= UINTPTR_MAX - start ? readable_span(start + offset, &guest) : 0;
        if (!span || (offset && (guest < offset || guest - offset != first))) {
            *fault = start + offset;
            return -1;
        }
        if (!offset) first = guest;
        offset += span < size - offset ? span : size - offset;
    }
    if (compare) return !size || !memcmp(local, source, size);
    if (size) memcpy(local, source, size);
    return 1;
}

/* Like the player kernel, MapMemory copies a writable source into a guest
 * stack and UnmapMemory copies changes back. The backing allocations also
 * work for 4 KiB guest stacks on a host with 16 KiB pages. */
static void stack_memory(Cpu *cpu, int map) {
    u64 dst = cpu->x[0], src = cpu->x[1], size = cpu->x[2];
    if (!size || size > STACK_SIZE || ((dst | src | size) & 4095) ||
        dst - STACK_BASE > STACK_SIZE - size || src > UINT64_MAX - size)
        rt_fatal("Invalid guest stack mapping");
    if (map) {
        GuestRegion from = boot_region(src), to = boot_region(dst);
        if (to.state || size > to.size - (dst - to.base) ||
            !(from.perm & 2) || size > from.size - (src - from.base))
            rt_fatal("Unavailable guest stack range at %#llx", (unsigned long long)dst);
        StackMap *m = malloc(sizeof *m);
        if (!m) rt_fatal("Cannot track guest stack");
        u8 *bytes = malloc(size);
        if (!bytes) { free(m); rt_fatal("Cannot allocate guest stack"); }
        memcpy(bytes, boot_address(src), size);
        *m = (StackMap){dst, src, size, bytes, stack_maps};
        stack_maps = m;
        kernel_add_region(dst, size, 0xb, 3);
    } else {
        StackMap **link = &stack_maps;
        while (*link && (*link)->dst != dst) link = &(*link)->next;
        StackMap *m = *link;
        if (!m || m->src != src || m->size != size) rt_fatal("Unmatched guest stack unmap");
        memcpy(boot_address(src), m->bytes, size);
        *link = m->next;
        boot_forget_region(dst, size);
        free(m->bytes);
        free(m);
    }
    boot_report("Game %s a %llu KiB stack", map ? "mapped" : "unmapped", (unsigned long long)(size / 1024));
    cpu->x[0] = 0;
}

static int map_alias_span(AliasSpan *span, u64 start, u64 end) {
    void *wanted = (void *)(uintptr_t)start;
    size_t size = end - start;
    void *p = mmap(wanted, size, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0);
    *span = (AliasSpan){.start = start, .end = end, .physical = -1};
    if (p == wanted) return 0;
#ifndef __PROSPERO__
    int err = p == MAP_FAILED ? errno : EADDRINUSE;
#endif
    if (p != MAP_FAILED) munmap(p, size);
#ifdef __PROSPERO__
    /* Large game allocations can exhaust flexible memory. Use the title's
     * CPU-cached direct memory, accepting only a free mapping at the guest address. */
    const size_t page = (size_t)getpagesize();
    const int writeback = 12;
    int64_t physical;
    int rc;
    for (;;) {
        rc = sceKernelAllocateDirectMemory(0, (int64_t)sceKernelGetDirectMemorySize(),
                                           size, page, writeback, &physical);
        if (!rc || size == page) break;
        size = ((size / 2 + page - 1) / page) * page;
    }
    if (rc) return rc;
    p = wanted;
    rc = sceKernelMapDirectMemory(&p, size, PROT_READ | PROT_WRITE, 0, physical, page);
    if (rc || p != wanted) {
        if (!rc) sceKernelMunmap(p, size);
        sceKernelReleaseDirectMemory(physical, size);
        return rc ? rc : EADDRINUSE;
    }
    memset(p, 0, size);
    span->end = start + size;
    span->physical = physical;
    boot_report("Backed %llu KiB of game memory with direct memory", (unsigned long long)(size / 1024));
    return 0;
#else
    return err;
#endif
}

static void release_alias_span(AliasSpan *span) {
    void *p = (void *)(uintptr_t)span->start;
    size_t size = span->end - span->start;
#ifdef __PROSPERO__
    if (span->physical >= 0) {
        sceKernelMunmap(p, size);
        sceKernelReleaseDirectMemory(span->physical, size);
    } else
#endif
        munmap(p, size);
    free(span);
}

static void physical_memory(Cpu *cpu, int map) {
    u64 start = cpu->x[0], size = cpu->x[1], offset = start - ALIAS_BASE;
    if (!size || ((start | size) & 4095) || offset >= ALIAS_SIZE || size > ALIAS_SIZE - offset)
        rt_fatal("Invalid SDK physical memory range");
    u64 end = start + size;
    if (map) {
        const u64 page = (u64)getpagesize();
        u64 at = start & ~(page - 1), limit = (end + page - 1) & ~(page - 1);
        AliasSpan **link = &alias_spans;
        while (at < limit) {
            AliasSpan *next = *link;
            if (next && next->start <= at) {
                if (at < next->end) at = next->end;
                link = &next->next;
                continue;
            }
            u64 until = next && next->start < limit ? next->start : limit;
            AliasSpan *span = malloc(sizeof *span);
            if (!span) rt_fatal("Cannot track SDK virtual memory");
            int rc = map_alias_span(span, at, until);
            if (rc) {
                free(span);
                rt_fatal("SDK memory mapping at %#llx (%llu KiB) failed: %#x", (unsigned long long)at,
                         (unsigned long long)((until - at) / 1024), (unsigned)rc);
            }
            span->next = next;
            *link = span;
            link = &span->next;
            at = span->end;
        }
        kernel_add_region(start, size, 5, 3);
    } else {
        for (AliasSpan **link = &alias_spans; *link;) {
            AliasSpan *span = *link;
            if (end <= span->start) break;
            if (start <= span->start && span->end <= end) {
                *link = span->next;
                release_alias_span(span);
                continue;
            }
            u64 a = start > span->start ? start : span->start;
            u64 b = end < span->end ? end : span->end;
            if (a < b) memset((void *)(uintptr_t)a, 0, b - a);
            link = &span->next;
        }
        boot_forget_region(start, size);
    }
    boot_report("Guest %s %llu bytes of SDK virtual memory", map ? "mapped" : "unmapped", (unsigned long long)size);
    cpu->x[0] = 0;
}

_Noreturn void boot_missing(u64 address) {
    opensmash_log("Guest call needs implementation at %#llx", (unsigned long long)address);
    snprintf(status, sizeof status, "Guest call pending at %llx", (unsigned long long)address);
    stop_check();
}

_Noreturn void boot_import(const char *name) {
    if (!strcmp(name, "nninitStartup") || !strcmp(name, "nnMain"))
        boot_reached("SDK called game entry %s", name);
    boot_reached("Guest requested import %.67s", name);
}

GuestFn *rt_lookup(u64 address) {
    if (address == NATIVE_BASE) return exception_ready;
    if (address == NATIVE_BASE + 8) return boot_initialize_modules;
    GuestFn *function = boot_resolve(address);
    if (function) return function;
    boot_missing(address);
}

GuestFn *rt_lookup_cached(u64 address, RtCache *cache) {
    (void)cache;
    return rt_lookup(address);
}

void rt_call(Cpu *cpu, u64 address) {
    cpu->x[30] = 0;
    rt_lookup(address)(cpu);
}

int boot_run_worker(Cpu *cpu, u64 entry) {
    in_worker = 1;
    boot_report("Guest worker entered on a native thread at %#llx", (unsigned long long)entry);
    if (!setjmp(boundary)) {
        rt_call(cpu, entry);
        worker_finished = 1;
    }
    return worker_finished;
}

_Noreturn void boot_stop_current_thread(void) {
    stop_check();
}

u64 rt_symbol(const char *name);
#include "guest_callback.inc"

static uint64_t boot_clock_ns(void) {
#ifdef __PROSPERO__
    return sceKernelGetProcessTime() * 1000;
#else
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t) != 0) rt_trap(NULL, 0, "clock unavailable");
    return (uint64_t)t.tv_sec * 1000000000 + t.tv_nsec;
#endif
}

u64 rt_ticks(void) {
    uint64_t ns = boot_clock_ns();
    return ns / 625 * 12 + ns % 625 * 12 / 625;
}

u64 rt_now_ns(void) { return boot_clock_ns() - start_time; }
u64 rt_clock_ns(void) { return boot_clock_ns(); }

void rt_svc(Cpu *cpu, u32 number) {
    if (number == 0x03) { /* SetMemoryAttribute: the PC runtime accepts cache hints on guest RAM. */
        u64 addr = cpu->x[0], bytes = cpu->x[1];
        GuestRegion region = boot_region(addr);
        if (!bytes || ((addr | bytes) & 0xfff) || !region.perm ||
            bytes > region.size - (addr - region.base))
            boot_reached("Guest requested a cache attribute outside a mapped buffer");
        opensmash_log("Guest cache attribute %#x (mask %#x) on %llu mapped bytes",
                      (unsigned)cpu->x[3], (unsigned)cpu->x[2], (unsigned long long)bytes);
        cpu->x[0] = 0;
        return;
    }
    if (number == 0x08 || number == 0x09) { boot_thread_lifecycle(cpu, number); return; }
    if (number == 0x0a && in_worker) { worker_finished = 1; stop_check(); }
    if (number == 0x04 || number == 0x05) { stack_memory(cpu, number == 0x04); return; }
    if (number == 0x0B) { boot_thread_sleep(cpu); return; }
    if (number == 0x10) { boot_thread_query(cpu, number); return; }
    if (number == 0x1e) { cpu->x[0] = rt_ticks(); return; }
    if (number == 0x2c || number == 0x2d) { physical_memory(cpu, number == 0x2c); return; }
    if (number == 0x26) {
        if (cpu->x[2] == 4 && cpu->x[1]) {
            u32 result;
            boot_address(cpu->x[1] + 3);
            memcpy(&result, boot_address(cpu->x[1]), sizeof result);
            rt_fatal("SDK aborted on result %#x (module %u, description %u)", result, result & 511, result >> 9 & 8191);
        }
        rt_fatal("SDK called Break with reason %#llx", (unsigned long long)cpu->x[0]);
    }
    if ((number >= 0x1A && number <= 0x1D) || number == 0x34 || number == 0x35) {
        boot_signal(cpu, number);
        boot_report("Guest synchronization service %#x completed", number);
        return;
    }
    if (number == 0x16) { boot_close_handle(cpu); return; }
    if (number == 0x1F) { boot_ipc_connect(cpu); return; }
    if (number == 0x21 || number == 0x22) { boot_ipc_request(cpu, number); return; }
    if (number == 0x0C || number == 0x0E || number == 0x0F || number == 0x25) {
        boot_thread_query(cpu, number);
        opensmash_log("Guest thread query %#x returned result %#x, value %#llx",
                      number, (unsigned)cpu->x[0], (unsigned long long)cpu->x[1]);
        return;
    }
    if (number == 0x29) {
        u32 id = (u32)cpu->x[1];
        u64 value = 0;
        cpu->x[0] = guest_get_info(id, cpu->x[3], boot_image_size, boot_clock_ns, &value);
        cpu->x[1] = value;
        opensmash_log("Guest GetInfo id=%u returned result %#x", id, (unsigned)cpu->x[0]);
        return;
    }
    if (number == 0x06) {
        GuestRegion region = boot_region(cpu->x[2]);
        u64 buffer = cpu->x[0];
        uint32_t attributes[] = {region.state, 0, region.perm, 0, 0, 0};
        boot_address(buffer + 39);  /* the complete MemoryInfo must fit */
        memcpy(boot_address(buffer), &region.base, 8);
        memcpy(boot_address(buffer + 8), &region.size, 8);
        memcpy(boot_address(buffer + 16), attributes, sizeof attributes);
        cpu->x[0] = cpu->x[1] = 0;
        opensmash_log("Guest QueryMemory returned state %#x", region.state);
        return;
    }
    opensmash_log("Retail startup reached guest SVC %#x, x1=%#llx, return PC=%#llx",
                  number, (unsigned long long)cpu->x[1], (unsigned long long)cpu->x[30]);
    snprintf(status, sizeof status, "SDK executed to guest service 0x%02x", number);
    stop_check();
}

_Noreturn void rt_trap(Cpu *cpu, u64 pc, const char *why) {
    (void)cpu;
    opensmash_log("Retail startup stopped at %#llx: %s", (unsigned long long)pc, why);
    snprintf(status, sizeof status, "Guest instruction pending");
    stop_check();
}

#ifdef __PROSPERO__
/* Measure with a live Vulkan device. A hint may be declined. Never replace an
 * existing mapping, and never commit physical pages for this address-space check. */
void opensmash_check_guest_ranges(void) {
    struct Range { u64 where, size; const char *name; } ranges[] = {
        {ALIAS_BASE, ALIAS_SIZE, "graphics alias"}, {HEAP_BASE, HEAP_LIMIT, "heap"},
        {STACK_BASE, STACK_SIZE, "stacks"}, {KERNEL_BASE, 16u << 20, "thread locals"},
        {NATIVE_BASE, 1u << 20, "SDK callbacks"}, {0, 0, "main"}, {0, 0, "subsdk0"}, {0, 0, "sdk"}
    };
    if (boot_segment_count != 3) return;
    for (size_t i = 0; i < boot_segment_count; ++i) {
        ranges[5+i].where = boot_segments[i].base;
        ranges[5+i].size = boot_segments[i].size;
    }
    const size_t count = sizeof ranges / sizeof *ranges;
    const u64 shifts[] = {0, ALIAS_BASE - (64ull << 30), 0};
    for (size_t layout = 0; layout < sizeof shifts / sizeof *shifts; ++layout) {
        if (layout == 2) {
            /* Exercise the reservation sizes the game uses on initial startup.
             * Keep the three complete game images and the callback area. */
            ranges[0].size = 2u << 20;
            ranges[1].size = 32u << 20;
            ranges[2].where = stack_top - StackSize;
            ranges[2].size = StackSize;
            ranges[3].size = 64u << 10;
        }
        void *held[sizeof ranges / sizeof *ranges] = {0};
        size_t ok = 0;
        for (size_t i = 0; i < count; ++i) {
            void *wanted = (void *)(uintptr_t)(ranges[i].where - shifts[layout]);
            void *p = mmap(wanted, ranges[i].size, PROT_NONE, MAP_PRIVATE | MAP_ANON, -1, 0);
            if (p == wanted) { held[i] = p; ++ok; }
            else {
                int error = p == MAP_FAILED ? errno : 0;
                if (p != MAP_FAILED) munmap(p, ranges[i].size);
                opensmash_log("Vulkan address test: %s at %p was %s (errno %d)", ranges[i].name, wanted,
                              error ? "refused" : "placed elsewhere", error);
            }
        }
        opensmash_log("Vulkan address test: %s at %llu GiB, %zu/%zu reservations fit together",
                      layout == 2 ? "startup-sized regions" : "whole regions",
                      (unsigned long long)((ALIAS_BASE - shifts[layout]) >> 30), ok, count);
        for (size_t i = 0; i < count; ++i)
            if (held[i]) munmap(held[i], ranges[i].size);
    }
}

static int same_console_entry(void) {
    FILE *file = fopen("/data/opensmash/boot-entry.o", "rb");
    if (!file) return 0;
    u8 bytes[8192], digest[32];
    size_t n = fread(bytes, 1, sizeof bytes, file);
    int complete = n && n < sizeof bytes && !ferror(file);
    fclose(file);
    if (!complete) return 0;
    Hacl_Hash_SHA2_hash_256(digest, bytes, (uint32_t)n);
    return !memcmp(digest, boot_entry_digest, sizeof digest);
}
#endif

const char *opensmash_check_startup(const char *path) {
#ifdef __PROSPERO__
    if (!same_console_entry()) return "Compiled entry differs from the linked test";
#endif
    FILE *file = fopen(path, "rb");
    if (!file) return "SDK startup data unavailable";
    image = calloc(1, boot_image_size + 64);
    int complete = image && fread(image, 1, boot_image_size, file) == boot_image_size && fgetc(file) == EOF && !ferror(file);
    fclose(file);
    if (!complete) { free(image); image = NULL; return "Incomplete SDK startup data"; }
#ifdef __PROSPERO__
    u8 digest[32];
    Hacl_Hash_SHA2_hash_256(digest, image, (uint32_t)boot_image_size);
    if (memcmp(digest, boot_image_digest, sizeof digest)) {
        free(image); image = NULL; return "SDK startup data mismatch";
    }
#endif
    /* The PS5-built root uses direct stack references. Request the same guest
     * stack as the production kernel, without replacing an existing mapping. */
    void *want = (void *)(uintptr_t)(stack_top - StackSize);
    stack = mmap(want, StackSize, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0);
    if (stack != want) {
        if (stack != MAP_FAILED) munmap(stack, StackSize);
        free(image); image = NULL; stack = NULL;
        return "Guest stack address unavailable";
    }
    used_tls = 0;
    Cpu cpu = {0};
    cpu.sp = stack_top;
    cpu.tpidrro = boot_new_tls();
    cpu.x[2] = NATIVE_BASE;
    cpu.x[3] = NATIVE_BASE + 8;
    snprintf(status, sizeof status, "SDK startup returned");
    if (!setjmp(boundary)) {
        start_time = boot_clock_ns();
        boot_thread_begin(&cpu);
        for (size_t i = 0; i < boot_segment_count; ++i) {
            const BootSegment *s = &boot_segments[i];
            kernel_add_region(s->base, s->ro, 3, 5);
            kernel_add_region(s->base + s->ro, s->data - s->ro, 3, 1);
            kernel_add_region(s->base + s->data, s->size - s->data, 4, 3);
        }
        kernel_add_region(stack_top - StackSize, StackSize, 0xb, 3);
        kernel_add_region(KERNEL_BASE, TlsSize, 0xc, 3);
        boot_start(&cpu);
    }
    opensmash_log("%s", status);
    boot_thread_end();
    boot_release_fibers();
    boot_release_game_mounts();
    boot_release_game_devices();
    while (stack_maps) {
        StackMap *m = stack_maps;
        stack_maps = m->next;
        free(m->bytes);
        free(m);
    }
    while (alias_spans) {
        AliasSpan *span = alias_spans;
        alias_spans = span->next;
        release_alias_span(span);
    }
    munmap(stack, StackSize);
    stack = NULL;
    free(image);
    image = NULL;
    return status;
}
