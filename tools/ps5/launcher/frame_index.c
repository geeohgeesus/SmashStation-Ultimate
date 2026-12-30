/* The console player is a single long-lived library. LLVM's dynamic frame
 * registry scans every registered entry on a lookup. Cache its verified
 * ranges once, keeping the original lookup path for all other images. */
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
#include <stddef.h>

extern void __unw_remove_dynamic_eh_frame_section(uintptr_t);
extern void __real___unw_add_dynamic_eh_frame_section(uintptr_t);
extern void __unw_iterate_dwarf_unwind_cache(void (*)(uintptr_t, uintptr_t, uintptr_t, uintptr_t));
extern uintptr_t original_find(uintptr_t, uintptr_t)
    __asm__("__real__ZN9libunwind13DwarfFDECacheINS_17LocalAddressSpaceEE7findFDEEmm");
uintptr_t indexed_find(uintptr_t, uintptr_t)
    __asm__("__wrap__ZN9libunwind13DwarfFDECacheINS_17LocalAddressSpaceEE7findFDEEmm");
extern void opensmash_log(const char *, ...);

typedef struct { uintptr_t start, end, fde; } Frame;
static Frame *ranges;
static size_t published, used, capacity;
static uintptr_t image;
static unsigned long long hits;

static void collect(uintptr_t start, uintptr_t end, uintptr_t fde, uintptr_t mh) {
    if (mh != image || start >= end || !fde) return;
    if (used < capacity) ranges[used] = (Frame){start, end, fde};
    ++used;
}

static int by_start(const void *a, const void *b) {
    uintptr_t x = ((const Frame *)a)->start, y = ((const Frame *)b)->start;
    return (x > y) - (x < y);
}

void __wrap___unw_add_dynamic_eh_frame_section(uintptr_t section) {
    __real___unw_add_dynamic_eh_frame_section(section);
    if (image || !section) return;
    image = section;
    __unw_iterate_dwarf_unwind_cache(collect);
    if (!used || used > 2000000 || !(ranges = malloc(used * sizeof(*ranges)))) return;
    capacity = used;
    used = 0;
    __unw_iterate_dwarf_unwind_cache(collect);
    if (used != capacity) goto fallback;
    qsort(ranges, used, sizeof(*ranges), by_start);
    /* With overlapping entries, prefer the original first-match semantics. */
    for (size_t i = 1; i < used; ++i)
        if (ranges[i].start < ranges[i-1].end) goto fallback;
    __atomic_store_n(&published, used, __ATOMIC_RELEASE);
    /* All of this permanent image's ranges are now indexed. Remove only
     * that registration. A host frame that misses the index must not scan
     * the whole game, and the original cache still serves other modules. */
    __unw_remove_dynamic_eh_frame_section(section);
    opensmash_log("Indexed %zu local player frame records", used);
    return;
fallback:
    free(ranges);
    ranges = NULL;
    opensmash_log("Using the standard frame registry");
}

static uintptr_t player_frame(uintptr_t pc) {
    size_t lo = 0, hi = __atomic_load_n(&published, __ATOMIC_ACQUIRE);
    if (hi && ranges[0].start <= pc && pc < ranges[hi-1].end) {
        /* Both phases of the unwinder visit the same call sites. The table is
         * permanent once published. Cache an index only and check the actual
         * interval on every hit, including collisions between worker threads. */
        static uint32_t recent[1024];
        size_t slot = ((pc >> 4) ^ (pc >> 14)) & 1023;
        uint32_t i = __atomic_load_n(recent + slot, __ATOMIC_RELAXED);
        if (i < hi && ranges[i].start <= pc && pc < ranges[i].end) return ranges[i].fde;
        while (lo < hi) {
            size_t mid = lo + (hi-lo)/2;
            if (pc < ranges[mid].start) hi = mid;
            else if (pc >= ranges[mid].end) lo = mid+1;
            else {
                __atomic_store_n(recent + slot, (uint32_t)mid, __ATOMIC_RELAXED);
                return ranges[mid].fde;
            }
        }
    }
    return 0;
}

uintptr_t indexed_find(uintptr_t mh, uintptr_t pc) {
    uintptr_t fde = player_frame(pc);
    if (fde) {
        __atomic_add_fetch(&hits, 1, __ATOMIC_RELAXED);
        return fde;
    }
    return original_find(mh, pc);
}


/* This SDK's static image search checks the eboot's .eh_frame bounds even
 * when the cache found a frame in another image. Returning a static miss
 * for a verified player PC sends the cursor straight to libunwind's normal
 * dynamic lookup and decoder instead of a full scan of the eboot. */
extern _Bool original_static(void *, uintptr_t, const void *, unsigned)
    __asm__("__real__ZN9libunwind12UnwindCursorINS_17LocalAddressSpaceENS_16Registers_x86_64EE23getInfoFromDwarfSectionEmRKNS_18UnwindInfoSectionsEj");
_Bool indexed_static(void *, uintptr_t, const void *, unsigned)
    __asm__("__wrap__ZN9libunwind12UnwindCursorINS_17LocalAddressSpaceENS_16Registers_x86_64EE23getInfoFromDwarfSectionEmRKNS_18UnwindInfoSectionsEj");
_Bool indexed_static(void *cursor, uintptr_t pc, const void *sections, unsigned hint) {
    if (player_frame(pc)) return 0;
    return original_static(cursor, pc, sections, hint);
}

unsigned long long ssu_index_lookups(void) { return __atomic_load_n(&hits, __ATOMIC_RELAXED); }
