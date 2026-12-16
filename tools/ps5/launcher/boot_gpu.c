/* The base game's GPU device table, capabilities and virtual address space. */
#include "../../../runtime/hle_nv.c"

_Noreturn void boot_reached(const char *, ...);
void boot_report(const char *, ...);

/* Startup runs GPU submissions synchronously. Until the first render request
 * all engine state and uploads live in guest RAM. There is no display slot,
 * rollback history or renderer cache to notify at this point. */
int gpu_threaded(void) { return 0; }
void gpu_queue_drain(void) {}
void vi_ready_submit(void) {}
u32 vi_lat_tick(void) { return 0; }
void gpu_rb_wrote(u64 address, u64 size) { (void)address; (void)size; }
void gpu_rb_semaphore(u64 address) { (void)address; }
static void gpu_idle(void) {}
static int draw_logging(void) { return 0; }
static void written(u64 va, u64 size) { (void)va; (void)size; }
static int copy_resident(u64 dst, u64 src, u64 length) {
    (void)dst; (void)src; (void)length;
    return 0; /* The command processor performs the copy in guest memory. */
}
static void draw(const u32 *regs, const CbBinding cb[STAGES][18], int indexed) {
    (void)regs; (void)cb;
    boot_reached("Guest requested a %s draw", indexed ? "vertex-indexed" : "nonindexed");
}
static void clear(const u32 *regs, u32 arg) {
    (void)regs;
    boot_reached("Guest requested a render-target clear (mask %#x)", arg);
}
static void dispatch(const u32 *regs, const u32 *qmd) {
    (void)regs; (void)qmd;
    boot_reached("Guest requested compute dispatch");
}
static void blit(const u32 *regs) {
    (void)regs;
    boot_reached("Guest requested a 2D render-target blit");
}
static void present(u64 address, u32 width, u32 height) {
    (void)address;
    boot_reached("Guest requested presentation at %ux%u", width, height);
}
static void forget_mapping(u64 va, u64 size) {
    boot_report("Guest invalidated %llu mapped GPU bytes at %#llx", (unsigned long long)size, (unsigned long long)va);
}
GfxBackend gfx_backend = {
    .draw = draw, .clear = clear, .dispatch = dispatch, .blit2d = blit, .present = present,
    .copy_resident = copy_resident, .resident_flush = written, .resident_written = written,
    .stream_wrote = written, .guest_wrote = written, .stream_end = gpu_idle, .gpu_unmapped = forget_mapping,
    .draw_logging = draw_logging
};

extern u64 gpu_stat_methods;
static u32 run_submission(u32 fd, u64 header, u64 entries, u32 count) {
    u64 before = gpu_stat_methods;
    u32 result = submit(fd, header, entries, count);
    boot_report("Game GPU submission: %u lists, %llu methods, channel %u, fence %u:%u",
                count, (unsigned long long)(gpu_stat_methods - before), fd, ld32(header + 16), ld32(header + 20));
    return result;
}

void boot_release_game_devices(void) {
    gpu_release_channels();
    memset(gpu_syncpt_min, 0, sizeof gpu_syncpt_min);
    memset(gpu_syncpt_max, 0, sizeof gpu_syncpt_max);
    memset(files, 0, sizeof files);
    memset(gpu_maps, 0, sizeof gpu_maps);
    memset(nvmap_refs, 0, sizeof nvmap_refs);
    for (size_t i = 0; i < TOP_COUNT; ++i) {
        if (!page_dir[i]) continue;
        free(page_dir[i]);
        page_dir[i] = NULL;
    }
    free(map_sizes);
    map_sizes = NULL;
    map_count = map_cap = 0;
    as_kept();
    next_handle = 1;
    nvmap_nfreed = nvmap_nspare = 0;
    nv_rb_gen = 0;
    next_va = FIRST_ALLOC_VA;
    next_syncpoint = 20;
    nsyncpt_free = syncpt_opens = 0;
}

void boot_gpu_ioctl(Cpu *cpu, unsigned variant) {
    u32 fd = (u32)cpu->x[0], request = (u32)cpu->x[1];
    if (fd >= sizeof files / sizeof *files || !files[fd].kind) {
        cpu->x[0] = NV_BAD_PARAMETER;
        return;
    }
    u32 kind = files[fd].kind, result;
    const char *device;
    /* The guest scheduler serializes these nonblocking requests. A failed
     * guest read can unwind the test here without stranding a device lock. */
    if (kind == DEV_CTRL_GPU) {
        device = "control";
        result = ctrl_gpu(request & 255, cpu->x[2], request,
                          variant == 3 ? cpu->x[4] : 0, variant == 3 ? cpu->x[5] : 0);
    } else if (kind == DEV_AS) {
        device = "address-space";
        result = address_space(request & 255, cpu->x[2], request);
        if ((request & 255) == 0x06 && result == NV_OK) {
            u64 va = ld64(cpu->x[2] + 0x20);
            boot_report("Game mapped GPU address %#llx to guest buffer %#llx",
                        (unsigned long long)va, (unsigned long long)gpu_va_to_guest(va));
        }
    } else if (kind == DEV_NVMAP) {
        device = "buffer";
        result = nvmap(request & 255, cpu->x[2], request);
    } else if (kind == DEV_CHANNEL) {
        device = "channel";
        result = channel(fd, (request >> 8) & 255, request & 255, cpu->x[2], request,
                         variant == 2 ? cpu->x[4] : 0, variant == 2 ? cpu->x[5] : 0, run_submission);
    } else if (kind == DEV_CTRL) {
        device = "syncpoint";
        result = ctrl(request & 255, cpu->x[2], request);
    } else {
        boot_reached("Guest requested graphics device %u operation %#x", kind, request);
    }
    boot_report("Game graphics %s request %#x returned %#x", device, request, result);
    cpu->x[0] = result;
}
