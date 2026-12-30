#pragma once

/* The script tables only grow, under scripts_lock. Snapshot functions, never
 * pointers into reallocatable arrays. Registration of any category can change
 * a costume claim. Common callbacks keep their original relative order. */
enum { PS5_LINE_BATCH = 8 };
typedef struct {
    u64 version, agent, common;
    int slot, is_claimed;
    u32 next, limit, count;
    struct { u64 function; u32 index; } call[PS5_LINE_BATCH];
} Ps5LinePlan;

/* Caller holds the scripts read lock. Bound each pass, not the total number
 * of callbacks. New registrations take effect with the next invocation. */
static void ps5_fill_lines(Ps5LinePlan *p) {
    p->count = 0;
    while (p->next < p->limit && p->count < PS5_LINE_BATCH) {
        u32 i = p->next++;
        const LineCallback *line = &lines[i];
        if (line->line != LINE_MAIN) continue;
        if (line->agent == p->agent) {
            if (p->is_claimed < 0) p->is_claimed = claimed(p->agent, p->slot);
            if (!for_slot(line->costume, p->is_claimed, p->slot)) continue;
        } else if (line->agent != p->common) continue;
        p->call[p->count].index = i;
        p->call[p->count++].function = line->function;
    }
}

static Ps5LinePlan ps5_lines_for(u64 agent, int slot, u64 common) {
    static _Thread_local Ps5LinePlan cache[32];
    Ps5LinePlan *entry = &cache[(agent ^ (agent >> 16) ^ ((u32)slot * 13u)) & 31u];
    u64 version = __atomic_load_n(&script_version, __ATOMIC_ACQUIRE);
    if (entry->agent != agent || entry->common != common || entry->slot != slot || entry->version != version) {
        AcquireSRWLockShared(&scripts_lock);
        *entry = (Ps5LinePlan){ .version = __atomic_load_n(&script_version, __ATOMIC_ACQUIRE),
            .agent = agent, .common = common, .slot = slot, .is_claimed = -1, .limit = line_n };
        ps5_fill_lines(entry);
        ReleaseSRWLockShared(&scripts_lock);
    }
    /* Return by value. A plugin can reenter this path with a different fighter. */
    return *entry;
}
