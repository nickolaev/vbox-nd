/* VJ.2.66 SH4 process adapter. Keep vendor diagnostics off the data fd. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/file.h>
#include <fcntl.h>
#include <stdarg.h>
#include <pthread.h>
#include <signal.h>

#define OK 0x00ff0000u
static volatile sig_atomic_t stopping;
static void interrupt(int sig) { stopping = sig; }
static unsigned sdk_result = 1;

/* The stock logger needs a separate shared memory service. */
void *VboxLogAtach(unsigned module, void **entry)
{
    static unsigned token;
    (void)module;
    *entry = &token;
    return &token;
}
void VboxLogDetach(void) {}
void VboxLogBacktrace(void) {}
void VboxLogPrint(unsigned level, void *entry, const char *fmt, ...)
{
    (void)entry;
    if (level > 4 || !fmt) return;
    va_list ap;
    va_start(ap, fmt);
    vfprintf(stderr, fmt, ap);
    va_end(ap);
}

static void *load(const char *path)
{
    void *lib = dlopen(path, RTLD_NOW | RTLD_GLOBAL);
    if (!lib) {
        fprintf(stderr, "%s\n", dlerror());
        exit(1);
    }
    return lib;
}

static void *symbol(void *lib, const char *name)
{
    void *fn = dlsym(lib, name);
    if (!fn) {
        fprintf(stderr, "%s\n", dlerror());
        exit(1);
    }
    return fn;
}

static const char *revision(void *lib, const char *name)
{
    const char *(*get)(void) = symbol(lib, name);
    const char *s = get();
    if (!s || !*s || strspn(s, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_.") != strlen(s)) {
        fprintf(stderr, "%s failed\n", name);
        exit(1);
    }
    return s;
}

/* Same SDK setup as stapp_main, minus the interactive test tool fork. */
unsigned stapp_main(void)
{
    unsigned (*sdk_init)(unsigned) = symbol(RTLD_DEFAULT, "STSDK_Init");
    fprintf(stderr, "starting SDK without test tool\n");
    sdk_result = sdk_init(0x2ef & ~0x20);
    fprintf(stderr, "SDK result %#x\n", sdk_result);
    return sdk_result;
}

static unsigned ignore_event(void) { return 0; }

/* ADPTSE_CallLockStatus dispatches through callback 6 on an SDK thread.
 * A concurrent raw GetTunerInfo ioctl can hang the stock driver. */
static pthread_mutex_t event_lock = PTHREAD_MUTEX_INITIALIZER;
static unsigned locked[2];
static unsigned lock_event(unsigned tuner, unsigned value)
{
    if (tuner < 2) {
        pthread_mutex_lock(&event_lock);
        locked[tuner] = value == 3;
        pthread_mutex_unlock(&event_lock);
    }
    return 0;
}

struct stream_config {
    uint32_t flags;
    uint16_t pids[24];
    uint32_t count, buffers, bytes, cookie;
    unsigned (*callback)(void);
};
struct ring {
    pthread_mutex_t mutex;
    unsigned ready;
    unsigned char slots[];
};
_Static_assert(sizeof(struct stream_config) == 72, "SH4 stream ABI");
_Static_assert(sizeof(struct ring) == 28, "SH4 shared mutex ABI");

struct request {
    unsigned tuner, channel, khz, seconds, symbol_rate, modulation;
    struct stream_config stream;
};

static int capture(void *lib, FILE *out, struct request *req)
{
    struct stream_config *cfg = &req->stream;
    unsigned index = req->tuner;
    unsigned (*open_stream)(unsigned, void *, unsigned **) = symbol(lib, "ADPTSE_OpenStream");
    unsigned (*start)(unsigned, void *) = symbol(lib, "ADPTSE_StartCapture");
    unsigned (*stop)(unsigned, void *) = symbol(lib, "ADPTSE_StopCapture");
    unsigned (*close_stream)(unsigned, void *) = symbol(lib, "ADPTSE_CloseStream");
    unsigned *handle = NULL;
    unsigned rc = open_stream(index, cfg, &handle);
    fprintf(stderr, "open stream %#x\n", rc);
    if (rc != OK || !handle) return 1;
    unsigned total = 0, pos = 0, empty = 0;
    struct ring *ring = (void *)(uintptr_t)handle[17];
    fprintf(stderr, "stride %u slots %u\n", handle[23], handle[24]);
    if (!ring || handle[23] != cfg->bytes + 4 || handle[24] != cfg->buffers ||
        handle[16] != (uintptr_t)ring->slots) goto done;
    rc = start(index, handle);
    fprintf(stderr, "start %#x\n", rc);
    if (rc != OK) goto done;
    for (unsigned i = 0; (!req->seconds || i < req->seconds * 100) && !stopping; i++) {
        usleep(10000);
        pthread_mutex_lock(&ring->mutex);
        unsigned ready = ring->ready;
        pthread_mutex_unlock(&ring->mutex);
        if (!ready) continue;
        if (ready > cfg->buffers) { rc = 1; break; }
        for (unsigned j = 0; j < ready; j++) {
            unsigned char *slot = ring->slots + pos * (cfg->bytes + 4);
            unsigned len;
            memcpy(&len, slot, 4);
            pos = (pos + 1) % cfg->buffers;
            if (!len) {
                empty++;
                continue;
            }
            if (len > cfg->bytes || len % 188) {
                fprintf(stderr, "bad TS slot or write error, length %u\n", len);
                rc = 1;
                break;
            }
            for (unsigned off = 0; off < len; off += 188)
                if (slot[4 + off] != 0x47) rc = 1;
            if (rc != OK || fwrite(slot + 4, 1, len, out) != len) {
                fprintf(stderr, "TS sync or output error\n");
                rc = 1;
                break;
            }
            total += len;
        }
        if (rc != OK) break;
        pthread_mutex_lock(&ring->mutex);
        ring->ready -= ready;
        pthread_mutex_unlock(&ring->mutex);
    }
    if (stop(index, handle) != OK) rc = 1;
done:
    fprintf(stderr, "TS bytes %u, empty slots %u\n", total, empty);
    unsigned end = close_stream(index, handle);
    fprintf(stderr, "close %#x\n", end);
    return !total || rc != OK || end != OK;
}

static int tune(void *lib, FILE *out, struct request *req)
{
    unsigned index = req->tuner;
    static void *callbacks[8] = {
        ignore_event, ignore_event, ignore_event, ignore_event,
        ignore_event, ignore_event, lock_event, ignore_event
    };
    unsigned (*reg)(unsigned, void *, unsigned) = symbol(lib, "ADPTSE_RegisterApp");
    unsigned (*unreg)(unsigned) = symbol(lib, "ADPTSE_UnRegisterApp");
    unsigned (*set)(unsigned, void *) = symbol(lib, "ADPTSE_SetTunerDVBC");
    unsigned rc = reg(index, callbacks, 1);
    fprintf(stderr, "register %#x\n", rc);
    if (rc != OK) return 1;
    /* VJ.2.66 cable settings. The double at byte 4 is unaligned. */
    unsigned settings[9] = {req->channel};
    double rate = req->symbol_rate;
    memcpy(settings + 1, &rate, sizeof(rate));
    settings[5] = req->khz;
    settings[6] = req->modulation; /* inversion 0 */
    rc = set(index, settings);
    fprintf(stderr, "set %#x\n", rc);
    unsigned state = 0;
    if (rc == OK) {
        for (int i = 0; i < 20 && !stopping; i++) {
            usleep(250000);
            pthread_mutex_lock(&event_lock);
            state = locked[index];
            pthread_mutex_unlock(&event_lock);
            if (state) break;
        }
        fprintf(stderr, "lock callback %u\n", state);
        rc = 0;
        if (req->stream.count) rc = !state || stopping || capture(lib, out, req);
        else
            fprintf(out, "{\"tuner\":%u,\"frequency_khz\":%u,\"locked\":%s}\n",
                    index, settings[5], state ? "true" : "false");
    }
    unsigned end = unreg(index);
    fprintf(stderr, "unregister %#x\n", end);
    return rc || end != OK;
}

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
    struct request req = {.symbol_rate = 6900, .modulation = 6, .stream = {.buffers = 256, .bytes = 1316, .callback = ignore_event}};
    const char *rate = getenv("STAPI_SYMBOL_RATE");
    const char *modulation = getenv("STAPI_MODULATION");
    if (rate) req.symbol_rate = number(rate, 65535);
    if (modulation) req.modulation = number(modulation, 6);
    if (req.symbol_rate < 1000 || (req.modulation != 4 && req.modulation != 6)) {
        fprintf(stderr, "unsupported symbol rate or modulation\n");
        return 2;
    }
    if (!parse(argc, argv, &req)) {
        fprintf(stderr, "usage: bridge probe | boards | tune TUNER KHZ | capture TUNER KHZ SECONDS PID [PID ...]\n");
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
    load("./libics.so");
    load("./libmme.so");
    void *lib = load("./libAdptseLib.so");
    const char *fe = revision(lib, "STFRONTEND_GetRevision");
    const char *pti = revision(lib, "STPTI_GetRevision");
    const char *sdk = revision(lib, "STSDK_GetRevision");
    if (!strcmp(argv[1], "probe")) {
        fprintf(out, "{\"frontend\":\"%s\",\"transport\":\"%s\",\"sdk\":\"%s\"}\n", fe, pti, sdk);
        return 0;
    }
    unsigned (*init)(void) = symbol(lib, "ADPTSE_SystemInit");
    unsigned (*term)(void) = symbol(lib, "ADPTSE_SystemDeInit");
    unsigned (*query)(unsigned *) = symbol(lib, "ADPTSE_QueryNumBoards");
    unsigned (*tuners)(void) = symbol(lib, "GetBoardTunerNum");
    unsigned (*type)(void) = symbol(lib, "GetBoardType");
    unsigned count = 0;
    fprintf(stderr, "initializing\n");
    unsigned rc = init();
    fprintf(stderr, "init %#x\n", rc);
    if (rc != OK) return 1;
    rc = sdk_result || stopping ? 1 : query(&count);
    if (rc == OK && req.khz) {
        if (count != 2 || tuners() != 2 || type() != 0x3452 || tune(lib, out, &req)) rc = 1;
    } else if (rc == OK)
        fprintf(out, "{\"boards\":%u,\"board_type\":\"%04x\",\"tuners\":%u}\n",
                count, type(), tuners());
    fprintf(stderr, "query %#x, terminating\n", rc);
    unsigned end = term();
    fprintf(stderr, "term %#x\n", end);
    return rc != OK || end != OK || stopping;
}
