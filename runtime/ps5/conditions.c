/* POSIX waits for the runtime's Windows-style condition variables. Waiters
 * own their native conditions, so a saved guest thread never copies a live
 * pthread_cond_t and a condition may be used with either type of host lock. */
#include <errno.h>
#include <time.h>
#include <windows.h>

#if defined(__PROSPERO__) || defined(OPENSMASH_PS5_STARTUP)
#include "../linux/posix_init.inc"
#endif

typedef struct Waiter {
    struct Waiter *next;
    CONDITION_VARIABLE *cv;
    pthread_cond_t changed;
    int signalled;
} Waiter;

static pthread_mutex_t wait_lock = PTHREAD_MUTEX_INITIALIZER;
static Waiter *waiting;
static pthread_once_t wait_once = PTHREAD_ONCE_INIT;
static pthread_condattr_t wait_attributes;
static const pthread_condattr_t *wait_attr;
static clockid_t wait_clock = CLOCK_REALTIME;

static void init_wait_clock(void) {
#if defined(__PROSPERO__) || defined(__linux__)
    if (pthread_condattr_init(&wait_attributes)) return;
    if (!pthread_condattr_setclock(&wait_attributes, CLOCK_MONOTONIC)) {
        wait_attr = &wait_attributes;
        wait_clock = CLOCK_MONOTONIC;
    } else {
        pthread_condattr_destroy(&wait_attributes);
    }
#endif
}

static void wake(CONDITION_VARIABLE *cv, int all) {
    pthread_mutex_lock(&wait_lock);
    __atomic_add_fetch(&cv->seq, 1, __ATOMIC_SEQ_CST);
    for (Waiter *w = waiting; w; w = w->next) {
        if (w->cv != cv || w->signalled) continue;
        w->signalled = 1;
        pthread_cond_signal(&w->changed);
        if (!all) break;
    }
    pthread_mutex_unlock(&wait_lock);
}

void WakeConditionVariable(CONDITION_VARIABLE *cv) { wake(cv, 0); }
void WakeAllConditionVariable(CONDITION_VARIABLE *cv) { wake(cv, 1); }

static BOOL sleep_on(CONDITION_VARIABLE *cv, CRITICAL_SECTION *cs, SRWLOCK *srw, DWORD ms, ULONG flags) {
    Waiter waiter = {.cv = cv};
    struct timespec end;
    pthread_once(&wait_once, init_wait_clock);
    if (ms != INFINITE) {
        if (clock_gettime(wait_clock, &end)) { SetLastError(ERROR_INVALID_PARAMETER); return FALSE; }
        end.tv_sec += ms / 1000;
        end.tv_nsec += (long)(ms % 1000) * 1000000;
        if (end.tv_nsec >= 1000000000) { end.tv_nsec -= 1000000000; end.tv_sec++; }
    }
    if (pthread_cond_init(&waiter.changed, wait_attr)) { SetLastError(ERROR_NOT_ENOUGH_MEMORY); return FALSE; }
    pthread_mutex_lock(&wait_lock);
    waiter.next = waiting;
    waiting = &waiter;
    if (cs) LeaveCriticalSection(cs);
    else pthread_rwlock_unlock(&srw->l);
    int rc = 0;
    while (!waiter.signalled && !rc) {
        rc = ms == INFINITE ? pthread_cond_wait(&waiter.changed, &wait_lock)
                            : pthread_cond_timedwait(&waiter.changed, &wait_lock, &end);
    }
    Waiter **link = &waiting;
    while (*link != &waiter) link = &(*link)->next;
    *link = waiter.next;
    pthread_mutex_unlock(&wait_lock);
    pthread_cond_destroy(&waiter.changed);
    if (cs) EnterCriticalSection(cs);
    else if (flags & CONDITION_VARIABLE_LOCKMODE_SHARED) AcquireSRWLockShared(srw);
    else AcquireSRWLockExclusive(srw);
    if (waiter.signalled) return TRUE;
    SetLastError(rc == ETIMEDOUT ? WAIT_TIMEOUT : ERROR_INVALID_PARAMETER);
    return FALSE;
}

BOOL SleepConditionVariableCS(CONDITION_VARIABLE *cv, CRITICAL_SECTION *cs, DWORD ms) {
    return sleep_on(cv, cs, NULL, ms, 0);
}

BOOL SleepConditionVariableSRW(CONDITION_VARIABLE *cv, SRWLOCK *lock, DWORD ms, ULONG flags) {
    return sleep_on(cv, NULL, lock, ms, flags);
}
