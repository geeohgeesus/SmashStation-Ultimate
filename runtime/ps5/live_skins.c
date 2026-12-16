#include "live_skins.h"
#include "../mod_asset.h"
#include <stdio.h>
#include <stdlib.h>

typedef struct {
    unsigned width, height, size;
    uint8_t *from, *to;
    int used;
} Skin;
typedef struct {
    size_t count;
    Skin slots[SSU_MAX_SKINS];
    uint8_t data[];
} Set;
static Set *pending, *active;

int ps5_publish_skins(const Ps5Skin *pairs, size_t count) {
    if (count > SSU_MAX_SKINS || (count && !pairs)) return 0;
    size_t total = 0;
    for (size_t i = 0; i < count; ++i) {
        if (!pairs[i].before || !pairs[i].after || !pairs[i].size ||
            pairs[i].size > SSU_MAX_SKIN_BYTES - total) return 0;
        total += pairs[i].size;
    }
    Set *next = calloc(1, sizeof(*next) + 2 * total);
    if (!next) return 0;
    uint8_t *bytes = next->data;
    for (size_t i = 0; i < count; ++i) {
        ModAssetPayload a, b;
        const Ps5Skin *p = &pairs[i];
        if (!asset_pair(1, p->before, (u32)p->size, p->after, (u32)p->size, &a, &b)) goto reject;
        const uint8_t *footer = a.bytes + a.size;
        if (a.size < 1024 || asset_u32(footer+0x8c) != 1 || asset_u32(footer+0xa0) != 1) goto reject;
        for (size_t j = 0; j < next->count; ++j) {
            Skin *other = &next->slots[j];
            if (other->size == a.size && !memcmp(other->from, a.bytes, a.size)) goto reject;
        }
        Skin *s = &next->slots[next->count++];
        s->width = asset_u32(footer+0x84);
        s->height = asset_u32(footer+0x88);
        s->size = a.size;
        s->from = bytes;
        memcpy(bytes, a.bytes, a.size);
        bytes += a.size;
        s->to = bytes;
        memcpy(bytes, b.bytes, a.size);
        bytes += a.size;
    }
    free(__atomic_exchange_n(&pending, next, __ATOMIC_ACQ_REL));
    return 1;
reject:
    free(next);
    return 0;
}

/* Both operations below are serialized by the Vulkan renderer. The worker
 * touches only pending. A replaced snapshot never outlives this callback. */
int ps5_adopt_skins(void (*invalidate)(size_t)) {
    if (!__atomic_load_n(&pending, __ATOMIC_ACQUIRE)) return 0;
    Set *next = __atomic_exchange_n(&pending, NULL, __ATOMIC_ACQ_REL);
    if (!next) return 0;
    if (active) {
        for (size_t i = 0; i < active->count; ++i) invalidate(active->slots[i].size);
        free(active);
    }
    active = next;
    for (size_t i = 0; i < next->count; ++i) invalidate(next->slots[i].size);
    fprintf(stderr, "[mods] Active local texture replacements: %zu\n", next->count);
    return 1;
}

int ps5_skin_upload(uint8_t *snapshot, size_t size, unsigned width, unsigned height) {
    if (!active || !snapshot) return 0;
    for (size_t i = 0; i < active->count; ++i) {
        Skin *s = &active->slots[i];
        if (s->size != size || s->width != width || s->height != height ||
            memcmp(snapshot + size/2, s->from + size/2, 32) || memcmp(snapshot, s->from, size)) continue;
        memcpy(snapshot, s->to, size);
        if (!s->used) fprintf(stderr, "[mods] Live texture applied: %ux%u (%zu bytes)\n",width,height,size);
        s->used = 1;
        return 1;
    }
    return 0;
}
