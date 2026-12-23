/* Internal adapter API and VJ.2.66 stream configuration layout. */
#ifndef VBOX_BRIDGE_H
#define VBOX_BRIDGE_H

#include <signal.h>
#include <stdint.h>
#include <stdio.h>

#define OK 0x00ff0000u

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
int disconnected(FILE *out);
int tune(void *lib, FILE *out, struct request *req);
int capture(void *lib, FILE *out, struct request *req);
#pragma GCC visibility pop

#endif
