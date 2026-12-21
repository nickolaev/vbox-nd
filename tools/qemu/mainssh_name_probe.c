/* Offline VJ.2.66 SH4 scanner with its own wildcard, VFAT and file readers.
 * No USB transport, hardware, command execution or physical storage. */
#define main unused_validator_main
#include "vendor_validator_probe.c"
#undef main
#include "phase1_fat_literals.h"
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

static int fd, saw_fail;
static unsigned sectors, blocks, searches, reads, calls, stops;
static uint32_t device[28];
static unsigned char buffer[16384], *image;
static unsigned length;
static const char *expect;
static char selected[256];

static unsigned readblocks(unsigned dev, unsigned lba, unsigned hi, unsigned count, void *out) {
    if (dev || hi || lba >= sectors || count > sectors - lba || count > 128)
        fail("block bounds");
    if (pread(fd, out, count * 512, (off_t)lba * 512) != (ssize_t)count * 512)
        fail("short block read");
    blocks++;
    return count;
}
static int idle(void) { return 0; }
static int usb_stop(void) { stops++; return 0; }
static int directory(const char *patterns, char *out, int stride, int count) {
    if (searches || count != 7 || stride != 256 || strcmp(patterns, "script-*.img"))
        fail("unexpected pattern table");
    searches++;
    int (*search)(const char *, char *, int, int) = (void *)(memory + 0x256f4);
    int rc = search(patterns, out, stride, count);
    for (int i = 1; i < count; i++)
        if (out[i * stride]) fail("unexpected non-script slot");
    if (!memchr(out, 0, sizeof selected)) fail("unterminated name");
    strcpy(selected, out);
    printf("slot0='%s' ", selected);
    return rc;
}
static int read_match(const char *name, void *dest, unsigned limit) {
    if (strcmp(name, selected) || dest != buffer || reads > 1 ||
        limit != (reads ? 0x8000000 : 64)) fail("unexpected FAT request");
    int (*readfile)(const char *, void *, unsigned) = (void *)(memory + 0x25408);
    int n = readfile(name, dest, limit);
    printf("read=%d ", n);
    if (n != (int)(reads ? length : 64) || memcmp(dest, image, n)) fail("FAT bytes differ");
    reads++;
    if (reads == 2 && !strcmp(expect, "damaged")) buffer[100] ^= 1;
    return n;
}
static int parser(const char *text, int flags) {
    if (flags != 2 || (const unsigned char *)text != buffer + 72 || buffer[length] ||
        memcmp(text, image + 72, length - 72) || calls || strcmp(expect, "dispatch"))
        fail("unexpected parser dispatch");
    calls++;
    return 0;
}
static void display(const char *s) {
    if (!strcmp(s, "FaiL")) saw_fail++;
    else if (!strcmp(s, "dOnE")) {
        if (searches != 1 || reads != 2 || calls != 1 || saw_fail || !blocks)
            fail("unexpected completion");
        printf("PASS parser flags=2, exact MAINSSH script, block calls=%u\n", blocks);
        exit(0);
    } else if (strcmp(s, "UPdt")) fail("unexpected display");
}
static void delay(unsigned ms) { (void)ms; fail("unexpected delay"); }
#include "usb_scan_replay.h"

static void relocate(unsigned at) {
    uint32_t v;
    memcpy(&v, memory + at, 4);
    unsigned off = v - 0x8ff00000;
    switch (off) {
    case 0x46bc: pointer_at(at, (uintptr_t)memset); break;
    case 0x13afc: pointer_at(at, (uintptr_t)discard_printf); break;
    case 0x24094: pointer_at(at, (uintptr_t)memcpy); break;
    case 0x242d4: pointer_at(at, (uintptr_t)strlen); break;
    default:
        if (off >= 0x100000) fail("literal outside arena");
        pointer_at(at, (uintptr_t)(memory + off));
    }
}

static void map_fat(const char *path) {
    FILE *f = fopen(path, "rb");
    if (!f) fail("loader");
    copy_region(f, 0x21100, 0x211ac - 0x21100);  /* tokenizer */
    copy_region(f, 0x2120c, 0x212a0 - 0x2120c);  /* family substring */
    copy_region(f, 0x24500, 0x25ab8 - 0x24500);  /* FAT including wildcard search */
    copy_region(f, 0x2a000, 0x9000);
    copy_region(f, 0x35b78, 0x3634c - 0x35b78);
    fclose(f);
    for (unsigned i = 0; i < sizeof literals / sizeof *literals; i++) relocate(literals[i]);
    const unsigned ranges[][2] = {{0x211a0,0x211ac}, {0x21298,0x212a0},
        {0x25888,0x258a8}, {0x259e4,0x25a00}, {0x25aa8,0x25ab8}};
    for (unsigned i = 0; i < sizeof ranges / sizeof *ranges; i++)
        for (unsigned j = ranges[i][0]; j < ranges[i][1]; j += 4) relocate(j);
    pointer_at(0x200d0, (uintptr_t)(memory + 0x21240));
    device[25] = (uintptr_t)readblocks;
    pointer_at(0x43bd8, (uintptr_t)device);
    pointer_at(0x43bd4, 2048);
    if (mprotect(memory + 0x21000, 4096, PROT_READ | PROT_EXEC) ||
        mprotect(memory + 0x24000, 8192, PROT_READ | PROT_EXEC)) fail("protect");
}

int main(int argc, char **argv) {
    if (argc != 5) fail("loader, script, synthetic FAT32 disk, expected result");
    setbuf(stdout, NULL);
    expect = argv[4];
    image = read_image(argv[2], &length);
    if (length < 73 || length >= sizeof buffer || image[30] != 6 || be32(image + 64) != length - 72)
        fail("wrong MAINSSH candidate");
    fd = open(argv[3], O_RDONLY);
    struct stat st;
    if (fd < 0 || fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_size < 2102048 * 512 || st.st_size % 512)
        fail("expected synthetic disk file");
    /* The optional Debian partition is outside the scanner fixture. */
    sectors = 2102048;
    memory = mmap(NULL, 0x100000, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (memory == MAP_FAILED) fail("mmap");
    map_scan(argv[1], idle);
    map_fat(argv[1]);
    seal_scan();
    int result = ((int (*)(void))(memory + 0x1fd78))();
    int bad = !strcmp(expect, "damaged");
    if (!bad && strcmp(expect, "no-match") && strcmp(expect, "filtered")) fail("no dispatch");
    int empty_slot = !strcmp(expect, "no-match");
    if (searches != 1 || !blocks || calls || stops != 2 || reads != (bad ? 2u : 0u) ||
        saw_fail != bad || result != (bad ? -1 : 0) || (selected[0] == 0) != empty_slot)
        fail("unexpected scanner return");
    printf("PASS %s, no parser, block calls=%u\n", expect, blocks);
    return 0;
}
