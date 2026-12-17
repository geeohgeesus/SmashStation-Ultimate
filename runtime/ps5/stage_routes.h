#pragma once
#include <stdint.h>
#include <stdio.h>
#include <string.h>

/* 13.0.5 main. Every stage place has its own resource row. The row's first
 * three words identify the stage, form and place and are never changed. */
enum { SSU_STAGE_ROWS = 364, SSU_STAGE_LIMIT = 96, SSU_STAGE_FILES = 6 };
#define SSU_STAGE_TABLE 0x454a7e8ULL
#define SSU_STAGE_PICK  0x184a698ULL
#define SSU_STAGE_LOAD  0x178a9d4ULL
#define SSU_STAGE_MASK  0xffffffffffULL

typedef struct {
    uint32_t index, kind;
    uint64_t form, place, files[SSU_STAGE_FILES];
} SsuStageRow;
typedef struct {
    uint64_t ui, place, files[SSU_STAGE_FILES];
} SsuStageRoute;
typedef struct {
    SsuStageRoute entries[SSU_STAGE_LIMIT];
    SsuStageRow original[SSU_STAGE_LIMIT];
    uint64_t picks[3];
    unsigned count;
} SsuStageRoutes;

_Static_assert(sizeof(SsuStageRow) == 0x48 && sizeof(SsuStageRoute) == 64, "stage format");

/* The loader reads the active generation, never a binary supplied by a mod.
 * Resolve all targets against the user's unmodified table before writing. */
static inline int ssu_stage_read(SsuStageRoutes *routes, FILE *file, const SsuStageRow *table) {
    char magic[8];
    memset(routes, 0, sizeof *routes);
    if (fread(magic, 1, sizeof magic, file) != sizeof magic || memcmp(magic, "SSUSTG01", 8)) return 0;
    unsigned count = 0;
    for (;;) {
        SsuStageRoute rec;
        size_t n = fread(&rec, 1, sizeof rec, file);
        if (!n && feof(file) && !ferror(file)) break;
        if (n != sizeof rec || count == SSU_STAGE_LIMIT || !rec.ui || rec.ui > SSU_STAGE_MASK ||
            !rec.place || rec.place > SSU_STAGE_MASK || !rec.files[0]) return 0;
        for (unsigned f = 0; f < SSU_STAGE_FILES; ++f)
            if (rec.files[f] > SSU_STAGE_MASK) return 0;
        for (unsigned k = 0; k < count; ++k)
            if (routes->entries[k].ui == rec.ui && routes->entries[k].place == rec.place) return 0;
        unsigned pos = 0;
        while (pos < SSU_STAGE_ROWS && table[pos].place != rec.place) ++pos;
        if (pos == SSU_STAGE_ROWS || table[pos].index != pos || table[pos].form > 2) return 0;
        routes->original[count] = table[pos];
        routes->entries[count++] = rec;
    }
    routes->count = count;
    return count != 0;
}

static inline void ssu_stage_pick(SsuStageRoutes *routes, uint64_t slot, uint64_t ui) {
    if (slot < 3) routes->picks[slot] = ui & SSU_STAGE_MASK;
}

/* Called at stage setup, before the game's first resource read. The game
 * keeps three separate selections for stage morph and alternate forms.
 * Restore stock values on the next ordinary load of the same place. */
static inline int ssu_stage_load(const SsuStageRoutes *routes, SsuStageRow *table,
                                 uint64_t slot, uint32_t index) {
    if (slot >= 3 || index >= SSU_STAGE_ROWS) return 0;
    uint64_t ui = routes->picks[slot];
    const SsuStageRow *stock = NULL;
    const SsuStageRoute *redirect = NULL;
    for (unsigned i = 0; i < routes->count; ++i) {
        if (routes->original[i].index != index) continue;
        stock = &routes->original[i];
        if (routes->entries[i].ui == ui) {
            redirect = &routes->entries[i];
            break;
        }
    }
    if (!stock || stock->place != table[index].place) return 0;
    int changed = 0;
    for (unsigned i = 0; i < SSU_STAGE_FILES; ++i) {
        uint64_t file = redirect ? redirect->files[i] : 0;
        if (!file) file = stock->files[i];
        if (file == table[index].files[i]) continue;
        table[index].files[i] = file;
        changed = 1;
    }
    return !changed ? 0 : redirect ? 1 : -1;
}
