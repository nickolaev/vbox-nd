/* Offline vendor FAT replay over a read-only synthetic FAT disk. */
#define main unused_validator_main
#include "vendor_validator_probe.c"
#undef main
#include "phase1_fat_literals.h"
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
static unsigned char *disk;
static unsigned size, calls, mapped_size;
static int disk_fd;
static uint32_t desc[28];
static const char *scenario;
static char filesize[32];
static void *device_lookup(const char *bus, unsigned dev) {
    if(strcmp(bus,"usb") || dev) fail("device lookup");
    return desc;
}
static int register_part(void *device, int part) {
    if(device != desc || part != 1) fail("partition mock");
    pointer_at(0x43bd8,(uintptr_t)desc);
    pointer_at(0x43bd4,2048);
    return 0;
}
static int store_env(const char *key, const char *value) {
    if(strcmp(key,"filesize") || strlen(value)>=sizeof filesize) fail("environment");
    strcpy(filesize,value);
    return 0;
}
static unsigned readblocks(unsigned dev, unsigned lba, unsigned hi, unsigned count, void *out) {
    if(dev || hi || lba > size/512 || count > size/512-lba) fail("block bounds");
    if (!strcmp(scenario,"io-error") && calls >= 3) { calls++; return 0; }
    unsigned offset=lba*512, bytes=count*512;
    if (offset <= mapped_size && bytes <= mapped_size-offset) memcpy(out,disk+offset,bytes);
    else if (pread(disk_fd,out,bytes,offset)!=(ssize_t)bytes) fail("short fixture read");
    if (!strcmp(scenario,"corrupt") && lba >= 3162) ((unsigned char *)out)[0] ^= 1;
    calls++;
    return count;
}
static void relocate(unsigned at) {
    uint32_t v; memcpy(&v,memory+at,4);
    unsigned off=v-0x8ff00000;
    switch(off) {
    case 0x46bc: pointer_at(at,(uintptr_t)memset); break;
    case 0x13afc: pointer_at(at,(uintptr_t)discard_printf); break;
    case 0x13ae0: pointer_at(at,(uintptr_t)puts); break;
    case 0x24094: pointer_at(at,(uintptr_t)memcpy); break;
    case 0x242d4: pointer_at(at,(uintptr_t)strlen); break;
    default: if(off>=0x100000) { fprintf(stderr,"bad literal %x -> %x\n", at, off); fail("literal outside arena"); } pointer_at(at,(uintptr_t)(memory+off));
    }
}
int main(int argc,char **argv) {
    if(argc!=6) fail("loader disk image path scenario");
    scenario=argv[5];
    FILE *f=fopen(argv[1],"rb"); if(!f) fail("loader");
    memory=mmap(NULL,0x100000,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
    if(memory==MAP_FAILED) fail("map");
    copy_region(f,0x24500,0x25600-0x24500);
    copy_region(f,0xdba0,0xdcdc-0xdba0);
    copy_region(f,0x217bc,0x2184c-0x217bc);
    copy_region(f,0x35b78,256);
    copy_region(f,0x29238,0x1000);
    copy_region(f,0x2a000,0x9000);
    copy_region(f,0x35000,0x134c);
    fclose(f);
    for(unsigned i=0;i<sizeof literals/sizeof *literals;i++) relocate(literals[i]);
    for(unsigned at=0xdc9c;at<0xdcdc;at+=4) relocate(at);
    relocate(0x21848);
    pointer_at(0xdca8,(uintptr_t)device_lookup);
    pointer_at(0xdcb8,(uintptr_t)register_part);
    pointer_at(0xdccc,(uintptr_t)sprintf);
    pointer_at(0xdcd4,(uintptr_t)store_env);
    if(mprotect(memory+0x24000,0x2000,PROT_READ|PROT_EXEC) || mprotect(memory+0xd000,0x1000,PROT_READ|PROT_EXEC) || mprotect(memory+0x21000,0x1000,PROT_READ|PROT_EXEC)) fail("protect");
    int fd=open(argv[2], O_RDONLY);
    struct stat statbuf;
    if(fd<0 || fstat(fd,&statbuf) || !S_ISREG(statbuf.st_mode) ||
       statbuf.st_size < 2102048 * 512 || statbuf.st_size % 512) fail("disk file");
    /* Limit 32-bit block I/O to the boot partition even on large disks. */
    size=2102048 * 512;
    disk_fd=fd;
    mapped_size=size < 32*1024*1024 ? size : 32*1024*1024;
    disk=mmap(NULL,mapped_size,PROT_READ,MAP_PRIVATE,fd,0);
    if(disk==MAP_FAILED) fail("disk mmap");
    unsigned expected_size; unsigned char *expected=read_image(argv[3],&expected_size);
    desc[1]=0; desc[25]=(uintptr_t)readblocks;
    pointer_at(0x43bd8,(uintptr_t)desc);
    pointer_at(0x43bd4,2048);
    unsigned char *out=malloc(expected_size+512); if(!out) fail("malloc");
    memset(out,0xa5,expected_size+512);
    int (*readfile)(char*,void*,unsigned)=(void *)(memory+0x25408);
    unsigned limit = !strcmp(scenario,"short") ? 1024 : expected_size;
    int n=readfile(argv[4],out,limit);
    printf("returned=%d expected=%u block_calls=%u\n",n,expected_size,calls);
    if (!strcmp(scenario,"normal")) {
        if(n!=(int)expected_size || memcmp(out,expected,expected_size)) fail("data mismatch");
    } else if (!strcmp(scenario,"short")) {
        if(n!=1024 || memcmp(out,expected,1024)) fail("short mismatch");
    } else if (!strcmp(scenario,"missing")) {
        if(n!=-1) fail("missing file accepted");
    } else if (!strcmp(scenario,"corrupt")) {
        if(n==(int)expected_size && !memcmp(out,expected,expected_size)) fail("corruption unseen");
    } else if (!strcmp(scenario,"io-error")) {
        if(n==(int)expected_size && !memcmp(out,expected,expected_size)) fail("I/O error unseen");
    } else fail("unknown scenario");
    if (!strcmp(scenario,"normal") || !strcmp(scenario,"short") || !strcmp(scenario,"io-error")) {
        char addr[32], len[32], path[128], device[]="0:1";
        snprintf(addr,sizeof addr,"%x",(unsigned)(uintptr_t)out);
        snprintf(len,sizeof len,"%x",limit);
        snprintf(path,sizeof path,"%s",argv[4]);
        char *arguments[]={"fatload","usb",device,addr,path,len,NULL};
        strcpy(filesize,"STALE");
        calls=0;
        int (*fatload)(void*,int,int,char**)=(void *)(memory+0xdba0);
        int status=fatload(NULL,0,6,arguments);
        printf("fatload status=%d filesize=%s calls=%u\n",status,filesize,calls);
        if(status || !strcmp(filesize,"STALE")) fail("fatload command");
        if (!strcmp(scenario,"normal")) {
            char wanted[32]; snprintf(wanted,sizeof wanted,"%X",expected_size);
            if(strcmp(filesize,wanted)) fail("fatload exact size");
        } else if (!strcmp(scenario,"short") && strcmp(filesize,"400")) fail("fatload short");
        else if (!strcmp(scenario,"io-error") && !strcmp(filesize,"3B7033")) fail("fatload error size");
    }
    puts("PASS vendor FAT traversal via in-memory block reads");
    return 0;
}
