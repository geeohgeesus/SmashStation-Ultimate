#pragma once
#include <stddef.h>
#include <stdint.h>
#include <string.h>

/* data.arc stores each 40-bit hash in the first five little-endian bytes.
 * Keep equal hashes in input order and carry all three index bytes unchanged.
 * Five stable counting passes replace hundreds of thousands of short objects. */
static inline void ssu_sort_hashes(const uint8_t *input, size_t bytes, uint8_t *output, uint8_t *scratch) {
    const uint8_t *src = input;
    for (unsigned n = 0; n < 5; ++n) {
        size_t pos[256] = {0};
        uint8_t *dst = n & 1 ? scratch : output;
        for (size_t i = 0; i < bytes; i += 8)
            ++pos[src[i+n]];
        size_t at = 0;
        for (unsigned j = 0; j < 256; ++j) {
            size_t count = pos[j];
            pos[j] = at;
            at += count * 8;
        }
        for (size_t i = 0; i < bytes; i += 8) {
            unsigned b = src[i+n];
            memcpy(dst + pos[b], src+i, 8);
            pos[b] += 8;
        }
        src = dst;
    }
}
