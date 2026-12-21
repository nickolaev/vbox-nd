/* Run from the ramdisk, before mounting the Debian root. Only partition 2
 * of the generated, dedicated MBR disk may consume the unused tail. */
#define _FILE_OFFSET_BITS 64
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>
#ifndef GROW_FILE_TEST
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/sysmacros.h>
#endif

#define SECTOR 512
#define START 2103296
#define REQUIRE(expr) do { if (!(expr)) { \
    fprintf(stderr, "grow: failed check: %s\n", #expr); exit(1); } } while (0)

static uint32_t le32(const unsigned char *p)
{
    return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24;
}

static uint64_t sectors(int fd, const char *path)
{
    struct stat st;
    REQUIRE(fstat(fd, &st) == 0);
#ifdef GROW_FILE_TEST
    (void)path;
    REQUIRE(S_ISREG(st.st_mode) && st.st_size > 0);
    uint64_t bytes = st.st_size;
#else
    uint64_t bytes;
    int logical;
    REQUIRE(S_ISBLK(st.st_mode));
    REQUIRE(ioctl(fd, BLKSSZGET, &logical) == 0 && logical == SECTOR);
    REQUIRE(ioctl(fd, BLKGETSIZE64, &bytes) == 0);
    /* Never rely on a filename alone to identify the parent of the root. */
    char attr[64];
    snprintf(attr, sizeof(attr), "/sys/class/block/%s/dev", path + 5);
    FILE *f = fopen(attr, "r");
    unsigned int maj, min;
    REQUIRE(f && fscanf(f, "%u:%u", &maj, &min) == 2);
    fclose(f);
    REQUIRE(st.st_rdev == makedev(maj, min));
#endif
    REQUIRE(bytes % SECTOR == 0 && bytes / SECTOR <= (1ULL << 32));
    return bytes / SECTOR;
}

static void check_root(const char *path, uint32_t count, const char *uuid)
{
    unsigned char sb[128];
    int fd = open(path, O_RDONLY | O_NOFOLLOW);
    REQUIRE(fd >= 0 && sectors(fd, path) == count);
    REQUIRE(pread(fd, sb, sizeof(sb), 1024) == sizeof(sb));
    close(fd);
    REQUIRE(sb[56] == 0x53 && sb[57] == 0xef);
    REQUIRE(le32(sb + 24) <= 2 && le32(sb + 4) > 0);
    REQUIRE((uint64_t)le32(sb + 4) * (2U << le32(sb + 24)) <= count);
    char id[37];
    int pos = 0;
    for (int i = 0; i < 16; ++i) {
        if (i == 4 || i == 6 || i == 8 || i == 10)
            id[pos++] = '-';
        pos += sprintf(id + pos, "%02x", sb[104 + i]);
    }
    REQUIRE(strcmp(id, uuid) == 0);
}

static void run(const char *tool, const char *option, const char *root, int max_status)
{
    pid_t pid = fork();
    REQUIRE(pid >= 0);
    if (!pid) {
        execlp(tool, tool, option, root, (char *)NULL);
        perror(tool);
        _exit(127);
    }
    int status;
    REQUIRE(waitpid(pid, &status, 0) == pid && WIFEXITED(status)
            && WEXITSTATUS(status) <= max_status);
}

int main(int argc, char **argv)
{
    int check = argc == 5 && strcmp(argv[1], "--check") == 0;
    REQUIRE(argc == 4 + check);
    const char *disk = argv[1 + check], *root = argv[2 + check], *uuid = argv[3 + check];
#ifndef GROW_FILE_TEST
    REQUIRE(strlen(disk) == 8 && (!strncmp(disk, "/dev/sd", 7) || !strncmp(disk, "/dev/hd", 7)));
    REQUIRE(disk[7] >= 'a' && disk[7] <= 'z');
    REQUIRE(!strncmp(root, disk, 8) && !strcmp(root + 8, "2"));
    char attr[64];
    snprintf(attr, sizeof(attr), "/sys/block/%s/%s/start", disk + 5, root + 5);
    FILE *f = fopen(attr, "r");
    unsigned long start;
    REQUIRE(f && fscanf(f, "%lu", &start) == 1 && start == START);
    fclose(f);
#endif
    /* O_EXCL on the whole disk refuses mounted partitions. Close the root
     * descriptor before BLKRRPART so the kernel can discard its mapping. */
    int fd = open(disk, O_NOFOLLOW | O_CLOEXEC | (check ? O_RDONLY : O_RDWR | O_EXCL));
    REQUIRE(fd >= 0);
    uint64_t size = sectors(fd, disk);
    unsigned char mbr[SECTOR];
    REQUIRE(pread(fd, mbr, SECTOR, 0) == SECTOR);
    REQUIRE(mbr[510] == 0x55 && mbr[511] == 0xaa);
    REQUIRE(mbr[450] == 0x0b && le32(mbr + 454) == 2048 && le32(mbr + 458) == 2100000);
    REQUIRE(mbr[466] == 0x83 && le32(mbr + 470) == START);
    REQUIRE(!memcmp(mbr + 478, (unsigned char[32]){0}, 32));
    uint32_t old = le32(mbr + 474);
    REQUIRE(size > START && old && old <= size - START);
    check_root(root, old, uuid);
    if (check)
        return 0;

    /* Run before any MBR edit. e2fsck may return 1 for corrected errors. */
    close(fd);
    run("e2fsck", "-pf", root, 1);
    uint32_t target = size - START;
    if (old < target) {
        fd = open(disk, O_NOFOLLOW | O_RDWR | O_EXCL);
        unsigned char current[SECTOR];
        REQUIRE(fd >= 0 && sectors(fd, disk) == size);
        REQUIRE(pread(fd, current, SECTOR, 0) == SECTOR && !memcmp(current, mbr, SECTOR));
        check_root(root, old, uuid);
        for (int i = 0; i < 4; ++i)
            mbr[474 + i] = target >> (8 * i);
        REQUIRE(pwrite(fd, mbr, SECTOR, 0) == SECTOR && fsync(fd) == 0);
        REQUIRE(pread(fd, current, SECTOR, 0) == SECTOR && !memcmp(current, mbr, SECTOR));
#ifdef GROW_FILE_TEST
        REQUIRE(truncate(root, (off_t)target * SECTOR) == 0);
#else
        REQUIRE(ioctl(fd, BLKRRPART, 0) == 0);
#endif
        close(fd);
    }
    /* Always retry the filesystem step if an earlier boot only expanded
     * the partition. resize2fs exits successfully if already at capacity. */
    check_root(root, target, uuid);
    run("resize2fs", "-p", root, 0);
    return 0;
}
