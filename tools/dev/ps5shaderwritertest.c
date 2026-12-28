/* Delay the disk callback and check that the renderer still has the code,
 * that the writer owns its own copies and that shutdown has a time limit. */
#include <windows.h>
#include <assert.h>
#include "ps5/shader_writer.h"

static volatile LONG started, release_write, finished;
static int batches;
static int append(const char *path, const void *data, size_t size) {
    assert(!*path && size == 8 && !memcmp(data,"abcdEFGH",8));
    ++batches;
    return 1;
}

static int store(const char *path, const void *data, size_t size) {
    int n = InterlockedIncrement(&started);
    if (n == 1) {
        while (!__atomic_load_n(&release_write, __ATOMIC_ACQUIRE)) Sleep(1);
        assert(!strcmp(path, "a.bin") && size == 6 && !memcmp(data, "ABCdef", 6));
    } else if (n == 2) {
        assert(!strcmp(path, "b.spv") && size == 4 && !memcmp(data, "SPV!", 4));
    } else if (n == 3) {
        assert(!strcmp(path, "fail"));
        return 0;
    }
    InterlockedIncrement(&finished);
    return 1;
}

int main(void) {
    ps5_shader_writer_start(store);
    ps5_shader_writer_start(store);
    ps5_defer_shader_writes(20000);
    char path[] = "a.bin", header[] = "ABC", payload[] = "def";
    assert(ps5_cache_shader(path, header, 3, payload, 3));
    path[0] = header[0] = payload[0] = 'z';
    Sleep(25);
    assert(!started);
    ps5_hold_fight_cache(1);
    ps5_defer_shader_writes(0);
    Sleep(35);
    assert(!started);
    ps5_hold_fight_cache(0);
    for (int i = 0; i < 1500 && !started; ++i) Sleep(1);
    assert(started == 1);
    assert(ps5_cache_shader("b.spv", NULL, 0, "SPV!", 4));
    assert(!ps5_shader_writes_drain(15));
    assert(!finished);
    InterlockedExchange(&release_write, 1);
    assert(ps5_shader_writes_drain(1500));
    assert(finished == 2);
    ps5_defer_shader_writes(20000);
    char record[] = "abcd";
    assert(ps5_cache_records(append,record,4));
    record[0] = '0';
    assert(ps5_cache_records(append,"EFGH",4));
    assert(!ps5_cache_records(NULL,"",1));
    assert(!batches && ps5_shader_writes_drain(1500));
    assert(batches == 1);

    /* A cancelled entrance must let the worker resume without a fight. */
    ps5_defer_shader_writes(50);
    assert(ps5_cache_shader("fail", NULL, 0, "x", 1));
    assert(ps5_cache_shader("ok", NULL, 0, "y", 1));
    for (int i = 0; i < 1500 && finished < 3; ++i) Sleep(1);
    assert(started == 4 && finished == 3);
    assert(ps5_shader_writes_drain(1500));
    assert(!ps5_cache_shader("overflow", NULL, 0, "x", (size_t)-1));
    assert(!ps5_cache_shader("bad", NULL, 20, "x", 1));

    ps5_defer_shader_writes(20000);
    char *blob = calloc(1, 1024 * 1024);
    assert(blob);
    int count = 0;
    while (count < 32 && ps5_cache_shader("bounded", NULL, 0, blob, 1024 * 1024)) ++count;
    assert(count > 0 && count < 24);
    free(blob);
    ps5_hold_fight_cache(1); /* Closing mid-battle releases both holds. */
    assert(ps5_shader_writes_drain(2500));
    assert(finished == count + 3);
    return 0;
}
