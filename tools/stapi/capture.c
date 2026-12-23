/* Consume the vendor shared ring and emit validated MPEG-TS packets. */
#include "bridge.h"
#include <errno.h>
#include <pthread.h>
#include <string.h>
#include <unistd.h>

struct ring {
    pthread_mutex_t mutex;
    unsigned ready;
    unsigned char slots[];
};
_Static_assert(sizeof(struct ring) == 28, "SH4 shared mutex ABI");

int capture(void *lib, FILE *out, struct request *req)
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
        handle[16] != (uintptr_t)ring->slots) {
        rc = 1;
        goto done;
    }
    rc = start(index, handle);
    fprintf(stderr, "start %#x\n", rc);
    if (rc != OK) goto done;
    for (unsigned i = 0; (!req->seconds || i < req->seconds * 100) && !stopping; i++) {
        usleep(10000);
        if (req->live && disconnected(out)) break;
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
                if (req->live && rc == OK && (errno == EPIPE || errno == ECONNRESET)) goto stop_capture;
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
stop_capture:
    if (stop(index, handle) != OK) rc = 1;
done:
    fprintf(stderr, "TS bytes %u, empty slots %u\n", total, empty);
    unsigned end = close_stream(index, handle);
    fprintf(stderr, "close %#x\n", end);
    return (!total && !req->live) || rc != OK || end != OK;
}
