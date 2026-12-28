#pragma once
#include <stddef.h>

/* Only derived cache entries belong here. A failed write just means a future
 * launch may have to compile that shader again. */
typedef int (*Ps5WriteCache)(const char *, const void *, size_t);
void ps5_shader_writer_start(Ps5WriteCache store);
int ps5_cache_shader(const char *path, const void *header, size_t prefix, const void *data, size_t size);
int ps5_cache_compute(const char *path, const void *header, size_t prefix, const void *data, size_t size);
/* The existing writer serializes appends. Adjacent records for the same
 * destination can be flushed together, without a render-side file lock. */
int ps5_cache_records(Ps5WriteCache append, const void *records, size_t size);
void ps5_defer_shader_writes(unsigned ms);
void ps5_hold_fight_cache(int active);
int ps5_shader_writes_drain(unsigned ms);
