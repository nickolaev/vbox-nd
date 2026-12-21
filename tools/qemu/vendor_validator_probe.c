/* Offline SH4 probe for exactly VJ.2.66 libAdptseLib.so.
 * Copies ONLY the two validation functions, CRC implementation and read-only
 * constants. No ELF loader, constructors, updater, flash routines or device I/O.
 * Build -O0 against the already-tested static SH4 musl toolchain.
 * Caller MUST verify library SHA256 before running; see UPDATER_REVERSE.md.
 */
#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>

typedef int (*validator)(void *, unsigned int);
typedef uint32_t (*crc_function)(uint32_t, const void *, unsigned int);
static unsigned char *memory;
static uint32_t log_entry, image_sizes[16];
static validator header_check, checksum_check;
static crc_function vendor_crc;

static void fail(const char *reason) { fprintf(stderr, "%s\n", reason); exit(2); }
static uint32_t swap32(uint32_t n) {
    return (n >> 24) | ((n >> 8) & 0xff00) | ((n << 8) & 0xff0000) | (n << 24);
}
static int discard_log(int level, void *entry, const char *format, ...) {
    (void)level; (void)entry; (void)format; return 0;
}
static int discard_printf(const char *format, ...) { (void)format; return 0; }
static uint32_t be32(const unsigned char *p) {
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | p[3];
}
static void put_be32(unsigned char *p, uint32_t n) {
    p[0] = n >> 24; p[1] = n >> 16; p[2] = n >> 8; p[3] = n;
}
static void pointer_at(unsigned int offset, uintptr_t value) {
    uint32_t word = (uint32_t)value;
    memcpy(memory + offset, &word, 4);
}
static void copy_region(FILE *file, unsigned int offset, unsigned int length) {
    if (fseek(file, (long)offset, SEEK_SET) || fread(memory + offset, 1, length, file) != length)
        fail("cannot read exact vendor region");
}
static void initialize(const char *path) {
    FILE *file = fopen(path, "rb");
    if (!file) fail("cannot open library");
    memory = mmap(NULL, 0x160000, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (memory == MAP_FAILED) fail("mmap failed");
    copy_region(file, 0x88644, 0x8887c - 0x88644);
    copy_region(file, 0x8946c, 0x8955c - 0x8946c);
    copy_region(file, 0x14f000, 0x1000);
    fclose(file);
    /* R_SH_RELATIVE literals, recorded with readelf -rW on the pinned library. */
    const unsigned int relative[] = {
        0x886c0, 0x886c8, 0x88838, 0x8883c, 0x88840, 0x88844,
        0x88854, 0x8885c, 0x88864, 0x88868, 0x88870, 0x88874,
        0x88878, 0x89558
    };
    for (unsigned int i = 0; i < sizeof(relative)/sizeof(relative[0]); i++) {
        uint32_t addend;
        memcpy(&addend, memory + relative[i], 4);
        pointer_at(relative[i], (uintptr_t)memory + addend);
    }
    /* Whitelisted R_SH_DIR32 imports. No access to the rest of the library. */
    pointer_at(0x886b4, (uintptr_t)swap32);
    pointer_at(0x886b8, (uintptr_t)memory + 0x8946c);
    pointer_at(0x886bc, (uintptr_t)&log_entry);
    pointer_at(0x886c4, (uintptr_t)discard_log);
    pointer_at(0x8882c, (uintptr_t)swap32);
    pointer_at(0x88830, (uintptr_t)discard_printf);
    pointer_at(0x8884c, (uintptr_t)discard_log);
    pointer_at(0x88850, (uintptr_t)&log_entry);
    pointer_at(0x88858, (uintptr_t)memory + 0x8946c);
    pointer_at(0x88860, (uintptr_t)swap32);
    pointer_at(0x8886c, (uintptr_t)image_sizes);
    if (mprotect(memory + 0x88000, 0x2000, PROT_READ | PROT_EXEC)) fail("mprotect code failed");
    if (mprotect(memory + 0x14f000, 0x1000, PROT_READ)) fail("mprotect constants failed");
    header_check = (validator)(memory + 0x886cc);
    checksum_check = (validator)(memory + 0x88644);
    vendor_crc = (crc_function)(memory + 0x8946c);
    if (vendor_crc(0, "123456789", 9) != 0xcbf43926U) fail("vendor CRC known-vector failed");
}
static unsigned char *read_image(const char *path, unsigned int *length) {
    FILE *file = fopen(path, "rb");
    if (!file || fseek(file, 0, SEEK_END)) fail("cannot open image");
    long size = ftell(file);
    if (size < 64 || size > 64 * 1024 * 1024) fail("image outside bounded test size");
    rewind(file);
    unsigned char *data = malloc((size_t)size);
    if (!data || fread(data, 1, (size_t)size, file) != (size_t)size) fail("image read failed");
    fclose(file); *length = (unsigned int)size; return data;
}
static int check(const char *name, unsigned char *data, unsigned int length) {
    if (length < 64) fail("short image");
    int h = header_check(data, length);
    int d = checksum_check(data, length);
    printf("%s header=%d checksum=%d\n", name, h, d);
    return h >= 0 && d == 0;
}
static void rehash_header(unsigned char *data) {
    memset(data + 4, 0, 4);
    put_be32(data + 4, vendor_crc(0, data, 64));
}
static void negative_tests(const unsigned char *original, unsigned int length) {
    unsigned char *data = malloc(length);
    if (!data) fail("allocation failed");
    for (int test = 0; test < 6; test++) {
        memcpy(data, original, length);
        const char *name = NULL;
        switch (test) {
        case 0: name = "bad-magic"; data[0] ^= 1; rehash_header(data); break;
        case 1: name = "bad-architecture"; data[29] = 2; rehash_header(data); break;
        case 2: name = "bad-type"; data[30] = 1; rehash_header(data); break;
        case 3: name = "bad-header-crc"; data[4] ^= 1; break;
        case 4: name = "bad-data-crc"; data[length - 1] ^= 1; break;
        case 5: name = "wrong-total-length"; put_be32(data + 12, length - 63); rehash_header(data); break;
        }
        if (check(name, data, length)) fail("negative test unexpectedly accepted");
    }
    free(data);
}
int main(int argc, char **argv) {
    if (argc != 3) fail("usage: vendor-validator-sh4 PINNED_LIBRARY IMAGE");
    initialize(argv[1]);
    unsigned int length;
    unsigned char *data = read_image(argv[2], &length);
    unsigned char saved_header[64];
    memcpy(saved_header, data, 64);
    if (!check("outer", data, length)) return 1;
    if (data[30] == 4) {
        unsigned int sizes[16], count = 0, cursor = 64;
        while (1) {
            if (cursor + 4 > length) fail("length table overflow");
            unsigned int size = be32(data + cursor); cursor += 4;
            if (!size) break;
            if (count == 16) fail("too many parts");
            sizes[count++] = size;
        }
        for (unsigned int i = 0; i < count; i++) {
            char name[32]; snprintf(name, sizeof(name), "part-%u", i);
            if (sizes[i] > length - cursor) fail("component exceeds container");
            if (!check(name, data + cursor, sizes[i])) return 1;
            cursor += sizes[i];
            if (i + 1 < count) cursor += (4 - sizes[i] % 4) % 4;
            if (cursor > length) fail("padding exceeds container");
        }
        if (cursor != length) fail("unexpected trailer");
    }
    memcpy(data, saved_header, 64);
    negative_tests(data, length);
    free(data);
    puts("PASS: actual vendor header/data validators; negative controls rejected. NO FLASH SAFETY CLAIM.");
    return 0;
}
