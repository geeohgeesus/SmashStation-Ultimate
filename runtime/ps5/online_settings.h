#pragma once
/* Both the menu and the relay read online_server.txt. Retired private test
 * modes must never be treated as server names or carry over a room code.
 * Only change the parsed value. Reading the menu never rewrites settings. */
static inline void ssu_lobby_selection(char *host, char *code) {
    if (!_stricmp(host, "lan") || !_stricmp(host, "lan-host")) {
        strcpy(host, "auto");
        code[0] = 0;
    }
}
