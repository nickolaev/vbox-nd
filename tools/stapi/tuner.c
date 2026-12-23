/* DVB-C registration, tuning and asynchronous lock notification. */
#include "bridge.h"
#include <pthread.h>
#include <stdlib.h>
#include <time.h>
#include <string.h>
#include <unistd.h>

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

static int register_tuner(void *lib, struct request *req)
{
    unsigned index = req->tuner;
    req->stream.callback = ignore_event;
    static void *callbacks[8] = {
        ignore_event, ignore_event, ignore_event, ignore_event,
        ignore_event, ignore_event, lock_event, ignore_event
    };
    unsigned (*reg)(unsigned, void *, unsigned) = symbol(lib, "ADPTSE_RegisterApp");
    unsigned (*set)(unsigned, void *) = symbol(lib, "ADPTSE_SetTunerDVBC");
    pthread_mutex_lock(&event_lock);
    locked[index] = 0;
    pthread_mutex_unlock(&event_lock);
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
    if (rc == OK) return 0;
    unsigned (*unreg)(unsigned) = symbol(lib, "ADPTSE_UnRegisterApp");
    fprintf(stderr, "unregister %#x\n", unreg(index));
    return 1;
}

static unsigned lock_state(unsigned index)
{
    pthread_mutex_lock(&event_lock);
    unsigned state = locked[index];
    pthread_mutex_unlock(&event_lock);
    return state;
}

static int unregister_tuner(void *lib, unsigned index)
{
    unsigned (*unreg)(unsigned) = symbol(lib, "ADPTSE_UnRegisterApp");
    unsigned end = unreg(index);
    fprintf(stderr, "unregister %#x\n", end);
    return end != OK;
}

int tune(void *lib, FILE *out, struct request *req)
{
    unsigned index = req->tuner;
    if (register_tuner(lib, req)) return 1;
    unsigned state = 0, rc = 0;
    unsigned delay = req->live ? 25000 : 250000;
    for (unsigned i = 0; i < 5000000 / delay && !stopping; i++) {
        if (req->live && disconnected(out)) break;
        usleep(delay);
        state = lock_state(index);
        if (state) break;
    }
    fprintf(stderr, "lock callback %u\n", state);
    if (req->live) {
        /* No signal or a superseded request ends just this channel. */
        if (state && !stopping && !disconnected(out)) rc = capture(lib, out, req);
    } else if (req->stream.count) rc = !state || stopping || capture(lib, out, req);
    else
        fprintf(out, "{\"tuner\":%u,\"frequency_khz\":%u,\"locked\":%s}\n",
                index, req->khz, state ? "true" : "false");
    int end = unregister_tuner(lib, index);
    return rc || end;
}

/* Poll lock callbacks while the main loop continues draining another tuner.
 * Only this loop initiates vendor calls, so it never races a separate SDK
 * control thread. The registered request remains alive until stop. */
struct tuner_capture {
    void *lib;
    struct request req;
    struct timespec deadline;
    struct capture_state *capture;
    int failed;
};

int tuner_capture_begin(void *lib, struct request *req, struct tuner_capture **result)
{
    *result = NULL;
    if (req->tuner > 1 || stopping) return 1;
    struct tuner_capture *state = calloc(1, sizeof(*state));
    if (!state) return 1;
    state->lib = lib;
    state->req = *req;
    if (register_tuner(lib, &state->req)) {
        free(state);
        return 1;
    }
    clock_gettime(CLOCK_MONOTONIC, &state->deadline);
    state->deadline.tv_sec += 5;
    *result = state;
    return 0;
}

int tuner_capture_poll(struct tuner_capture *state)
{
    if (state->failed || stopping) return -1;
    if (state->capture) return 1;
    if (lock_state(state->req.tuner)) {
        fprintf(stderr, "lock callback 1\n");
        if (!capture_begin(state->lib, &state->req, &state->capture)) return 1;
        state->failed = 1;
        return -1;
    }
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    if (now.tv_sec > state->deadline.tv_sec ||
        (now.tv_sec == state->deadline.tv_sec && now.tv_nsec >= state->deadline.tv_nsec)) {
        fprintf(stderr, "lock callback 0\n");
        state->failed = 1;
        return -1;
    }
    return 0;
}

int tuner_capture_start(void *lib, struct request *req, struct tuner_capture **result)
{
    struct tuner_capture *state;
    *result = NULL;
    if (tuner_capture_begin(lib, req, &state)) return 1;
    int rc;
    while (!(rc = tuner_capture_poll(state))) usleep(10000);
    if (rc < 0) {
        tuner_capture_stop(state);
        return 1;
    }
    *result = state;
    return 0;
}

int tuner_capture_drain(struct tuner_capture *state, int (*consume)(void *, const uint8_t *, size_t), void *context)
{
    return state->capture ? capture_drain(state->capture, consume, context) : 1;
}

int tuner_capture_drain_budget(struct tuner_capture *state, int (*consume)(void *, const uint8_t *, size_t),
                               void *context, unsigned budget, unsigned *remaining)
{
    if (!state->capture) {
        if (remaining) *remaining = 0;
        return 1;
    }
    return capture_drain_budget(state->capture, consume, context, budget, remaining);
}

int tuner_capture_stop(struct tuner_capture *state)
{
    if (!state) return 0;
    int rc = capture_end(state->capture, NULL);
    rc |= unregister_tuner(state->lib, state->req.tuner);
    free(state);
    return rc;
}
