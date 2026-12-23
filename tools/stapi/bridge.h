/* Internal adapter API and common VJ.2.66/.20 stream configuration prefix. */
#ifndef VBOX_BRIDGE_H
#define VBOX_BRIDGE_H

#include <signal.h>
#include <stdint.h>
#include <stdio.h>

#define OK 0x00ff0000u
/* A vendor stream may remain open. End the SDK session instead of reusing it. */
#define CAPTURE_CLEANUP_FAILED 2

struct stream_config {
    uint32_t flags;
    uint16_t pids[24];
    uint32_t count, buffers, bytes, cookie;
    unsigned (*callback)(void);
};
_Static_assert(sizeof(struct stream_config) == 72, "SH4 stream ABI");

struct request {
    unsigned tuner, channel, khz, seconds, symbol_rate, modulation;
    int live;
    struct stream_config stream;
};

/* -rdynamic is for the vendor callbacks only. Keep internal names private. */
#pragma GCC visibility push(hidden)
extern volatile sig_atomic_t stopping;
void *symbol(void *lib, const char *name);
int run_sdk(FILE *out, struct request *req, int probe);
int live(void *lib);
int buffered(void *lib);
int disconnected(FILE *out);
int tune(void *lib, FILE *out, struct request *req);
int capture(void *lib, FILE *out, struct request *req);
struct capture_state;
int capture_begin(void *lib, struct request *req, struct capture_state **result);
int capture_drain(struct capture_state *state, int (*consume)(void *, const uint8_t *, size_t), void *context);
/* Drain at most budget slots from the initial snapshot, releasing completed
 * batches. remaining reports the latest ready count under the ring mutex. */
int capture_drain_budget(struct capture_state *state, int (*consume)(void *, const uint8_t *, size_t),
                         void *context, unsigned budget, unsigned *remaining);
int capture_end(struct capture_state *state, uint64_t *total);
struct tuner_capture;
int tuner_capture_begin(void *lib, struct request *req, struct tuner_capture **result);
int tuner_capture_poll(struct tuner_capture *state);
int tuner_capture_start(void *lib, struct request *req, struct tuner_capture **result);
int tuner_capture_drain(struct tuner_capture *state, int (*consume)(void *, const uint8_t *, size_t), void *context);
int tuner_capture_drain_budget(struct tuner_capture *state, int (*consume)(void *, const uint8_t *, size_t),
                               void *context, unsigned budget, unsigned *remaining);
int tuner_capture_stop(struct tuner_capture *state);
#pragma GCC visibility pop

#endif
