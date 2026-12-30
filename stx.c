// SPDX-License-Identifier: GPL-2.0-or-later
// AMDGPU metrics v3.0. Passive observer and replay. No privileged operations.
#define _POSIX_C_SOURCE 200809L
#ifdef __linux__
#include <sys/socket.h>
#include <limits.h>
#endif
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#if __BYTE_ORDER__ != __ORDER_LITTLE_ENDIAN__
#error "Little-endian hosts required"
#endif
enum { BYTES=264, FRAME=284, N=7, P=16 };
#define NS UINT64_C(1000000000)
static const char *names[N]={"PROCHOT","SPL","FPPT","SPPT","THM_CORE","THM_GFX","THM_SOC"};
static uint16_t u16(const unsigned char *p){uint16_t v; memcpy(&v,p,2); return v;}
static uint32_t u32(const unsigned char *p){uint32_t v; memcpy(&v,p,4); return v;}
static uint64_t u64(const unsigned char *p){uint64_t v; memcpy(&v,p,8); return v;}
struct totals {
    uint64_t first,prev,updated,stamp,maxgap,delta[N],crossings[N];
    uint32_t raw[N],peak[3],top[P],n,fresh,copies,empty;
    unsigned hot,cap,mirror_dropped,confirmed_idle,zero_run;
    uint32_t rejected[5];
    uint64_t idle_start, pending;
    unsigned recovered;
    unsigned char suspect[FRAME];
    unsigned char failed_frame[FRAME];
    uint64_t last_change;
    const char *reason;
    unsigned char last[BYTES];
};
/* Filtered graphics power may still be falling while the instantaneous
   per-core channels read zero. Never infer a power value for those cores. */
static int graphics_decay(const struct totals *s,const unsigned char *frame){
    const unsigned char *b=frame+20;
    uint32_t apu=u32(b+120), gfx=u32(b+124), cores=u32(b+132);
    uint32_t prev=u32(s->last+120), prev_gfx=u32(s->last+124);
    if(!s->fresh || u64(frame)-s->updated>60000000 ||
       apu<=16000 || apu>=prev || prev>120000 ||
       (prev>45000 && (prev_gfx<=prev/2 || gfx<=apu/2 ||
                        u32(s->last+132)==0 || u32(s->last+132)>1500)) ||
       !gfx || gfx>=apu || gfx>=prev_gfx || prev_gfx>=prev ||
       !cores || cores>1500 || cores>=apu-gfx || apu-gfx>16000 ||
       u32(frame+8)>=48000 || u32(frame+12)>=45000 || u32(frame+16)>=45000)return 0;
    uint32_t busy=0;
    for(unsigned i=0;i<P;i++)busy+=u16(b+62+2*i);
    return busy>0 && busy<=100;
}
/* A single uninterrupted boot and device per stream. Refuse ambiguous boundaries. */
static const char *validate_frame(struct totals *s,const unsigned char *frame,int diagnostic) {
    const unsigned char *b=frame+20;
    uint64_t t=u64(frame), stamp=u64(b+104);
    if(u16(b)!=BYTES || b[2]!=3 || b[3])return "abi";
    if(!t || !stamp || stamp==UINT64_MAX)return "timestamp";
    if(s->n && (t<=s->prev || t-s->prev>=NS/2 || stamp<s->stamp))return "gap";
    if(s->n && t-s->prev>s->maxgap)s->maxgap=t-s->prev;
    for(unsigned i=0;i<3;i++){
        uint32_t v=u32(frame+8+4*i);
        if(!v || v>=140000)return "sensor";
        if(v>s->peak[i])s->peak[i]=v;
        if(!i)s->hot=v>=60000 ? s->hot+1 : 0;
        if(!diagnostic && (v>=(i==0?65000:i==1?55000:50000) || s->hot>=3))return "thermal";
    }
    if(!s->n)s->first=t;
    s->prev=t;
    s->n++;
    if(stamp==s->stamp){
        if(memcmp(s->last,b,BYTES))return "inconsistent";
        if(t-s->updated>NS/50)return "stale";
        s->copies++;
        return NULL;
    }
    for(unsigned i=0;i<N;i++){
        uint32_t cur=u32(b+228+4*i);
        if(cur==UINT32_MAX)return "counter";
        if(s->fresh && cur<s->raw[i])return "reset";
        if(s->fresh && cur!=s->raw[i]){
            s->delta[i]+=(uint64_t)cur-s->raw[i];
            s->crossings[i]++;
            if(i==0 || i>=4){
                if(!diagnostic)return "thermal_counter";
                s->last_change=t;
            }
        }
        s->raw[i]=cur;
    }
    uint32_t power=0;
    for(unsigned i=0;i<P;i++){
        uint16_t v=u16(b+136+2*i);
        if(v==UINT16_MAX){s->rejected[0]=1;s->rejected[1]=i;return "power";}
        if(v>s->top[i])s->top[i]=v;
        power+=v;
        uint16_t temp=u16(b+8+2*i);
        if(!temp || temp==UINT16_MAX)s->empty++;
    }
    /* The first fresh update after a borderline reading must restore
       per-core data. A duplicate cannot confirm a transition. */
    if(s->pending){
        uint32_t apu=u32(b+120), all=u32(b+132);
        if(!power || t-s->pending>60000000 || !all || all>=apu ||
           apu<1000 || (apu>16000 && !graphics_decay(s,frame)) || all>1500){
            s->rejected[0]=3;
            return "power";
        }
        s->recovered++;
        s->pending=0;
    }
    /* A zero per-core sum alone is inconclusive at idle. Require
       redundant, current package and core telemetry plus low C0 activity.
       Thermal, sensor, clock and counter trips above always take precedence. */
    if(!power){
        uint32_t apu=u32(b+120), all=u32(b+132), busy=0;
        for(unsigned i=0;i<P;i++)busy+=u16(b+62+2*i);
        /* At 40 Hz, three fresh reads normally span 50 ms. A standby
           interval or long scheduling gap cannot confirm a continuous idle run. */
        if(!s->zero_run)s->idle_start=t;
        s->zero_run++;
        int decay=s->zero_run==1 && graphics_decay(s,frame);
        int transient=all>1500 && all<=2000 && busy<=100 && s->zero_run==1 &&
                      u32(frame+8)<48000 && u32(frame+12)<45000 && u32(frame+16)<45000;
        if(apu<1000 || (apu>16000 && !decay) || !all || (all>1500 && !transient) || all>=apu ||
           !busy || busy>250 || s->zero_run>3 || t-s->idle_start>=NS/10){
            s->rejected[0]=2; s->rejected[1]=apu; s->rejected[2]=all;
            s->rejected[3]=busy; s->rejected[4]=s->zero_run;
            return "power";
        }
        if(transient || decay){
            s->pending=t;
            memcpy(s->suspect,frame,FRAME);
        } else s->confirmed_idle++;
    } else s->zero_run=0;
    s->stamp=stamp;
    s->updated=t;
    s->fresh++;
    memcpy(s->last,b,BYTES);
    return NULL;
}
static const char *feed(struct totals *s,const unsigned char *frame,int diagnostic){
    const char *error=validate_frame(s,frame,diagnostic);
    if(error && s->rejected[0])memcpy(s->failed_frame,frame,FRAME);
    return error;
}
/* Evaluate only after validating the current frame, including at the boundary. */
static int complete(struct totals *s){
    if(!s->last_change)s->last_change=s->first;
    if(s->prev-s->last_change>=5*NS)s->reason="quiet";
    else if(s->prev-s->first>=s->cap*NS)s->reason="cap";
    return s->reason!=NULL;
}
static unsigned duration(const char *arg,unsigned min){
    if(!*arg || arg[strspn(arg,"0123456789")])return 0;
    long n=strtol(arg,NULL,10);
    return n>=min && n<=60 ? (unsigned)n : 0;
}
static void finish(const struct totals *s,uint64_t cpu,uint32_t late,const char *error){
    fprintf(stderr,"{\"status\":\"%s\",\"samples\":%u,\"fresh\":%u,\"copies\":%u,"
        "\"first_ns\":%"PRIu64",\"last_ns\":%"PRIu64",\"gap_ns\":%"PRIu64","
        "\"cpu_ns\":%"PRIu64",\"skipped\":%u,\"empty_temp\":%u,\"peak_mC\":[%u,%u,%u],\"peak_mW\":[",
        error?error:"ok",s->n,s->fresh,s->copies,s->first,s->prev,s->maxgap,cpu,late,s->empty,
        s->peak[0],s->peak[1],s->peak[2]);
    for(unsigned i=0;i<P;i++)fprintf(stderr,"%s%u",i?",":"",s->top[i]);
    fprintf(stderr,"],\"delta\":{");
    for(unsigned i=0;i<N;i++)fprintf(stderr,"%s\"%s\":%"PRIu64,i?",":"",names[i],s->delta[i]);
    fprintf(stderr,"},\"intervals\":{");
    for(unsigned i=0;i<N;i++)fprintf(stderr,"%s\"%s\":%"PRIu64,i?",":"",names[i],s->crossings[i]);
    fprintf(stderr,"}");
    if(s->recovered)fprintf(stderr,",\"power_recovered\":%u",s->recovered);
    if(s->pending){
        fprintf(stderr,",\"pending_frame_hex\":\"");
        for(unsigned i=0;i<FRAME;i++)fprintf(stderr,"%02x",(unsigned)s->suspect[i]);
        fputc('"',stderr);
    }
    if(s->rejected[0])fprintf(stderr,",\"rejected\":[%u,%u,%u,%u,%u]",s->rejected[0],s->rejected[1],s->rejected[2],s->rejected[3],s->rejected[4]);
    if(s->rejected[0]){
        fprintf(stderr,",\"power_reason\":\"%s\",\"power_frame_hex\":\"",s->rejected[0]==1?"missing_core":s->rejected[0]==3?"unresolved_transition":"unconfirmed_idle");
        for(unsigned i=0;i<FRAME;i++)fprintf(stderr,"%02x",(unsigned)s->failed_frame[i]);
        fputc('"',stderr);
    }
    if(s->confirmed_idle)fprintf(stderr,",\"idle_confirmed\":%u",s->confirmed_idle);
    if(s->mirror_dropped)fprintf(stderr,",\"monitor_dropped\":%u",s->mirror_dropped);
    if(s->cap)fprintf(stderr,",\"cap_seconds\":%u,\"stop_reason\":\"%s\",\"quiet_ns\":%"PRIu64,
        s->cap,error || !s->reason?"incomplete":s->reason,
        s->prev-(s->last_change?s->last_change:s->first));
    fprintf(stderr,"}\n");
}
static uint64_t now(clockid_t id){
    struct timespec ts;
    if(clock_gettime(id,&ts))exit(3);
    return (uint64_t)ts.tv_sec*NS+(uint64_t)ts.tv_nsec;
}
#ifdef __linux__
static volatile sig_atomic_t done,requested;
static void burst(int sig){(void)sig; requested=1;}
static int active(const unsigned char *f){
    unsigned busy=0;
    for(unsigned i=0;i<P;i++)busy+=u16(f+20+136+2*i)>=400;
    return busy>=6 || u32(f+8)>=37000 || u32(f+12)>=34000 || u32(f+140)>=15000;
}
static void stop(int sig){(void)sig; done=1;}
static int readtemp(int fd,unsigned char *p){
    char buf[32],*end;
    ssize_t n=pread(fd,buf,sizeof(buf)-1,0);
    if(n<=0)return -1;
    buf[n]=0;
    long x=strtol(buf,&end,10);
    if(end==buf || (*end && strcmp(end,"\n")) || x<=0 || x>=140000)return -1;
    uint32_t v=(uint32_t)x;
    memcpy(p,&v,4);
    return 0;
}
static const char *watch(char **paths,struct totals *s,uint32_t *skips,int standby,int guard,unsigned char *trigger,int tail,int mirror){
    int fd[4];
    struct sigaction action={0};
    action.sa_handler=stop;
    sigemptyset(&action.sa_mask);
    if(sigaction(SIGTERM,&action,NULL) || sigaction(SIGINT,&action,NULL))return "signal";
    action.sa_handler=burst;
    action.sa_flags=SA_RESTART;
    if(sigaction(SIGUSR1,&action,NULL))return "signal";
    for(unsigned i=0;i<4;i++){
        if(strncmp(paths[i],"/sys/",5))return "path";
        fd[i]=open(paths[i],O_RDONLY|O_CLOEXEC);
        if(fd[i]<0)return "open";
    }
    uint64_t until_fast=0;
    uint64_t next=now(CLOCK_MONOTONIC),end=next+90*NS;
    if(tail){
        unsigned char seed[FRAME];
        if(fread(seed,1,FRAME,stdin)!=FRAME)return "short";
        const char *invalid=feed(s,seed,1);
        if(invalid)return invalid;
        if(s->first>next || next-s->first>=NS/2)return "late_start";
        if(fwrite(seed,1,FRAME,stdout)!=FRAME)return "storage";
        end=s->first+tail*NS;
        next=s->first;
    }
    while(!done){
        if(tail){
            next+=NS/40;
            uint64_t current=now(CLOCK_MONOTONIC);
            while(next<end && next+NS/40<=current){(*skips)++;next+=NS/40;}
            struct timespec due={(time_t)(next/NS),(long)(next%NS)};
            if(clock_nanosleep(CLOCK_MONOTONIC,TIMER_ABSTIME,&due,NULL))return "sleep";
        }
        unsigned char frame[FRAME+1];
        uint64_t t=now(CLOCK_MONOTONIC);
        if(!tail && t>=end)return "deadline";
        memcpy(frame,&t,8);
        if(pread(fd[0],frame+20,BYTES+1,0)!=BYTES)return "short";
        for(unsigned i=0;i<3;i++)if(readtemp(fd[i+1],frame+8+4*i))return "sensor_io";
        if(!guard && fwrite(frame,1,FRAME,stdout)!=FRAME)return "storage";
        const char *bad=feed(s,frame,tail);
        /* A missing or slow display can lose copies, never hold up a decision. */
        if(mirror>=0 && (!bad || !strcmp(bad,"thermal") || !strcmp(bad,"thermal_counter")) &&
           send(mirror,frame,FRAME,MSG_NOSIGNAL|MSG_DONTWAIT)!=FRAME)s->mirror_dropped++;
        if(bad){
            if(trigger && (!strcmp(bad,"thermal") || !strcmp(bad,"thermal_counter")))
                memcpy(trigger,frame,FRAME);
            return bad;
        }
        if(tail){
            if(s->cap ? complete(s) : t>=end)break;
            continue;
        }
        if(guard && !s->pending && (fwrite(frame,1,FRAME,stdout)!=FRAME || fflush(stdout)))return "storage";
        if(s->zero_run || active(frame) || requested){
            until_fast=t+2*NS;
            requested=0;
        }
        uint64_t tick=standby && t>=until_fast ? NS/8 : NS/40;
        next+=tick;
        uint64_t t2=now(CLOCK_MONOTONIC);
        while(next<t2){(*skips)++;next+=tick;}
        struct timespec until={(time_t)(next/NS),(long)(next%NS)};
        int rc=clock_nanosleep(CLOCK_MONOTONIC,TIMER_ABSTIME,&until,NULL);
        if(rc==EINTR && requested){
            uint64_t wake=now(CLOCK_MONOTONIC);
            if(wake>=t+NS/40)next=wake;
            else{
                next=t+NS/40;
                struct timespec minwait={(time_t)(next/NS),(long)(next%NS)};
                do {rc=clock_nanosleep(CLOCK_MONOTONIC,TIMER_ABSTIME,&minwait,NULL);}while(rc==EINTR && !done);
                if(rc && !done)return "sleep";
            }
        }
        else if(rc && !(done && rc==EINTR))return "sleep";
    }
    if(tail && (s->cap ? !s->reason : s->prev<end))return "interrupted";
    for(unsigned i=0;i<4;i++)close(fd[i]);
    if(fflush(stdout))return "storage";
    return NULL;
}
#endif
int main(int argc,char **argv){
    struct totals s={0};
#ifdef __linux__
    int mirror=-1;
    if(argc>=3 && !strcmp(argv[1],"--mirror-fd")){
        if(!*argv[2] || argv[2][strspn(argv[2],"0123456789")])return 2;
        long fd=strtol(argv[2],NULL,10);
        if(fd<3 || fd>INT_MAX)return 2;
        mirror=(int)fd;
        argc-=2;
        argv+=2;
    }
#endif
    uint64_t start=now(CLOCK_PROCESS_CPUTIME_ID);
    uint32_t skips=0;
    const char *error=NULL;
    unsigned char trigger[FRAME]={0};
    int adaptive_replay=argc==3 && !strcmp(argv[1],"--replay-adaptive");
    if(adaptive_replay && !(s.cap=duration(argv[2],5)))return 2;
    if(adaptive_replay || (argc==2 && (!strcmp(argv[1],"--replay") || !strcmp(argv[1],"--replay-tail")))){
        unsigned char record[FRAME];
        for(;;){
            size_t n=fread(record,1,FRAME,stdin);
            if(!n && feof(stdin) && !ferror(stdin))break;
            if(n!=FRAME){error="short";break;}
            error=feed(&s,record,adaptive_replay || !strcmp(argv[1],"--replay-tail"));
            if(error || (adaptive_replay && complete(&s)))break;
        }
    }
#ifdef __linux__
    else if(argc==6 || argc==7){
        const char *mode=argv[1];
        int capture=!strcmp(mode,"--guard-capture") || !strcmp(mode,"--watch-capture") || !strcmp(mode,"--standby-capture");
        int guard=!strcmp(mode,"--guard-capture") || !strcmp(mode,"--guard");
        int standby=!strcmp(mode,"--standby-capture") || !strcmp(mode,"--standby");
        int adaptive=!strcmp(mode,"--adaptive-tail");
        int tail=adaptive ? 15 : !strcmp(mode,"--tail") ? 2 : 0;
        if(argc==7 && (!tail || !(tail=(int)duration(argv[2],adaptive?5:1))))return 2;
        if(adaptive)s.cap=(unsigned)tail;
        if(!capture && !guard && !standby && !tail && strcmp(mode,"--watch"))return 2;
        error=watch(argv+argc-4,&s,&skips,standby,guard,capture?trigger:NULL,tail,mirror);
    }
#endif
    else return 2;
    if(!error && s.pending){
        error="power";
        s.rejected[0]=3;
        memcpy(s.failed_frame,s.suspect,FRAME);
    }
    if(!error && s.fresh<2)error="insufficient";
    if(!error && adaptive_replay && !s.reason)error="incomplete";
    if(u64(trigger)){
        char hex[FRAME*2+1];
        for(unsigned i=0;i<FRAME;i++)snprintf(hex+2*i,3,"%02x",(unsigned)trigger[i]);
        fprintf(stderr,"%s\n",hex);
    }
    finish(&s,now(CLOCK_PROCESS_CPUTIME_ID)-start,skips,error);
    return error?1:0;
}
