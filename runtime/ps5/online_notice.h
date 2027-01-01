#pragma once
/* Called only for a foreground Online request or a game network error.
 * Never copy lobby-supplied text into a PS5 notice or the launch log. */
static inline const char *ssu_lobby_notice(void) {
    char unused[1];
    if (net_too_old(unused, sizeof unused))
        return "Online needs a newer version of SSU. Update SSU and reopen the game.";
    if (net_sign_in_first(unused, sizeof unused))
        return "Sign in again under Settings > Online > OpenSmash account.";
    return NULL;
}
