#pragma once
#include <stdint.h>
#include <string.h>

/* Stock NROs arrive uncompressed. Match nso.Module and recomp.relocated_image
 * without rebuilding Python symbol lists or allocating another fighter image
 * while the renderer is running. The compiled module supplies symbol bindings.
 * The boot modules and mod files still use the normal offline builder. */
static inline uint32_t ssu_image_u32(const uint8_t *p) {
    uint32_t value;
    memcpy(&value, p, sizeof value);
    return value;
}

static inline uint64_t ssu_image_u64(const uint8_t *p) {
    uint64_t value;
    memcpy(&value, p, sizeof value);
    return value;
}

/* Both the console and the host tests are little-endian. Validate the source
 * completely before touching the non-overlapping destination. */
static const char *ssu_stock_image(uint8_t *out, size_t size, const uint8_t *src, size_t bytes,
                                   const char *build_id, uint64_t base) {
    if (bytes < 0x80 || bytes > size || memcmp(src + 0x10, "NRO0", 4)) return "invalid NRO header";
    uint64_t end = (uint64_t)ssu_image_u32(src + 0x30) + ssu_image_u32(src + 0x34);
    if (end < 0x80 || end > bytes) return "invalid data segment";
    char id[65];
    for (unsigned i = 0; i < 64; ++i) {
        unsigned byte = src[0x40 + i / 2];
        id[i] = "0123456789ABCDEF"[i % 2 ? byte & 15 : byte >> 4];
    }
    unsigned n = 64;
    while (n > 1 && id[n - 1] == '0') --n;
    id[n] = 0;
    if (strcmp(id, build_id)) return "compiled build ID mismatch";

    int64_t mod = ssu_image_u32(src + 4);
    if ((uint64_t)mod + 28 > end || memcmp(src + mod, "MOD0", 4)) return "invalid MOD0";
    int64_t dynamic = mod + (int32_t)ssu_image_u32(src + mod + 4);
    int64_t bss_end = mod + (int32_t)ssu_image_u32(src + mod + 12);
    uint64_t total = end + ssu_image_u32(src + 0x38);
    if (bss_end > 0 && (uint64_t)bss_end > total) total = (uint64_t)bss_end;
    if (size != total) return "compiled image size mismatch";
    if (dynamic < 0) return "invalid dynamic section";

    uint64_t tags[24] = {0};
    uint32_t seen = 0;
    for (uint64_t p = (uint64_t)dynamic; ; p += 16) {
        if (p + 16 > end) return "unterminated dynamic section";
        uint64_t tag = ssu_image_u64(src + p);
        if (!tag) break;
        if (tag < 24 && !(seen & (1u << tag))) {
            tags[tag] = ssu_image_u64(src + p + 8);
            seen |= 1u << tag;
        }
    }
    /* As in the compiler, the symbol count comes from DT_HASH or the distance
     * between DT_SYMTAB and DT_STRTAB. Never read strings past the data end. */
    uint64_t strings = tags[5], symbols = tags[6], count;
    if (strings > end || symbols > end) return "invalid symbol tables";
    if (seen & (1u << 4)) {
        if (tags[4] > end - 8) return "invalid symbol count";
        count = ssu_image_u32(src + tags[4] + 4);
    } else {
        if (!(seen & (1u << 5)) || !(seen & (1u << 6)) || strings < symbols)
            return "missing symbol tables";
        count = (strings - symbols) / 24;
    }
    if (count && (!(seen & (1u << 6)) || count > (end - symbols) / 24)) return "truncated symbols";
    for (uint64_t i = 0; i < count; ++i) {
        uint32_t name = ssu_image_u32(src + symbols + 24 * i);
        if (name && (!(seen & (1u << 5)) || name >= end - strings ||
                     !memchr(src + strings + name, 0, end - strings - name)))
            return "invalid symbol name";
    }

    /* Read DT_RELA then DT_JMPREL in input order, including BSS targets.
     * Only R_AARCH64_RELATIVE belongs here. The runtime binds imports later. */
    static const unsigned tables[][2] = {{7, 8}, {23, 2}};
    for (int write = 0; write <= 1; ++write) {
        if (write) {
            memcpy(out, src, end);
            memset(out + end, 0, size - end);
        }
        for (unsigned t = 0; t < 2; ++t) {
            unsigned addr = tables[t][0], length = tables[t][1];
            if (!(seen & (1u << addr))) continue;
            uint64_t at = tags[addr], span = tags[length];
            if (!(seen & (1u << length)) || at > end || span > end - at || span % 24)
                return "invalid relocation table";
            for (uint64_t p = at; p < at + span; p += 24) {
                if (ssu_image_u32(src + p + 8) != 1027) continue;
                uint64_t offset = ssu_image_u64(src + p), addend = ssu_image_u64(src + p + 16);
                uint64_t value = base + addend;
                if (offset > size - 8 || (addend > INT64_MAX ? value > base : value < base))
                    return "invalid relative relocation";
                if (write) memcpy(out + offset, &value, 8);
            }
        }
    }
    return NULL;
}
