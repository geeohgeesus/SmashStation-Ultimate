#pragma once

#include <stdint.h>
/* Borrow the display name from the immutable boot selection. The launcher
 * walks its own folders and streams each relative path and size once. */
typedef struct { const char *name; uint64_t sum; int files; } SsuNetMod;
int ssu_net_mod_file(SsuNetMod *mod, const char *relative, uint64_t size);
int ssu_prepare_net_mods(const SsuNetMod *roots, int count, int patches);
