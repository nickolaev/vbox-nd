/* VJ.2.66 SH4 process adapter. Keep vendor diagnostics off the data fd. */
#define _GNU_SOURCE
#include "bridge.h"
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <unistd.h>

volatile sig_atomic_t stopping;
static void interrupt(int sig) { stopping = sig; }

static unsigned number(const char *s, unsigned limit)
{
    unsigned long n = strtoul(s, NULL, 10);
    if (!*s || s[strspn(s, "0123456789")] || n > limit) {
        fprintf(stderr, "invalid number: %s\n", s);
        exit(2);
    }
    return n;
}

static int parse(int argc, char **argv, struct request *req)
{
    if (argc == 2 && !strcmp(argv[1], "live")) { req->live = 1; return 1; }
    if (argc == 2 && !strcmp(argv[1], "buffered")) { req->live = 2; return 1; }
    if (argc == 2 && (!strcmp(argv[1], "probe") || !strcmp(argv[1], "boards"))) return 1;
    if (argc >= 6 && argc <= 29 && !strcmp(argv[1], "capture")) {
        req->seconds = number(argv[4], 60);
        for (int i = 5; i < argc; i++) {
            unsigned pid = number(argv[i], 8190);
            for (unsigned j = 0; j < req->stream.count; j++)
                if (req->stream.pids[j] == pid) return 0;
            req->stream.pids[req->stream.count++] = pid;
        }
    } else if (argc != 4 || strcmp(argv[1], "tune")) return 0;
    req->tuner = number(argv[2], 1);
    req->khz = number(argv[3], 862000);
    if (req->khz < 50000) return 0;
    /* Explicit frequency. A zero channel triggers a vendor table search. */
    req->channel = 1;
    return 1;
}

int main(int argc, char **argv)
{
    /* A device-independent capability check for the launcher and cache. */
    if (argc == 2 && !strcmp(argv[1], "abi")) {
        puts("VJ.2.66,VJ.2.66.20");
        return 0;
    }
    struct request req = {.symbol_rate = 6900, .modulation = 6, .stream = {.buffers = 256, .bytes = 1316}};
    const char *rate = getenv("STAPI_SYMBOL_RATE");
    const char *modulation = getenv("STAPI_MODULATION");
    if (rate) req.symbol_rate = number(rate, 65535);
    if (modulation) req.modulation = number(modulation, 6);
    if (req.symbol_rate < 1000 || (req.modulation != 4 && req.modulation != 6)) {
        fprintf(stderr, "unsupported symbol rate or modulation\n");
        return 2;
    }
    if (!parse(argc, argv, &req)) {
        fprintf(stderr, "usage: bridge abi | probe | boards | live | buffered | tune TUNER KHZ | capture TUNER KHZ SECONDS PID [PID ...]\n");
        return 2;
    }
    signal(SIGPIPE, SIG_IGN);
    signal(SIGINT, interrupt);
    signal(SIGTERM, interrupt);
    FILE *out = fdopen(dup(1), "w");
    if (!out || dup2(2, 1) < 0) return 1;
    setbuf(stdout, NULL);
    setbuf(out, NULL);
    int lock = open(".", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (lock < 0 || flock(lock, LOCK_EX | LOCK_NB)) {
        perror("bridge lock");
        return 1;
    }
    return run_sdk(out, &req, !strcmp(argv[1], "probe"));
}
