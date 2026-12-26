// SPDX-License-Identifier: GPL-2.0-or-later
// AMDGPU metrics v3.0. Passive observer and replay. No privileged operations.
#define _POSIX_C_SOURCE 200809L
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
    unsigned hot;
    unsigned char last[BYTES];
};
/* A single uninterrupted boot and device per stream. Refuse ambiguous boundaries. */
static const char *feed(struct totals *s,const unsigned char *frame) {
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
        if(v>=(i==0?65000:i==1?55000:50000) || s->hot>=3)return "thermal";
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
            if(i==0 || i>=4)return "thermal_counter";
        }
        s->raw[i]=cur;
    }
    uint32_t power=0;
    for(unsigned i=0;i<P;i++){
        uint16_t v=u16(b+136+2*i);
        if(v==UINT16_MAX)return "power";
        if(v>s->top[i])s->top[i]=v;
        power+=v;
        uint16_t temp=u16(b+8+2*i);
        if(!temp || temp==UINT16_MAX)s->empty++;
    }
    if(!power)return "power";
    s->stamp=stamp;
    s->updated=t;
    s->fresh++;
    memcpy(s->last,b,BYTES);
    return NULL;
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
    fprintf(stderr,"}}\n");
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
static const char *watch(char **paths,struct totals *s,uint32_t *skips,int standby,int guard){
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
    while(!done){
        unsigned char frame[FRAME+1];
        uint64_t t=now(CLOCK_MONOTONIC);
        if(t>=end)return "deadline";
        memcpy(frame,&t,8);
        if(pread(fd[0],frame+20,BYTES+1,0)!=BYTES)return "short";
        for(unsigned i=0;i<3;i++)if(readtemp(fd[i+1],frame+8+4*i))return "sensor_io";
        if(!guard && fwrite(frame,1,FRAME,stdout)!=FRAME)return "storage";
        const char *bad=feed(s,frame);
        if(bad)return bad;
        if(guard && (fwrite(frame,1,FRAME,stdout)!=FRAME || fflush(stdout)))return "storage";
        if(active(frame) || requested){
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
    for(unsigned i=0;i<4;i++)close(fd[i]);
    if(fflush(stdout))return "storage";
    return NULL;
}
#endif
int main(int argc,char **argv){
    struct totals s={0};
    uint64_t start=now(CLOCK_PROCESS_CPUTIME_ID);
    uint32_t skips=0;
    const char *error=NULL;
    if(argc==2 && !strcmp(argv[1],"--replay")){
        unsigned char record[FRAME];
        for(;;){
            size_t n=fread(record,1,FRAME,stdin);
            if(!n && feof(stdin) && !ferror(stdin))break;
            if(n!=FRAME){error="short";break;}
            error=feed(&s,record);
            if(error)break;
        }
    }
#ifdef __linux__
    else if(argc==6 && (!strcmp(argv[1],"--watch") || !strcmp(argv[1],"--standby") || !strcmp(argv[1],"--guard")))
        error=watch(argv+2,&s,&skips,!strcmp(argv[1],"--standby"),!strcmp(argv[1],"--guard"));
#endif
    else return 2;
    if(!error && s.fresh<2)error="insufficient";
    finish(&s,now(CLOCK_PROCESS_CPUTIME_ID)-start,skips,error);
    return error?1:0;
}
