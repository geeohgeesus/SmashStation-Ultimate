#pragma once
#include <stdint.h>

/* tools/csk.py edits a single row per character, in registration order.
 * A later value replaces that field only. A partial entry may omit either
 * the fighter kind or the costume range. Keep the runtime lookup in sync. */
enum { CSK_ROSTER_CAPACITY = 64 };
typedef struct { uint64_t ui_chara, base; int start; } Redirect;

static inline int csk_set_costume(Redirect *rows, uint32_t *count, uint64_t id, uint8_t start) {
    id &= 0xffffffffffULL;
    if (!id) return -1;
    for (uint32_t i = 0; i < *count; ++i) {
        if (rows[i].ui_chara != id) continue;
        int previous = rows[i].start;
        /* A zero color_start_index does not rewrite the database indices. */
        if (start && previous != start) rows[i] = (Redirect){id, 0, start};
        return previous;
    }
    if (*count < CSK_ROSTER_CAPACITY) rows[(*count)++] = (Redirect){id, 0, start};
    return -1;
}

static inline void csk_set_kind(uint64_t (*kinds)[2], uint32_t *count, uint64_t id,
                                uint64_t kind, Redirect *rows, uint32_t n) {
    id &= 0xffffffffffULL;
    kind &= 0xffffffffffULL;
    if (!id) return;
    for (uint32_t i = 0; i < *count; ++i) {
        if (kinds[i][0] != id) continue;
        if (kinds[i][1] != kind) {
            kinds[i][1] = kind;
            for (uint32_t j = 0; j < n; ++j)
                if (rows[j].ui_chara == id) rows[j].base = 0;
        }
        return;
    }
    if (*count < CSK_ROSTER_CAPACITY) {
        kinds[*count][0] = id;
        kinds[(*count)++][1] = kind;
    }
}
