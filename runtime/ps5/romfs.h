#pragma once
#include <stddef.h>
#include <stdint.h>

typedef int (*Ps5RomRead)(void *source, uint64_t offset, void *dst, size_t bytes);

/* The launcher owns source for the lifetime of a game. Attach and detach only while
 * there are no guest threads or file handles using the filesystem. */
int ps5_mount_romfs(void *source, uint64_t bytes, Ps5RomRead read);
void ps5_unmount_romfs(void);

/* Produce the data image for a compiled module when the game opens its NRO. */
typedef int (*Ps5PrepareNro)(const char *folder, const char *name, const char *build_id,
                             uint64_t base, size_t image_size, const void *raw, size_t raw_size);
extern Ps5PrepareNro ps5_prepare_nro;
