#pragma once
#include <stddef.h>
#include <stdint.h>

typedef int (*Ps5RomRead)(void *source, uint64_t offset, void *dst, size_t bytes);
/* The owner keeps the immutable bytes alive until unmount, including aliases. */
typedef const unsigned char *(*Ps5StockMotion)(const char *relative, size_t *size);
extern Ps5StockMotion ps5_stock_motion;

/* The launcher owns source for the lifetime of a game. Attach and detach only while
 * there are no guest threads or file handles using the filesystem. */
int ps5_mount_romfs(void *source, uint64_t bytes, Ps5RomRead read);
void ps5_unmount_romfs(void);

/* Fill the module's final data buffer synchronously. The input belongs to the
 * game and remains read-only throughout the call. */
typedef int (*Ps5PrepareNro)(void *image, const char *name, const char *build_id,
                             uint64_t base, size_t image_size, const void *raw, size_t raw_size);
extern Ps5PrepareNro ps5_prepare_nro;
/* Persist infrequent startup milestones even before the first status flush. */
extern void (*ps5_startup_note)(const char *message);
/* While the guest starts, the launcher pumps its last screen on the waiting
 * thread. The renderer synchronously releases it before probing VideoOut. */
extern int (*ps5_loading_screen)(int release);
int ps5_begin_reports(const char *folder, uint64_t run);
static inline void ps5_note(const char *message) {
    if (ps5_startup_note) ps5_startup_note(message);
}
/* Called synchronously while Skyline owns the registered file list. */
extern int (*ps5_mod_files)(int finished);
