/* Exercise two independent capture handles against the synthetic SH4 SDK. */
#include "bridge.h"
#include <assert.h>
#include <dlfcn.h>
#include <stdlib.h>

volatile sig_atomic_t stopping;
unsigned stapp_main(void) { return 0; }
int disconnected(FILE *out) { (void)out; return 0; }

void *symbol(void *lib, const char *name)
{
    void *result = dlsym(lib, name);
    assert(result);
    return result;
}

struct received { unsigned pid, packets; };
static int consume(void *opaque, const uint8_t *packet, size_t length)
{
    struct received *received = opaque;
    assert(length == 188 && packet[0] == 0x47);
    assert(packet[2] == (received->packets ? received->pid : 0));
    ++received->packets;
    return 0;
}

static int reject(void *opaque, const uint8_t *packet, size_t length)
{
    unsigned *calls = opaque;
    assert(length == 188 && packet[0] == 0x47);
    ++*calls;
    return 1;
}

struct wrapped {
    struct received received;
    void (*append)(unsigned, unsigned);
    unsigned bytes;
};

static int refill(void *opaque, const uint8_t *packet, size_t length)
{
    struct wrapped *wrapped = opaque;
    /* After the first eight-slot batch, a producer can refill those slots.
     * The current drain must still stop at its original budget. */
    if (wrapped->received.packets == 8) wrapped->append(0, 8);
    assert(length == wrapped->bytes);
    for (unsigned off = 0; off < length; off += 188) {
        assert(packet[off] == 0x47);
        assert(packet[off + 2] == ((wrapped->received.packets || off) ? wrapped->received.pid : 0));
    }
    ++wrapped->received.packets;
    return 0;
}

int main(void)
{
    void *lib = dlopen("./libAdptseLib.so", RTLD_NOW | RTLD_GLOBAL);
    assert(lib);
    unsigned (*init)(void) = symbol(lib, "ADPTSE_SystemInit");
    unsigned (*term)(void) = symbol(lib, "ADPTSE_SystemDeInit");
    assert(init() == OK);
    struct request req[2] = {
        {.tuner = 0, .channel = 1, .khz = 498000, .symbol_rate = 6900, .modulation = 6,
         .live = 1, .stream = {.count = 2, .pids = {0, 17}, .buffers = 256, .bytes = 1316}},
        {.tuner = 1, .channel = 1, .khz = 514000, .symbol_rate = 6875, .modulation = 4,
         .live = 1, .stream = {.count = 2, .pids = {0, 33}, .buffers = 256, .bytes = 1316}}
    };
    struct tuner_capture *state[2];
    assert(!tuner_capture_begin(lib, &req[0], &state[0]));
    assert(!tuner_capture_begin(lib, &req[1], &state[1]));
    assert(tuner_capture_poll(state[0]) == 1);
    assert(tuner_capture_poll(state[1]) == 1);
    struct received received[2] = {{17, 0}, {33, 0}};
    /* Drain in reverse order to demonstrate that neither capture depends on
     * the other's handle, cursor or ready count. */
    unsigned remaining;
    assert(!tuner_capture_drain_budget(state[1], consume, &received[1], 0, &remaining));
    assert(remaining == 3 && received[1].packets == 0);
    assert(!tuner_capture_drain_budget(state[1], consume, &received[1], 1, &remaining));
    assert(remaining == 2 && received[1].packets == 0);
    assert(!tuner_capture_drain_budget(state[1], consume, &received[1], 1, &remaining));
    assert(remaining == 1 && received[1].packets == 1);
    assert(!tuner_capture_drain_budget(state[1], consume, &received[1], 1, &remaining));
    assert(remaining == 0 && received[1].packets == 2);
    assert(!tuner_capture_drain(state[0], consume, &received[0]));
    assert(received[0].packets == 2 && received[1].packets == 2);
    assert(!tuner_capture_stop(state[0]));
    assert(!tuner_capture_stop(state[1]));

    /* A pending lock can be cancelled without opening a stream. */
    struct request pending = req[0];
    pending.khz = 506000;
    assert(!setenv("MOCK_STALE_LOCK", "1", 1));
    for (unsigned i = 0; i < 2; i++) {
        assert(!tuner_capture_begin(lib, &pending, &state[0]));
        assert(tuner_capture_poll(state[0]) == 0);
        assert(!tuner_capture_stop(state[0]));
    }
    assert(!unsetenv("MOCK_STALE_LOCK"));

    unsigned (*ready_count)(unsigned) = symbol(lib, "MockReady");
    unsigned (*completed)(unsigned) = symbol(lib, "MockCompleted");
    unsigned (*platform_stops)(unsigned) = symbol(lib, "MockPlatformStops");
    void (*reserve)(unsigned) = symbol(lib, "MockReserve");
    int december = dlsym(lib, "ADPTSE_StopCaptureULEStream") != NULL;

    /* Cancellation with an occupied ring and one outstanding producer
     * reservation. Older StopCapture clears active before CloseStream
     * submits the platform stop. December submits before clearing active. */
    assert(!tuner_capture_start(lib, &req[0], &state[0]));
    assert(!tuner_capture_start(lib, &req[1], &state[1]));
    assert(ready_count(0) == 3 && ready_count(1) == 3);
    reserve(0);
    assert(!tuner_capture_stop(state[0]));
    assert(completed(0) == 1 && platform_stops(0) == 1);
    assert(ready_count(0) == (december ? 4u : 3u));
    assert(completed(1) == 0 && platform_stops(1) == 0 && ready_count(1) == 3);
    assert(!tuner_capture_stop(state[1]));

    /* Every slot in a ready snapshot is released even on consumer failure. */
    assert(!tuner_capture_start(lib, &req[0], &state[0]));
    unsigned calls = 0;
    assert(tuner_capture_drain(state[0], reject, &calls));
    assert(calls == 1 && ready_count(0) == 0);
    assert(!tuner_capture_stop(state[0]));

    /* A rejected consumer still releases its bounded slice. The unread
     * portion remains queued and can be consumed before stopping. */
    assert(!tuner_capture_start(lib, &req[0], &state[0]));
    calls = 0;
    assert(tuner_capture_drain_budget(state[0], reject, &calls, 2, &remaining));
    assert(calls == 1 && remaining == 1);
    struct received tail = {17, 1};
    assert(!tuner_capture_drain_budget(state[0], consume, &tail, 1, &remaining));
    assert(tail.packets == 2 && remaining == 0);
    assert(!tuner_capture_stop(state[0]));

    for (unsigned bytes = 1316; bytes <= 2632; bytes *= 2) {
        for (unsigned slots = 512; slots <= 1024; slots *= 2) {
            req[0].stream.buffers = slots;
            req[0].stream.bytes = bytes;
            assert(!tuner_capture_start(lib, &req[0], &state[0]));
            struct wrapped wrapped = {{17, 0}, symbol(lib, "MockAppend"), bytes};
            assert(!tuner_capture_drain_budget(state[0], refill, &wrapped, 16, &remaining));
            assert(wrapped.received.packets == 16 && remaining == slots - 8);
            assert(!tuner_capture_drain(state[0], refill, &wrapped));
            assert(wrapped.received.packets == slots + 8);
            assert(!tuner_capture_stop(state[0]));
        }
    }
    /* Reject a large slot corrupted at its final packet, after the clean
     * first slot, and release the entire snapshot on failure as before. */
    req[0].stream.buffers = 512;
    req[0].stream.bytes = 2632;
    assert(!tuner_capture_start(lib, &req[0], &state[0]));
    void (*corrupt)(unsigned, unsigned) = symbol(lib, "MockCorrupt");
    corrupt(0, 1);
    struct wrapped checked = {{17, 0}, symbol(lib, "MockAppend"), 2632};
    assert(tuner_capture_drain(state[0], refill, &checked));
    assert(checked.received.packets == 1);
    assert(!tuner_capture_stop(state[0]));
    /* A full ring is still a valid cancellation state. */
    assert(!tuner_capture_start(lib, &req[0], &state[0]));
    assert(ready_count(0) == 512);
    assert(!tuner_capture_stop(state[0]));
    assert(platform_stops(0) == 1);
    assert(term() == OK);
    assert(!dlclose(lib));
}
