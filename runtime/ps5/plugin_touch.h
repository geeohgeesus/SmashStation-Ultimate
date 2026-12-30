#pragma once

/* ImGui asks for the single-contact overload on its first frame. The game
 * uses TouchScreenState<16>, with a separate sampling counter. Like the
 * game's docked display, the plugin surface has no touch contacts. */
static void ssu_plugin_touch(Cpu *c) {
    static u64 sequence;
    if (!c->x[0]) return;
    u64 sample = __atomic_add_fetch(&sequence, 1, __ATOMIC_RELAXED);
    st64(c->x[0], sample);
    st32(c->x[0] + 8, 0);
    if (sample == 1) ps5_note("Plugin input: first single-touch read, docked");
}

static void ssu_plugin_input_init(void) {
    /* The game is already linked. Bind only new imports, before the first
     * plugin module loads. No changes to existing game or controller reads. */
    if (!rt_wrap_symbol("_ZN2nn3hid19GetTouchScreenStateILm1EEEvPNS0_16TouchScreenStateIXT_EEE",
                        ssu_plugin_touch))
        ps5_note("Plugin input: single-touch export unavailable");
}
