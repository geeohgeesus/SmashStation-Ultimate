/* Shared POSIX initialization of the OpenSmash runtime locks. */
void InitializeCriticalSection(CRITICAL_SECTION *cs) {
    pthread_mutexattr_t a;
    pthread_mutexattr_init(&a);
    pthread_mutexattr_settype(&a, PTHREAD_MUTEX_RECURSIVE);
    pthread_mutex_init(&cs->m, &a);
    pthread_mutexattr_destroy(&a);
#if defined(__APPLE__) || defined(__PROSPERO__)
    cs->OwningThread = 0;
    cs->depth = 0;
#endif
}

BOOL InitOnceExecuteOnce(PINIT_ONCE once, PINIT_ONCE_FN fn, PVOID param, LPVOID *context) {
    if (__atomic_load_n(&once->done, __ATOMIC_ACQUIRE)) return TRUE;
    pthread_mutex_lock(&once->m);
    BOOL ok = TRUE;
    if (!once->done) {
        ok = fn(once, param, context);
        if (ok) __atomic_store_n(&once->done, 1, __ATOMIC_RELEASE);
    }
    pthread_mutex_unlock(&once->m);
    return ok;
}
