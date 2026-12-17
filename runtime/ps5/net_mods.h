#pragma once

/* Strings borrowed from the launcher's immutable boot selection, never retained. */
typedef struct { const char *path, *name; } SsuNetMod;
int ssu_prepare_net_mods(const SsuNetMod *roots, int count, int patches);
