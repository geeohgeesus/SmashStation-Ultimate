/* Application entry point for the PS5 CPU check. */
#include <fenv.h>
#include <stdio.h>

int opensmash_cpu_check(void);

void ps5_fp_ieee(void) {
    /* Called by the kit's app_crt before main. */
    fesetenv(FE_DFL_ENV);
}

int main(void) {
    int failed = opensmash_cpu_check();
    if (failed)
        printf("OpenSmash CPU check failed on case %d\n", failed);
    else
        puts("OpenSmash CPU check passed");
    return failed;
}
