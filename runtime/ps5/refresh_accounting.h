#pragma once
#include <stdint.h>

/* Every ordinary frame already pays for one battle step, even when two
 * frame ends fall between the same two refresh notifications. A later
 * notification cannot charge that step again. Track the signed difference
 * in sixtieths of a nanosecond-scaled second to avoid rounding each tick.
 * Do not create reports on a frame that has none, or cap a real long frame. */
struct Ps5RefreshClock {
    uint64_t last;
    int64_t credit;
};
static inline uint64_t ps5_elapsed_misses(struct Ps5RefreshClock *s,
                                         uint64_t now, uint64_t reported) {
    const int64_t unit = 1000000000;
    uint64_t last = s->last;
    s->last = now;
    if (!last || now <= last || now - last >= 250000000 || reported > 15) {
        s->credit = 0;
        return reported;
    }
    int64_t due = s->credit + (int64_t)(now - last) * 60 - unit;
    /* Allow the outstanding fraction to land on either side of vsync.
     * Carry that advance into the next call even if its report is zero.
     * A delayed signal can cover multiple frames. Allow that debt up to
     * the discontinuity threshold, never beyond a pause. */
    /* Two integer timestamps may straddle a tick by one nanosecond. */
    uint64_t whole = due > 60 ? (uint64_t)((due - 60 + unit - 1) / unit) : 0;
    uint64_t kept = reported < whole ? reported : whole;
    due -= (int64_t)kept * unit;
    s->credit = due > 15 * unit ? 15 * unit : due < -2 * unit ? -2 * unit : due;
    return kept;
}
