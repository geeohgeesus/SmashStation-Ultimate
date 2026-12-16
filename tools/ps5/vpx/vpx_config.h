/* The vendored x86-64 VP9 decoder uses portable C. Select the PS5's POSIX
 * threading and compiler interfaces while keeping that decoder configuration. */
#ifndef OPENSMASH_PS5_VPX_CONFIG_H
#define OPENSMASH_PS5_VPX_CONFIG_H
#include "../../../third_party/libvpx/config/vpx_config.h"
#undef HAVE_PTHREAD_H
#define HAVE_PTHREAD_H 1
#undef HAVE_UNISTD_H
#define HAVE_UNISTD_H 1
#undef CONFIG_GCC
#define CONFIG_GCC 1
#undef CONFIG_MSVS
#define CONFIG_MSVS 0
#endif
