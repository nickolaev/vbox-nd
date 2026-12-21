/* Synthetic SH4 peer for the adapter. No firmware or devices required. */
#include <assert.h>
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define OK 0xff0000u
extern unsigned stapp_main(void);
static unsigned (*notify)(unsigned, unsigned);
static uint32_t op[30];
static unsigned stage;
static struct {
    pthread_mutex_t mutex;
    uint32_t ready;
    unsigned char slots[256][1320];
} ring = {.mutex = PTHREAD_MUTEX_INITIALIZER};

const char *STFRONTEND_GetRevision(void) { return "test-fe"; }
const char *STPTI_GetRevision(void) { return "test-pti"; }
const char *STSDK_GetRevision(void) { return "test-sdk"; }
unsigned GetBoardType(void) { return 0x3452; }
unsigned GetBoardTunerNum(void) { return 2; }
unsigned STSDK_Init(unsigned mask) { assert(mask == 0x2cf); return 0; }
unsigned ADPTSE_SystemInit(void) { assert(!stapp_main()); return OK; }
unsigned ADPTSE_QueryNumBoards(unsigned *n) { *n = 2; return OK; }
unsigned ADPTSE_RegisterApp(unsigned i, void **callbacks, unsigned instance)
{
    assert(i == 1 && instance == 1 && stage == 0);
    notify = callbacks[6];
    stage = 1;
    return OK;
}
unsigned ADPTSE_SetTunerDVBC(unsigned i, unsigned *settings)
{
    double rate;
    memcpy(&rate, settings + 1, sizeof(rate));
    assert(i == 1 && settings[0] && settings[5] == 498000 && rate == 6900 && settings[6] == 6);
    notify(0, 3);
    notify(1, 3);
    return OK;
}
unsigned ADPTSE_OpenStream(unsigned i, unsigned *cfg, unsigned **handle)
{
    assert(stage == 1 && i == 1 && cfg[1] == (17u << 16) && cfg[13] == 2);
    assert(cfg[14] == 256 && cfg[15] == 1316 && cfg[17]);
    op[16] = (uintptr_t)ring.slots;
    op[17] = (uintptr_t)&ring;
    op[23] = sizeof(ring.slots[0]);
    op[24] = 256;
    *handle = op;
    stage = 2;
    return OK;
}
unsigned ADPTSE_StartCapture(unsigned i, void *h)
{
    assert(stage == 2 && i == 1 && h == op);
    /* A sparse filter can publish an empty slot before the next packet. */
    for (unsigned j = 0; j < 2; j++) {
        unsigned char *slot = ring.slots[j + 1];
        unsigned len = 188;
        memcpy(slot, &len, 4);
        slot[4] = j && getenv("BAD_SYNC") ? 0 : 0x47;
        slot[6] = j ? 17 : 0;
    }
    ring.ready = 3;
    stage = 3;
    return OK;
}
unsigned ADPTSE_StopCapture(unsigned i, void *h)
{
    assert(stage == 3 && i == 1 && h == op);
    assert(getenv("BAD_SYNC") || !ring.ready);
    stage = 2;
    return OK;
}
unsigned ADPTSE_CloseStream(unsigned i, void *h)
{
    assert(stage == 2 && i == 1 && h == op);
    stage = 1;
    return OK;
}
unsigned ADPTSE_UnRegisterApp(unsigned i)
{
    assert(stage == 1 && i == 1);
    stage = 0;
    return OK;
}
unsigned ADPTSE_SystemDeInit(void) { assert(!stage); return OK; }
