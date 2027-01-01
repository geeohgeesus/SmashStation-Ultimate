/* Diagnostic build only. Compile on the laptop, no game data needed. */
#include <assert.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include "../runtime/ps5/session_log.h"
#include "../runtime/ps5/freeze_report.h"

static pthread_barrier_t gate;
static unsigned entered;
static void *worker(void *unused) {
    (void)unused;
    fz_register(FZ_COMMAND,65432109);
    assert(ssu_fz_self);
    if (entered) {
        FZ_W(ssu_fz.queued,226136);
        FZ_W(ssu_fz.entered,226136);
        FZ_W(ssu_fz.returned,226135);
        FZ_W(ssu_fz.finished,226135);
        fz_phase(FZ_SUBMIT);
        fz_wait(FZ_FRAME_FENCE,0);
    } else {
        FZ_W(ssu_fz.queued,226136);
        FZ_W(ssu_fz.entered,226136);
        FZ_W(ssu_fz.returned,226136);
        FZ_W(ssu_fz.finished,226136);
        fz_phase(FZ_GET_JOB);
        fz_wait(FZ_JOB_SLEEP,0);
    }
    pthread_barrier_wait(&gate);
    pthread_barrier_wait(&gate);
    fz_leave();
    return NULL;
}
int main(int argc,char **argv) {
    assert(argc==2);
    FzClock c={0};
    unsigned shots=0;
    for (unsigned i=0;i<8000;++i) assert(!fz_poll(&c,i*1000,149,0,0)); /* idle menus */
    memset(&c,0,sizeof c);
    for (unsigned i=1;i<=1927;++i) assert(!fz_poll(&c,i*1000,(112842ull*i)/1927,1+i/190,1));
    for (unsigned j=1;j<=415;++j) {
        int n=fz_poll(&c,1927000+j*1000,112842,11,1);
        if (n) {
            unsigned deadlines[]={3,7,15,30};
            assert(shots<4 && deadlines[shots]==j);
            assert(n==(int)++shots);
        }
    }
    assert(shots==4);
    assert(fz_poll(&c,2343000,112843,11,1)==-1);
    assert(!fz_poll(&c,2344000,112844,11,1));
    assert(!fz_poll(&c,2444000,112844,11,1)); /* suspend */
    assert(!fz_poll(&c,2445000,112844,11,1));
    assert(!fz_poll(&c,2446000,112844,11,1));
    assert(!fz_poll(&c,2447000,112844,12,1));
    assert(!fz_poll(&c,2448000,112844,12,0));
    assert(!fz_poll(&c,2449000,112844,12,1));
    fz_register(FZ_GAME,12345678);
    assert(ssu_fz_self);
    FZ_W(ssu_fz_self->group,22);
    fz_wait(FZ_MUTEX,0);
    assert(fz_serial(0)==0 && fz_serial(12345678)==1 && fz_serial(333)==UINT32_MAX);
    assert(!pthread_barrier_init(&gate,NULL,2));
    for (entered=0;entered<2;entered++) {
        pthread_t t;
        assert(!pthread_create(&t,NULL,worker,NULL));
        pthread_barrier_wait(&gate);
        assert(fz_record(argv[1],1,entered+1,1930000,3000,112842,11,4900,
                         (FzOwners){65432109,12345678,0,0}));
        pthread_barrier_wait(&gate);
        assert(!pthread_join(t,NULL));
        assert(fz_serial(65432109)==UINT32_MAX);
    }
    fz_leave();
    assert(!pthread_barrier_destroy(&gate));
    assert(!fz_record(NULL,1,1,6000,3000,1,1,1,(FzOwners){0}));
    assert(fz_record(argv[1],1,-1,1940000,13000,112843,11,4901,(FzOwners){0}));
    char path[2048], data[16384]={0};
    snprintf(path,sizeof path,"%s/freeze.log",argv[1]);
    FILE *f=fopen(path,"rb");
    assert(f && fread(data,1,sizeof(data)-1,f)>0 && feof(f)); fclose(f);
    assert(strstr(data,"wait=mutex group=22") && strstr(data,"wait=frame-fence"));
    assert(strstr(data,"wait=job-sleep") && strstr(data,"Frames resumed"));
    assert(strstr(data,"entered=226136 returned=226135 done=226135"));
    assert(strstr(data,"entered=226136 returned=226136 done=226136"));
    assert(strstr(data,"Owners gfx=2 kernel=1") && strstr(data,"Owners gfx=3 kernel=1"));
    assert(!strstr(data,"12345678") && !strstr(data,"65432109") && !strstr(data,argv[1]));
    puts("PASS menus, 11 rounds, four timed reports, bounded long stall, resume, suspend, worker lifetime, concurrent idle vs blocked job, privacy");
}
