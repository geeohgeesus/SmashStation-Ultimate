/* Use the PC port's own service manager and HIPC transport during the private
 * SDK test. Report the first request for an additional service to the caller. */
#include "boot_memory.h"
#include "../../../runtime/ipc.c"
#include "../../../runtime/vi_display.h"

int rt_trace;
_Noreturn void boot_reached(const char *format, ...);
void boot_report(const char *format, ...);
u32 boot_display_event(int vsync);

static char requested_service[9];
static char display_request[96];

static void pending_display(IpcObject *self, Ipc *ipc) {
    if (!strcmp(self->name, "vi:IHOSBinderDriver") && (ipc->command == 0 || ipc->command == 3))
        snprintf(display_request, sizeof display_request, "Game requested buffer transaction %u", ipc_u32(ipc, 4));
    else
        snprintf(display_request, sizeof display_request, "Game requested %s command %u", self->name, ipc->command);
    ipc->result = RESULT(10, 221);
}

static void startup_binder(IpcObject *self, Ipc *ipc) {
    /* As in the full VI service, the layer owns its binder for its entire lifetime. */
    if (ipc->command == 1) return;
    if (ipc->command == 2) ipc_copy_handle(ipc, boot_display_event(0));
    else pending_display(self, ipc);
}

static void requested_display(IpcObject *self, Ipc *ipc) {
    if (vi_display_command(ipc, startup_binder)) return;
    if (ipc->command == 5202 || ipc->command == 5203) ipc_copy_handle(ipc, boot_display_event(1));
    else pending_display(self, ipc);
}

static IpcObject *remember_service(const char *name) {
    static ViRoot vi = {requested_display};
    IpcObject *root = vi_open_root(name, &vi);
    if (root) {
        boot_report("Game opened display service %s", root->name);
        return root;
    }
    /* OpenSmash has no lm (SDK logging) server on PC either. Let its actual
     * service manager return NotRegistered so the SDK can take its fallback. */
    if (!strcmp(name, "lm")) {
        boot_report("Guest requested optional lm service; using OpenSmash's unregistered response");
        return NULL;
    }
    snprintf(requested_service, sizeof requested_service, "%s", name);
    return NULL;
}

static void startup_manager(IpcObject *self, Ipc *ipc) {
    dispatch_sm(self, ipc, remember_service);
}

void boot_ipc_destroy(void *session) {
    Session *s = session;
    free(s->object);
    free(s);
}

void boot_ipc_connect(Cpu *cpu) {
    char port[13];
    for (unsigned i = 0; i < sizeof port; ++i) {
        port[i] = *(const char *)boot_address(cpu->x[1] + i);
        if (!port[i]) {
            Session *s = open_manager(port, startup_manager);
            if (!s) boot_reached("Guest requested port %.12s", port);
            cpu->x[1] = kernel_new_session(s);
            cpu->x[0] = 0;
            boot_report("Guest connected to named port %s", port);
            return;
        }
    }
    boot_reached("Invalid guest port name");
}

void boot_ipc_request(Cpu *cpu, u32 number) {
    const u64 address = number == 0x21 ? cpu->tpidrro : cpu->x[0];
    const u64 length = number == 0x21 ? 0x100 : cpu->x[1];
    const u32 handle = (u32)cpu->x[number == 0x21 ? 0 : 2];
    Session *s = kernel_session_of(handle);
    if (!s) { cpu->x[0] = 0xE401; return; }  /* InvalidHandle */
    if (length < 64 || length > 0x1000 || (address & 3) || address > UINT64_MAX - length)
        boot_reached("Invalid guest IPC buffer");
    u8 *data = boot_address(address);
    if ((uintptr_t)boot_address(address + length - 1) - (uintptr_t)data != length - 1)
        boot_reached("Guest IPC buffer crosses a mapping");
    u32 *words = (u32 *)data;
    u32 type = words[0] & 0xffff;
    u32 raw_words = words[1] & 0x3ff;
    if (type != 4 && type != 5 && type != 6 && type != 7)
        boot_reached("Guest requested IPC type 0x%x", type);
    u32 head = 2;
    if (words[1] >> 31) {
        u32 flags = words[head++];
        if (flags & ~1u) boot_reached("Guest passed IPC handles");
        if (flags & 1) head += 2;
    }
    u32 nx = (words[0] >> 16) & 15, na = (words[0] >> 20) & 15, nb = (words[0] >> 24) & 15;
    u32 recv = (words[1] >> 10) & 15;
    u32 nc = recv < 2 ? 0 : recv == 2 ? 1 : recv - 2;
    if (nx > 8 || na > 8 || nb > 8 || nc > 8 || words[0] >> 28 || recv == 1)
        boot_reached("Game requested an unsupported descriptor layout for %s", s->object->name);
    u32 descriptors_end = head + 2 * nx + 3 * (na + nb);
    if (descriptors_end + raw_words + 2 * nc > length / 4)
        boot_reached("Invalid guest IPC descriptor length");
    for (u32 i = 0; i < nx; ++i, head += 2)
        if (!boot_guest_buffer_mapped(static_address(words[head], words[head + 1]), words[head] >> 16, 0))
            boot_reached("Invalid guest IPC send buffer");
    for (u32 i = 0; i < na + nb; ++i, head += 3) {
        IpcBuffer buf = buffer_desc(words + head);
        if (!boot_guest_buffer_mapped(buf.addr, buf.size, i >= na)) boot_reached("Invalid guest IPC mapped buffer");
    }
    for (u32 i = 0; i < nc; ++i) {
        const u32 *d = words + descriptors_end + raw_words + 2 * i;
        u64 addr = d[0] | ((u64)(d[1] & 0xffff) << 32);
        if (!boot_guest_buffer_mapped(addr, d[1] >> 16, 1)) boot_reached("Invalid guest IPC receive buffer");
    }
    u64 offset = ((address + head * 4 + 15) & ~UINT64_C(15)) - address;
    u64 end = ((u64)head + raw_words) * 4;
    if (end > length || offset + 16 > end) boot_reached("Invalid guest IPC header");
    u32 *raw = (u32 *)(data + offset);
    if (raw[0] != SFCI) boot_reached("Unknown guest IPC format");
    u32 command = raw[2];
    int control = type == 5 || type == 7;
    int manager = !strcmp(s->object->name, "sm:");
    if (control && command != 3)
        boot_reached("Game requested %s control command %u", s->object->name, command);
    if (!control && manager) {
        if (command > 1) boot_reached("Guest requested manager command %u", command);
        if (command == 1 && offset + 24 > end) boot_reached("Missing guest service name");
    }
    requested_service[0] = 0;
    display_request[0] = 0;
    cpu->x[0] = ipc_request(cpu, s, address, length);
    if (*requested_service) boot_reached("Guest requested service %s", requested_service);
    if (*display_request) boot_reached("%s", display_request);
    boot_report("%s handled %s command %u", s->object->name, control ? "control" : "client", command);
}
