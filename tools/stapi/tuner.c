/* DVB-C registration, tuning and asynchronous lock notification. */
#include "bridge.h"
#include <pthread.h>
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

int tune(void *lib, FILE *out, struct request *req)
{
    unsigned index = req->tuner;
    req->stream.callback = ignore_event;
    static void *callbacks[8] = {
        ignore_event, ignore_event, ignore_event, ignore_event,
        ignore_event, ignore_event, lock_event, ignore_event
    };
    unsigned (*reg)(unsigned, void *, unsigned) = symbol(lib, "ADPTSE_RegisterApp");
    unsigned (*unreg)(unsigned) = symbol(lib, "ADPTSE_UnRegisterApp");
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
    unsigned state = 0;
    if (rc == OK) {
        unsigned delay = req->live ? 25000 : 250000;
        for (unsigned i = 0; i < 5000000 / delay && !stopping; i++) {
            if (req->live && disconnected(out)) break;
            usleep(delay);
            pthread_mutex_lock(&event_lock);
            state = locked[index];
            pthread_mutex_unlock(&event_lock);
            if (state) break;
        }
        fprintf(stderr, "lock callback %u\n", state);
        rc = 0;
        if (req->live) {
            /* No signal or a superseded request ends just this channel. */
            if (state && !stopping && !disconnected(out)) rc = capture(lib, out, req);
        } else if (req->stream.count) rc = !state || stopping || capture(lib, out, req);
        else
            fprintf(out, "{\"tuner\":%u,\"frequency_khz\":%u,\"locked\":%s}\n",
                    index, settings[5], state ? "true" : "false");
    }
    unsigned end = unreg(index);
    fprintf(stderr, "unregister %#x\n", end);
    return rc || end != OK;
}
