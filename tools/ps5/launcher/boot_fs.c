/* Exercise the same filesystem initializer the player calls from nninitStartup. */
#define OPENSMASH_POSIX_ROMFS 1
#include "../../../runtime/hle_fs.c"

_Noreturn void boot_reached(const char *, ...);
void boot_report(const char *, ...);
static int initializing;
static unsigned file_reads;

void mod_refresh_file_opened(const char *path) {
    /* Only a loose texture from a mod can reach this callback. */
    boot_reached("Guest requested a loose mod texture: %.64s", path);
}

void boot_note_file_read(unsigned result) {
    ++file_reads;
    if (file_reads <= 4 || result)
        boot_report("Game file read %u returned %#x", file_reads, result);
}

/* This startup check runs the base game without the optional mod loaders. */
void boot_mount_game_rom(Cpu *cpu) {
    const char *name = P(char, cpu->x[0]);
    u32 result = mount_game_rom(name);
    boot_report("Game requested RomFS mount %.31s (result %#x)", name, result);
    cpu->x[0] = result;
}

void boot_open_game_files(Cpu *cpu) {
    if (initializing) boot_reached("Game data initialization failed. Reopen after checking game files");
    if (!rt_data_dir || !*rt_data_dir) boot_reached("Guest requested game filesystem");
#ifdef __PROSPERO__
    if (!stream_read) boot_reached("Game filesystem is not mounted");
#else
    char config[1200];
    int n = snprintf(config, sizeof config, "%s/romfs.cfg", rt_data_dir);
    if (n < 0 || (size_t)n >= sizeof config) rt_fatal("Game data directory path too long");
    FILE *file = fopen(config, "rb");
    if (!file) boot_reached("Guest requested game filesystem. Prepared data unavailable");
    fclose(file);
#endif
    initializing = 1;
    hle__ZN2nn2fs12SetAllocatorEPFPvmEPFvS1_mE(cpu);
    u32 dir = NONE, item = NONE;
    if (!rom_lookup("/data.arc", &dir, &item) || item == NONE) rt_fatal("Game filesystem has no data.arc");
    RomFile *arc = rom_file(item);
    u64 tag, tail;
    if (arc->size < 16 || !rom_read(rom.data + arc->offset, &tag, sizeof tag) ||
        !rom_read(rom.data + arc->offset + arc->size - sizeof tail, &tail, sizeof tail))
        rt_fatal("Cannot read both ends of data.arc");
    initializing = 0;
    boot_report("Opened game filesystem and read both ends of data.arc (%llu bytes)", (unsigned long long)arc->size);
}

void boot_release_game_mounts(void) {
    /* Called after every guest worker joins. This check only registers M_ROM. */
    for (size_t i = 0; i < sizeof mounts / sizeof *mounts; ++i) {
        if (mounts[i].kind != M_ROM) continue;
        EnterCriticalSection(&lock);
        for (size_t j = 1; j < sizeof handles / sizeof *handles; ++j) {
            if (!handles[j].used || handles[j].mount != mounts[i].id) continue;
            rb_closing(&handles[j]);
            memset(&handles[j], 0, sizeof handles[j]);
        }
        mounts[i].kind = 0;
        LeaveCriticalSection(&lock);
    }
    file_reads = 0;
    initializing = 0;
}
