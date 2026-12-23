/* Consume independently owned vendor shared rings and emit validated MPEG-TS packets. */
#include "bridge.h"
#include <dlfcn.h>
#include <errno.h>
#include <limits.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#define RELEASE_BATCH 8
/* The .20 firmware adds two words after ready and copies 32 more config
 * bytes. For ordinary MPEG-TS, the prefix, stride and ready count agree. */
struct ring {
    pthread_mutex_t mutex;
    unsigned ready;
};
_Static_assert(sizeof(struct ring) == 28, "SH4 shared mutex ABI");

struct stream_config_v26620 {
    struct stream_config common;
    uint32_t extension[8];
};
_Static_assert(sizeof(struct stream_config_v26620) == 104, "VJ.2.66.20 stream ABI");

struct capture_state {
    unsigned (*stop)(unsigned, void *);
    unsigned (*close)(unsigned, void *);
    unsigned *handle;
    struct ring *ring;
    unsigned char *slots_base;
    int v26620;
    unsigned index, stride, count, bytes, pos, empty;
    uint64_t total;
    unsigned peak_ready, full_polls;
    uint64_t polls, slots, last_drain_us, max_gap_us, max_drain_us;
};

static uint64_t clock_us(void)
{
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now)) return 0;
    return (uint64_t)now.tv_sec * 1000000 + now.tv_nsec / 1000;
}

static void observe_ready(struct capture_state *state, unsigned ready)
{
    if (ready > state->peak_ready) state->peak_ready = ready;
}

static int close_stream(struct capture_state *state)
{
    uint64_t started = clock_us();
    unsigned rc = state->close(state->index, state->handle);
    fprintf(stderr, "close %#x\nclose elapsed us %llu\n", rc,
            (unsigned long long)(clock_us() - started));
    return rc == OK ? 0 : CAPTURE_CLEANUP_FAILED;
}

static int stop_stream(struct capture_state *state, int failed_start)
{
    uint64_t started = clock_us();
    unsigned rc = state->stop(state->index, state->handle);
    fprintf(stderr, "stop %#x\nstop elapsed us %llu\n", rc,
            (unsigned long long)(clock_us() - started));
    /* StopCapture in .20 submits the platform stop, unlike .66 where
     * CloseStream submits it. A known inactive handle can be closed after
     * a failed start. Other .20 stop errors require SDK teardown. */
    if (state->v26620 && rc != OK && rc != 0xc1000503u) {
        fprintf(stderr, "stop submission failed; deferring close to SDK teardown\n");
        return CAPTURE_CLEANUP_FAILED;
    }
    int end = close_stream(state);
    if (end) return end;
    return rc != OK && !(failed_start && rc == 0xc1000503u);
}

int capture_begin(void *lib, struct request *req, struct capture_state **result)
{
    struct stream_config *cfg = &req->stream;
    struct capture_state *state = calloc(1, sizeof(*state));
    *result = NULL;
    if (!state) return 1;
    state->index = req->tuner;
    /* The production launcher checks the complete version-specific hashes.
     * This marker is exported by the .20 library only. */
    state->v26620 = dlsym(lib, "ADPTSE_StopCaptureULEStream") != NULL;
    state->stop = symbol(lib, "ADPTSE_StopCapture");
    state->close = symbol(lib, "ADPTSE_CloseStream");
    unsigned (*open)(unsigned, void *, unsigned **) = symbol(lib, "ADPTSE_OpenStream");
    unsigned (*start)(unsigned, void *) = symbol(lib, "ADPTSE_StartCapture");
    struct stream_config_v26620 extended = {.common = *cfg};
    void *vendor_cfg = state->v26620 ? (void *)&extended : (void *)cfg;
    unsigned rc = open(state->index, vendor_cfg, &state->handle);
    fprintf(stderr, "open stream %#x\n", rc);
    if (rc != OK || !state->handle) {
        int error = state->handle || rc == OK ? CAPTURE_CLEANUP_FAILED : 1;
        free(state);
        return error;
    }
    unsigned *handle = state->handle;
    state->ring = (void *)(uintptr_t)handle[17];
    state->stride = cfg->bytes + 4;
    state->count = cfg->buffers;
    state->bytes = cfg->bytes;
    unsigned header = sizeof(struct ring) + (state->v26620 ? 8 : 0);
    state->slots_base = (void *)(uintptr_t)handle[16];
    fprintf(stderr, "stride %u slots %u ring header %u\n", handle[23], handle[24], header);
    if (!state->ring || handle[23] != state->stride || handle[24] != state->count ||
        handle[16] != (uintptr_t)state->ring + header) {
        int end = close_stream(state);
        free(state);
        return end ? end : 1;
    }
    rc = start(state->index, handle);
    fprintf(stderr, "start %#x\n", rc);
    if (rc != OK) {
        int end = stop_stream(state, 1);
        free(state);
        return end ? end : 1;
    }
    state->last_drain_us = clock_us();
    *result = state;
    return 0;
}

int capture_drain_budget(struct capture_state *state, int (*consume)(void *, const uint8_t *, size_t),
                         void *context, unsigned budget, unsigned *remaining)
{
    struct ring *ring = state->ring;
    uint64_t started = clock_us();
    if (state->last_drain_us && started >= state->last_drain_us &&
        started - state->last_drain_us > state->max_gap_us)
        state->max_gap_us = started - state->last_drain_us;
    state->last_drain_us = started;
    ++state->polls;
    pthread_mutex_lock(&ring->mutex);
    unsigned ready = ring->ready;
    pthread_mutex_unlock(&ring->mutex);
    observe_ready(state, ready);
    if (ready >= state->count) ++state->full_polls;
    if (remaining) *remaining = ready;
    if (ready > state->count) return 1;
    unsigned count = ready < budget ? ready : budget;
    int failed = 0;
    int saved_errno = 0;
    /* Each processed slot is no longer referenced by the consumer after
     * consume returns. Release only those slots under the same mutex used
     * by the producer. New arrivals remain queued after the initial snapshot. */
    for (unsigned done = 0; done < count;) {
        unsigned batch = count - done < RELEASE_BATCH ? count - done : RELEASE_BATCH;
        for (unsigned j = 0; j < batch; j++) {
            unsigned char *slot = state->slots_base + state->pos * state->stride;
            unsigned len;
            memcpy(&len, slot, 4);
            if (++state->pos == state->count) state->pos = 0;
            if (!len) { state->empty++; continue; }
            if (failed) continue;
            if (len > state->bytes || len % 188) { failed = 1; continue; }
            for (unsigned off = 0; off < len; off += 188)
                if (slot[4 + off] != 0x47) { failed = 1; break; }
            if (!failed && consume(context, slot + 4, len)) {
                saved_errno = errno;
                failed = 1;
            }
            if (!failed) state->total += len;
        }
        pthread_mutex_lock(&ring->mutex);
        ready = ring->ready;
        observe_ready(state, ready);
        if (ready < batch || ready > state->count) {
            failed = 1;
            pthread_mutex_unlock(&ring->mutex);
            break;
        }
        ring->ready = ready - batch;
        if (remaining) *remaining = ring->ready;
        pthread_mutex_unlock(&ring->mutex);
        state->slots += batch;
        done += batch;
    }
    uint64_t ended = clock_us();
    if (started && ended >= started && ended - started > state->max_drain_us)
        state->max_drain_us = ended - started;
    if (failed && saved_errno) errno = saved_errno;
    return failed;
}

int capture_drain(struct capture_state *state, int (*consume)(void *, const uint8_t *, size_t), void *context)
{
    return capture_drain_budget(state, consume, context, UINT_MAX, NULL);
}

int capture_end(struct capture_state *state, uint64_t *total)
{
    if (!state) return 0;
    /* The ring remains owned by the vendor until CloseStream. Sample
     * publication backlog before stop, without holding the mutex across it. */
    if (!pthread_mutex_trylock(&state->ring->mutex)) {
        unsigned ready = state->ring->ready;
        pthread_mutex_unlock(&state->ring->mutex);
        fprintf(stderr, "capture tuner %u ready at stop %u\n", state->index, ready);
    } else {
        fprintf(stderr, "capture tuner %u ready at stop unavailable\n", state->index);
    }
    fprintf(stderr, "TS bytes %llu, empty slots %u\n", (unsigned long long)state->total, state->empty);
    fprintf(stderr, "capture tuner %u ring slots %u consumed %llu polls %llu peak ready %u full polls %u max gap us %llu max drain us %llu\n",
            state->index, state->count, (unsigned long long)state->slots, (unsigned long long)state->polls,
            state->peak_ready, state->full_polls, (unsigned long long)state->max_gap_us,
            (unsigned long long)state->max_drain_us);
    int end = stop_stream(state, 0);
    if (total) *total = state->total;
    free(state);
    return end;
}

static int write_packets(void *context, const uint8_t *data, size_t len)
{
    return fwrite(data, 1, len, context) != len;
}

int capture(void *lib, FILE *out, struct request *req)
{
    struct capture_state *state;
    int begin = capture_begin(lib, req, &state);
    if (begin) return begin;
    int failed = 0;
    for (unsigned i = 0; (!req->seconds || i < req->seconds * 100) && !stopping; i++) {
        usleep(10000);
        if (req->live && disconnected(out)) break;
        errno = 0;
        if (capture_drain(state, write_packets, out)) {
            if (req->live && (errno == EPIPE || errno == ECONNRESET)) break;
            fprintf(stderr, "TS sync or output error\n");
            failed = 1;
            break;
        }
    }
    uint64_t total = 0;
    int end = capture_end(state, &total);
    return end ? end : failed || (!total && !req->live);
}
