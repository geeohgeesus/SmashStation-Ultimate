/* Test the binding and the actual CPU register contract with synthetic objects. */
#define _GNU_SOURCE
#include <assert.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <sys/mman.h>
#include <unistd.h>

static uint64_t manager;
static void *test_guest(uint64_t);
#define RT_HOST(a) test_guest(a)
#define RT_MEMBASE 0ull
#define SSU_TEST_FIGHT_PROFILE 1
#include "../runtime/ps5/match_camera.h"

static void *test_guest(uint64_t addr) {
    return addr == SSU_CAMERA_MANAGER ? &manager : (void *)(uintptr_t)addr;
}
static void original(Cpu *c) { (void)c; assert(0); }
static const char build[] = "test-13.0.5";
static u64 slot;
static u64 other_slot;
static u32 *camera;
static unsigned running;

static GuestFn *check_binding(void) {
    RtModule main = {.name = "main", .base = 0x7100000000ull, .image_size = 0x7448000,
                     .text_size = 0x39c8440, .build_id = build};
    RtFunc entry = {SSU_CAMERA_QUERY, original};
    GuestFn *query = ssu_camera_binding(&main, &entry, build, 0);
    assert(query == ssu_camera_mode && entry.fn == original);
    assert(ssu_camera_binding(&main, &entry, "different", 0) == original);
    assert(ssu_camera_binding(&main, &entry, build, 1) == original);
    RtModule bad = main;
    bad.name = "sdk";
    assert(ssu_camera_binding(&bad, &entry, build, 0) == original);
    bad = main;
    bad.base += 4;
    assert(ssu_camera_binding(&bad, &entry, build, 0) == original);
    bad = main;
    bad.image_size = SSU_CAMERA_MANAGER - bad.base + 7;
    assert(ssu_camera_binding(&bad, &entry, build, 0) == original);
    bad = main;
    bad.text_size = entry.addr - bad.base;
    assert(ssu_camera_binding(&bad, &entry, build, 0) == original);
    entry.addr += 4;
    assert(ssu_camera_binding(&main, &entry, build, 0) == original);
    entry = (RtFunc){SSU_CAMERA_QUERY, NULL};
    assert(!ssu_camera_binding(&main, &entry, build, 0));
    return query;
}

static void check_output(GuestFn *query, u32 state) {
    Cpu actual, expected;
    memset(&actual, 0xa5, sizeof actual);
    memcpy(&expected, &actual, sizeof actual);
    expected.x[0] = state == 2;
    expected.x[8] = state;
    query(&actual);
    assert(!memcmp(&actual, &expected, sizeof actual));
}

static void *change_slot(void *unused) {
    (void)unused;
    while (__atomic_load_n(&running, __ATOMIC_ACQUIRE)) {
        sta64((u64)&slot, 0);
        sta64(SSU_CAMERA_MANAGER, 0);
        sta64(SSU_CAMERA_MANAGER, (u64)&other_slot);
        sta64((u64)&slot, (u64)camera);
        sta64(SSU_CAMERA_MANAGER, (u64)&slot);
    }
    return NULL;
}

int main(void) {
    GuestFn *query = check_binding();
    size_t page = (size_t)sysconf(_SC_PAGESIZE);
    unsigned char *pages = mmap(NULL, 2 * page, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    assert(pages != MAP_FAILED && !mprotect(pages + page, page, PROT_NONE));
    /* The state occupies the final four readable bytes. */
    camera = (u32 *)(pages + page - 8);
    camera[0] = 99;
    u32 states[] = {0, 1, 2, 3, 0x80000000u, 0xffffffffu};
    for (unsigned round = 1; round <= 3; ++round) {
        manager = 0;
        check_output(query, 0);
        manager = (u64)&slot;
        slot = (u64)camera;
        for (unsigned i = 0; i < sizeof states / sizeof *states; ++i) {
            camera[1] = states[i];
            check_output(query, states[i]);
        }
        slot = 0;
        check_output(query, 0);
        assert(ssu_empty_camera_queries == round);
        slot = (u64)camera;
        camera[1] = 2;
        check_output(query, 2);
    }
    for (u32 i = 0; i < 65536; ++i) {
        camera[1] = i * 2654435761u;
        check_output(query, camera[1]);
    }
    /* Replace both the manager and camera while the reader runs. The
     * backing objects stay alive for the duration of the test. */
    u32 other_camera[] = {2, 0x80000000u};
    other_slot = (u64)other_camera;
    camera[1] = 2;
    pthread_t thread;
    running = 1;
    assert(!pthread_create(&thread, NULL, change_slot, NULL));
    for (unsigned i = 0; i < 250000; ++i) {
        Cpu c;
        query(&c);
        assert((c.x[8] == 0 && c.x[0] == 0) || (c.x[8] == 2 && c.x[0] == 1) ||
               (c.x[8] == 0x80000000u && c.x[0] == 0));
    }
    __atomic_store_n(&running, 0, __ATOMIC_RELEASE);
    assert(!pthread_join(thread, NULL));
    assert(!munmap(pages, 2 * page));
    puts("Camera predicate: binding, full CPU, state width, 3 lifecycles and 250000 concurrent queries passed");
    return 0;
}
