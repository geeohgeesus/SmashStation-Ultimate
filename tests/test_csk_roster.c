/* Exercise registration order without any game or plugin data. */
#include <assert.h>
#include "../runtime/csk_roster.h"

int main(void) {
    Redirect rows[CSK_ROSTER_CAPACITY] = {0};
    uint64_t kinds[CSK_ROSTER_CAPACITY][2] = {0};
    uint32_t n = 0, k = 0;
    const uint64_t id = 42;

    /* Two plugins publish the same character. The last supplied fields
     * must win, even when some registrations update just one field. */
    csk_set_kind(kinds, &k, id, 10, rows, n);
    assert(csk_set_costume(rows, &n, id, 66) == -1);
    rows[0].base = 10;
    csk_set_kind(kinds, &k, id, 11, rows, n);
    assert(!rows[0].base && rows[0].start == 66);
    assert(csk_set_costume(rows, &n, id, 120) == 66);
    assert(n == 1 && k == 1 && kinds[0][1] == 11);
    assert(rows[0].ui_chara == id && rows[0].start == 120);

    /* Repeated registration, a zero index, and tagged IDs. */
    rows[0].base = 11;
    assert(csk_set_costume(rows, &n, id, 120) == 120);
    assert(csk_set_costume(rows, &n, id, 0) == 120);
    assert(rows[0].base == 11 && rows[0].start == 120);
    assert(csk_set_costume(rows, &n, id | (1ULL << 56), 66) == 120);
    csk_set_kind(kinds, &k, id, 10, rows, n);
    assert(rows[0].start == 66 && !rows[0].base && kinds[0][1] == 10);
    assert(n == 1 && k == 1);

    for (uint32_t i = 1; i <= CSK_ROSTER_CAPACITY; ++i) {
        csk_set_costume(rows, &n, id + i, 24);
        csk_set_kind(kinds, &k, id + i, 4, rows, n);
    }
    assert(n == CSK_ROSTER_CAPACITY && k == CSK_ROSTER_CAPACITY);
    /* An overwrite must work even at capacity. */
    assert(csk_set_costume(rows, &n, id, 120) == 66);
    csk_set_kind(kinds, &k, id, 11, rows, n);
    assert(n == CSK_ROSTER_CAPACITY && k == CSK_ROSTER_CAPACITY);
    assert(rows[0].start == 120 && kinds[0][1] == 11);
    assert(rows[1].start == 24 && kinds[1][1] == 4);
    assert(rows[n - 1].ui_chara == id + n - 1);
    return 0;
}
