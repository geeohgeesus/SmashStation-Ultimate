#pragma once
#include "freeze_probe.h"
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <sys/stat.h>
#include <unistd.h>

/* Included once in host.c. The normal one-second service thread is the
 * only reader. No guest strings or register values, no stack inspection,
 * no game locks. Write independently of the player's discarded stderr. */
FzStats ssu_fz;
_Thread_local FzWorker *ssu_fz_self;
typedef struct { unsigned gfx, kernel, nv, vi; } FzOwners;
static void fz_line(int fd,const char *fmt,...) {
    char buf[512];
    va_list ap;
    va_start(ap,fmt);
    int len=vsnprintf(buf,sizeof buf,fmt,ap);
    va_end(ap);
    if (len<=0 || (size_t)len>=sizeof buf) return;
    for (int p=0;p<len;) {
        ssize_t w=write(fd,buf+p,(size_t)(len-p));
        if (w<0 && errno==EINTR) continue;
        if (w<=0) break;
        p+=(int)w;
    }
}
#define FZ_NAME(t,v) ((unsigned)(v)<sizeof(t)/sizeof(*(t)) ? (t)[(unsigned)(v)] : "unknown")
static int fz_record(const char *dir, uint64_t run, int shot, uint64_t ms,
                     uint64_t stall, uint64_t presented, unsigned round, unsigned frame,
                     FzOwners locks) {
    static const char *const roles[]={"other","main","helper","commands","display"};
    static const char *const phases[]={"init","frame","kick","tree","fighter","line","create","switch",
         "idle","job","submit","retire","notify","take","pick","show","release","shader"};
    static const char *const waits[]={"none","event","mutex","condition","address","sleep","gpu-progress",
        "gpu-space","image","submit","flip","frame-fence","picture-fence","readback-fence","compute",
        "buffer","job-sleep","wake","queue-lock","fiber-lock","pool-lock"};
    char path[256], prev[256];
    if (!dir || !*dir || snprintf(path,sizeof path,"%s/freeze.log",dir)>=(int)sizeof path) return 0;
    struct stat st;
    if (!stat(path,&st) && st.st_size>=1024*1024) {
        if (snprintf(prev,sizeof prev,"%s/freeze.previous.log",dir)>=(int)sizeof prev || rename(path,prev)) return 0;
    }
    int fd=open(path,O_WRONLY|O_CREAT|O_APPEND|O_CLOEXEC,0644);
    if (fd<0) return 0;
    typedef unsigned long long U;
    fz_line(fd,"SSU " SSU_RELEASE " run=%llu sample=%d time_ms=%llu stalled_ms=%llu round=%u frame=%u displayed=%llu\n",
           (U)run,shot,(U)ms,(U)stall,round,frame,(U)presented);
    if (shot<0) { fz_line(fd,"Frames resumed\n"); close(fd); return 1; }
#define C(x) FZ_R(ssu_fz.x)
    fz_line(fd,"Game worker=%u frame_ends=%u kicks=%u/%u trees=%u/%u fighters=%u\n",
        C(game),C(game_frames),C(kick_start),C(kick_end),C(tree_start),C(tree_end),C(fighters));
    fz_line(fd,"Commands queued=%llu entered=%llu returned=%llu done=%llu\n",
        (U)C(queued),(U)C(entered),(U)C(returned),(U)C(finished));
    fz_line(fd,"Display refreshes=%llu empty=%llu pending=%llu dequeued=%llu queued=%llu blocked=%llu\n",
        (U)C(flips),(U)C(empty),(U)C(pending),(U)C(taken),(U)C(issued),(U)C(blocked));
    fz_line(fd,"Fibers created=%u slots_reused=%u generation_wraps=%u pooled=%u hits=%u misses=%u released=%u\n",
        C(fresh),C(reused),C(wraps),C(pooled),C(hits),C(misses),C(discharges));
    fz_line(fd,"Owners gfx=%u kernel=%u channel=%u display=%u untracked_workers=%u\n",
        fz_serial(locks.gfx),fz_serial(locks.kernel),fz_serial(locks.nv),fz_serial(locks.vi),C(full));
#undef C
    for (unsigned i=0;i<FZ_LIMIT;i++) {
        FzWorker *r=ssu_fz.rows+i;
        unsigned id=__atomic_load_n(&r->serial,__ATOMIC_ACQUIRE);
        if (!id) continue;
#define V(x) FZ_R(r->x)
        unsigned role=V(role), phase=V(phase), wait=V(wait),steps=V(steps),group=V(group);
        uint64_t target=V(target);
        unsigned calls=V(calls),call=V(call),last=V(last),caller=V(caller);
        unsigned fiber=V(fiber),switches=V(switches),slot=V(slot),line=V(callback),lines=V(lines),task=V(task),frames=V(frames);
        if (__atomic_load_n(&r->serial,__ATOMIC_ACQUIRE)!=id) continue;
        fz_line(fd,"Worker %u %s steps=%u phase=%s wait=%s group=%u mark=%llu svc=%x last=%x calls=%u site=%x fiber=%u switches=%u line=%u costume=%u callbacks=%u task=%x frames=%u\n",
            id,FZ_NAME(roles,role),steps,FZ_NAME(phases,phase),FZ_NAME(waits,wait),group,(U)target,
            call,last,calls,caller,fiber,switches,line,slot,lines,task,frames);
#undef V
    }
    fz_line(fd,"End snapshot %d\n",shot);
    return close(fd)==0;
}
#undef FZ_NAME
