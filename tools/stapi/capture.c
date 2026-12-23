/* Consume independently owned vendor shared rings and emit validated MPEG-TS packets. */
#include "bridge.h"
#include <errno.h>
#include <limits.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#define RELEASE_BATCH 8
struct ring {
    pthread_mutex_t mutex;
    unsigned ready;
    unsigned char slots[];
};
_Static_assert(sizeof(struct ring) == 28, "SH4 shared mutex ABI");

struct capture_state {
    unsigned (*stop)(unsigned, void *);
    unsigned (*close)(unsigned, void *);
    unsigned *handle;
    struct ring *ring;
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

int capture_begin(void *lib, struct request *req, struct capture_state **result)
{
    struct stream_config *cfg = &req->stream;
    struct capture_state *state = calloc(1, sizeof(*state));
    *result = NULL;
    if (!state) return 1;
    state->index = req->tuner;
    state->stop = symbol(lib, "ADPTSE_StopCapture");
    state->close = symbol(lib, "ADPTSE_CloseStream");
    unsigned (*open)(unsigned, void *, unsigned **) = symbol(lib, "ADPTSE_OpenStream");
    unsigned (*start)(unsigned, void *) = symbol(lib, "ADPTSE_StartCapture");
    unsigned rc = open(state->index, cfg, &state->handle);
    fprintf(stderr, "open stream %#x\n", rc);
    if (rc != OK || !state->handle) goto fail;
    unsigned *handle = state->handle;
    state->ring = (void *)(uintptr_t)handle[17];
    state->stride = cfg->bytes + 4;
    state->count = cfg->buffers;
    state->bytes = cfg->bytes;
    fprintf(stderr, "stride %u slots %u\n", handle[23], handle[24]);
    if (!state->ring || handle[23] != state->stride || handle[24] != state->count ||
        handle[16] != (uintptr_t)state->ring->slots) goto close;
    rc = start(state->index, handle);
    fprintf(stderr, "start %#x\n", rc);
    if (rc != OK) goto close;
    state->last_drain_us = clock_us();
    *result = state;
    return 0;
close:
    fprintf(stderr, "close %#x\n", state->close(state->index, state->handle));
fail:
    free(state);
    return 1;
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
            unsigned char *slot = ring->slots + state->pos * state->stride;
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
    unsigned rc = state->stop(state->index, state->handle);
    fprintf(stderr, "TS bytes %llu, empty slots %u\n", (unsigned long long)state->total, state->empty);
    fprintf(stderr, "capture tuner %u ring slots %u consumed %llu polls %llu peak ready %u full polls %u max gap us %llu max drain us %llu\n",
            state->index, state->count, (unsigned long long)state->slots, (unsigned long long)state->polls,
            state->peak_ready, state->full_polls, (unsigned long long)state->max_gap_us,
            (unsigned long long)state->max_drain_us);
    unsigned end = state->close(state->index, state->handle);
    fprintf(stderr, "close %#x\n", end);
    if (total) *total = state->total;
    free(state);
    return rc != OK || end != OK;
}

static int write_packets(void *context, const uint8_t *data, size_t len)
{
    return fwrite(data, 1, len, context) != len;
}

int capture(void *lib, FILE *out, struct request *req)
{
    struct capture_state *state;
    if (capture_begin(lib, req, &state)) return 1;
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
    failed |= capture_end(state, &total);
    return failed || (!total && !req->live);
}
