/* VJ.2.66 slot-zero scanner, integrity checks and dispatch only.
 * Map into an existing writable guest arena before sealing executable pages. */
static int descriptor(const char *bus, int dev) {
    if (strcmp(bus, "usb") || dev) fail("unexpected USB selection");
    return 17;
}
static int partition(int dev, int part) {
    if (dev != 17 || part != 1) fail("unexpected partition");
    return 0;
}
static void bind_range(unsigned start, unsigned end) {
    for (unsigned i = start; i < end; i += 4) {
        uint32_t v;
        memcpy(&v, memory + i, 4);
        if (v >= 0x8ff00000 && v < 0x8ff54000)
            pointer_at(i, (uintptr_t)(memory + (v - 0x8ff00000)));
    }
}

static void map_scan(const char *path, void *hush_init) {
    FILE *f = fopen(path, "rb");
    if (!f) fail("boot file");
    copy_region(f, 0x1f520, 0x1f778 - 0x1f520); /* slot, length, CRC, header */
    copy_region(f, 0x1fa88, 0x1face - 0x1fa88); /* script branch only */
    copy_region(f, 0x1fcf0, 0x1fd0c - 0x1fcf0); /* return and literals */
    copy_region(f, 0x1fd78, 0x20678 - 0x1fd78); /* scanner */
    copy_region(f, 0x206ac, 0x20774 - 0x206ac); /* CRC */
    copy_region(f, 0x29238, 1024);
    copy_region(f, 0x2f710, 4);
    copy_region(f, 0x31678, 0x31f60 - 0x31678);
    copy_region(f, 0x35ad8, 0x35b78 - 0x35ad8);
    fclose(f);
    bind_range(0x1f5b8, 0x1f5d0);
    bind_range(0x1f73c, 0x1f778);
    bind_range(0x1fee4, 0x1ff50);
    bind_range(0x200b4, 0x20110);
    bind_range(0x203f8, 0x204b4);
    bind_range(0x20608, 0x20678);
    bind_range(0x35b5c, 0x35b78);
#define BIND(at, symbol) pointer_at(at, (uintptr_t)(symbol))
    BIND(0x2075c, memory + 0x29238); BIND(0x20770, memory + 0x206ac);
    BIND(0x1f5b8, buffer); BIND(0x1f740, buffer);
    BIND(0x1f5cc, discard_printf); BIND(0x1f73c, discard_printf);
    BIND(0x1fd04, buffer); BIND(0x1fd08, parser);
    BIND(0x1fee4, memset); BIND(0x1fef0, usb_stop); BIND(0x1fef8, idle);
    BIND(0x1ff00, discard_printf); BIND(0x1ff04, idle); BIND(0x1ff0c, descriptor);
    BIND(0x1ff18, partition); BIND(0x1ff20, idle); BIND(0x1ff28, idle);
    BIND(0x200bc, hush_init); BIND(0x200c0, idle); BIND(0x200c8, strlen);
    BIND(0x200cc, directory); BIND(0x200d0, strstr); BIND(0x200d8, discard_printf);
    BIND(0x200e0, read_match); BIND(0x200e4, buffer); BIND(0x200f8, idle);
    BIND(0x203fc, idle); BIND(0x2040c, read_match); BIND(0x20410, buffer);
    BIND(0x20418, discard_printf); BIND(0x20430, display); BIND(0x20438, buffer + 16);
    BIND(0x20480, idle); BIND(0x20488, idle); BIND(0x20614, discard_printf);
    BIND(0x2061c, idle); BIND(0x20650, delay); BIND(0x20658, idle);
    BIND(0x20660, display); BIND(0x2066c, idle); BIND(0x20674, usb_stop);
#undef BIND
}

static void seal_scan(void) {
    if (mprotect(memory + 0x1f000, 8192, PROT_READ | PROT_EXEC)) fail("protect");
}
