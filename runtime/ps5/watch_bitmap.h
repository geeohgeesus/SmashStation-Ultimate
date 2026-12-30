#pragma once

#include <stdint.h>
#include <string.h>

/* Locked, LSB-first page map. Read only bytes belonging to [begin,end).
 * The word search is PS5-only (little endian). memcpy permits any alignment. */
static inline uint64_t ps5_next_page(const unsigned char *bits, uint64_t begin, uint64_t end) {
    if (begin >= end) return end;
    uint64_t i = begin & ~7ull;
    if (begin != i) {
        unsigned byte = bits[i >> 3] & (0xffu << (begin & 7));
        if (byte) {
            i += __builtin_ctz(byte);
            return i < end ? i : end;
        }
        i += 8;
    }
    while (i < end && end - i >= 64) {
        uint64_t word;
        memcpy(&word, bits + (i >> 3), sizeof word);
        if (word) return i + __builtin_ctzll(word);
        i += 64;
    }
    for (; i < end; i += 8) {
        unsigned byte = bits[i >> 3];
        if (byte) {
            i += __builtin_ctz(byte);
            return i < end ? i : end;
        }
    }
    return end;
}
