#pragma once
#include <stddef.h>

/* The game thread owns the live save. The menu only queues a request. */
typedef int (*Ps5UnlockRoster)(void *system_save, size_t size);
extern Ps5UnlockRoster ps5_unlock_roster;
void ps5_request_roster_unlock(void);
void ps5_update_roster(void);
