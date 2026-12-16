/* The three VI service roots provide the same application display interface. */
#pragma once
#include "ipc.h"

typedef struct ViRoot {
    void (*display)(IpcObject *, Ipc *);
} ViRoot;

static void vi_root_command(IpcObject *self, Ipc *ipc) {
    const ViRoot *root = self->state;
    if (ipc->command <= 2)
        ipc_object(ipc, ipc_new_object("vi:IApplicationDisplayService", root->display, NULL));
    else
        ipc_unknown(ipc, self);
}

static IpcObject *vi_open_root(const char *name, ViRoot *root) {
    static const char *const names[] = {"vi:u", "vi:s", "vi:m"};
    for (unsigned i = 0; i < sizeof names / sizeof *names; ++i)
        if (!strcmp(name, names[i])) return ipc_new_object(names[i], vi_root_command, root);
    return NULL;
}
