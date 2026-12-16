/* An upload can race with the game releasing its pages. Recover only from a read
 * of the current thread's guest source range. Destination and driver faults still
 * reach the runtime's ordinary crash handler. Included by host.c on PS5. */
#include <setjmp.h>
#include <signal.h>
#include <pthread.h>
#include <stdint.h>
#include <string.h>

struct GuestBufferRead {
    sigjmp_buf resume;
    uintptr_t start;
    size_t length;
    volatile uintptr_t fault;
    int saved_mask;
};
static _Thread_local struct GuestBufferRead *current_guest_buffer;
static int save_mask_on_each_read;

void ps5_guest_reads_save_mask(int enabled) {
    __atomic_store_n(&save_mask_on_each_read, enabled, __ATOMIC_RELAXED);
}

static void guest_buffer_fault(uintptr_t addr, const sigset_t *interrupted_mask) {
    struct GuestBufferRead *read = __atomic_load_n(&current_guest_buffer, __ATOMIC_ACQUIRE);
    if (read && addr >= read->start && addr - read->start < read->length) {
        read->fault = addr;
        /* The signal frame already has the interrupted thread's mask. Restore it
         * on a failed read so successful draw uploads need only save registers. */
        if (!read->saved_mask && pthread_sigmask(SIG_SETMASK, interrupted_mask, NULL) != 0) return;
        siglongjmp(read->resume, 1);
    }
}

enum GuestReadOperation { GUEST_COPY, GUEST_COMPARE, GUEST_TEXTURE_SAMPLE };

static int checked_guest_read(void *local, const void *guest, size_t size, enum GuestReadOperation op, uint64_t *fault) {
    struct GuestBufferRead read;
    read.start = (uintptr_t)guest;
    read.length = op == GUEST_TEXTURE_SAMPLE ? 0 : size;
    read.saved_mask = __atomic_load_n(&save_mask_on_each_read, __ATOMIC_RELAXED);
    struct GuestBufferRead *previous = __atomic_load_n(&current_guest_buffer, __ATOMIC_RELAXED);
    if (sigsetjmp(read.resume, read.saved_mask)) {
        __atomic_store_n(&current_guest_buffer, previous, __ATOMIC_RELEASE);
        *fault = read.fault;
        return -1;
    }
    __atomic_store_n(&current_guest_buffer, &read, __ATOMIC_RELEASE);
    int match = 1;
    if (op == GUEST_TEXTURE_SAMPLE) {
        /* Each sample may live in a different mapped page. Arm the guard only
         * around that word. A null source has the usual unmapped value of zero. */
        const void *const *words = guest;
        uint64_t hash = 1469598103934665603ull;
        size_t step = size >= 64 ? size / 64 : 1;
        for (size_t i = 0; i < size; i += step) {
            size_t off = i & ~(size_t)7;
            uint64_t word = 0;
            size_t count = size - off < sizeof word ? size - off : sizeof word;
            const void *source = *words++;
            if (source) {
                read.start = (uintptr_t)source;
                read.length = count;
                __atomic_signal_fence(__ATOMIC_SEQ_CST);
                memcpy(&word, source, count);
                __atomic_signal_fence(__ATOMIC_SEQ_CST);
                read.length = 0;
            }
            hash = (hash ^ word) * 1099511628211ull;
        }
        memcpy(local, &hash, sizeof hash);
    } else if (op == GUEST_COMPARE) match = memcmp(local, guest, size) == 0;
    else memcpy(local, guest, size);
    __atomic_store_n(&current_guest_buffer, previous, __ATOMIC_RELEASE);
    return match;
}

int rt_checked_guest_buffer(void *local, const void *guest, size_t size, int compare, uint64_t *fault) {
    return checked_guest_read(local, guest, size, compare ? GUEST_COMPARE : GUEST_COPY, fault);
}

int rt_checked_texture_samples(uint64_t *hash, const void *const *words, size_t size, uint64_t *fault) {
    return checked_guest_read(hash, words, size, GUEST_TEXTURE_SAMPLE, fault);
}
