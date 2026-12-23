/* Synthetic SH4 peer for the adapter. No firmware or devices required. */
#include <assert.h>
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define OK 0xff0000u
#define FAILED 0xc200000cu
#define INACTIVE 0xc1000503u

/* A separately linked mock identifies the December ABI by its added symbol. */
#ifdef VJ26620
unsigned ADPTSE_StopCaptureULEStream(void) { return OK; }
#define HANDLE_WORDS 38
#else
#define HANDLE_WORDS 30
#endif
extern unsigned stapp_main(void);
static unsigned (*notify)(unsigned, unsigned);
static uint32_t op[2][HANDLE_WORDS];
static unsigned stage[2], pid[2], buffered_fixture[2];
static unsigned write_pos[2];
static unsigned reservations[2], completed[2], platform_stops[2];
static struct {
    pthread_mutex_t mutex;
    uint32_t ready;
#ifdef VJ26620
    uint32_t extra[2];
#endif
    unsigned char slots[1024 * 2636];
} ring[2] = {{.mutex = PTHREAD_MUTEX_INITIALIZER}, {.mutex = PTHREAD_MUTEX_INITIALIZER}};

static unsigned char *slot_at(unsigned tuner, unsigned index)
{
    assert(index < op[tuner][24]);
    return ring[tuner].slots + index * op[tuner][23];
}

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
    assert(i <= 1 && instance == 1 && stage[i] == 0);
    notify = callbacks[6];
    stage[i] = 1;
    if (getenv("MOCK_STALE_LOCK")) notify(i, 3);
    return OK;
}
unsigned ADPTSE_SetTunerDVBC(unsigned i, unsigned *settings)
{
    double rate;
    memcpy(&rate, settings + 1, sizeof(rate));
    assert(i <= 1 && stage[i] == 1 && settings[0]);
    buffered_fixture[i] = settings[5] == 602000 || settings[5] == 610000;
    if (buffered_fixture[i]) {
        assert(settings[5] == 602000 + i * 8000 && rate == 6900 && settings[6] == 6);
    } else if (settings[5] == 514000) {
        assert(rate == 6875 && settings[6] == 4);
        pid[i] = 33;
    } else {
        assert(rate == 6900 && settings[6] == 6);
        /* No callback on an empty multiplex. Never reuse the previous lock. */
        if (!i && settings[5] == 506000) {
            pid[i] = 0;
            return OK;
        }
        assert(settings[5] == 498000);
        pid[i] = 17;
    }
    notify(i, 3);
    return OK;
}
unsigned ADPTSE_OpenStream(unsigned i, unsigned *cfg, unsigned **handle)
{
    assert(i <= 1 && stage[i] == 1);
    if (buffered_fixture[i]) {
        unsigned offset = i * 10;
        assert(cfg[13] == 9);
        uint16_t pids[24];
        memcpy(pids, cfg + 1, sizeof pids);
        assert(pids[0] == 0);
        for (unsigned j = 0; j < 4; ++j) {
            assert(pids[1 + j * 2] == 100 + offset + j);
            assert(pids[2 + j * 2] == 200 + offset + j);
        }
    } else {
        assert(pid[i] && cfg[1] == (pid[i] << 16) && cfg[13] == 2);
    }
    assert((cfg[14] == 256 || cfg[14] == 512 || cfg[14] == 1024) &&
           (cfg[15] == 1316 || cfg[15] == 2632) && cfg[17]);
#ifdef VJ26620
    for (unsigned j = 18; j < 26; j++) assert(cfg[j] == 0);
    ring[i].extra[0] = 0x11223344;
    ring[i].extra[1] = 0x55667788;
    assert((uintptr_t)ring[i].slots - (uintptr_t)&ring[i] == 36);
#else
    assert((uintptr_t)ring[i].slots - (uintptr_t)&ring[i] == 28);
#endif
    ring[i].ready = 0;
    reservations[i] = completed[i] = platform_stops[i] = 0;
    op[i][16] = (uintptr_t)ring[i].slots;
    op[i][17] = (uintptr_t)&ring[i];
    op[i][23] = cfg[15] + 4;
    op[i][24] = cfg[14];
    *handle = op[i];
    stage[i] = 2;
    return OK;
}
/* A finite, self-contained TS fixture with four programmes per tuner. Each
 * has its own PMT, PCR and complete random-access PES. This keeps the legacy
 * sparse-ring fixture independent of the buffered protocol test. */
static void publish_packet(unsigned tuner, unsigned pid, unsigned cc,
                           const uint8_t *payload, unsigned length, int pcr)
{
    assert(length <= 182);
    unsigned char *slot = slot_at(tuner, ring[tuner].ready++);
    unsigned packet_length = 188;
    memcpy(slot, &packet_length, 4);
    uint8_t *packet = slot + 4;
    memset(packet, 0xff, 188);
    packet[0] = 0x47;
    packet[1] = (pid >> 8) | (pcr ? 0 : 0x40);
    packet[2] = pid;
    packet[3] = (pcr ? 0x20 : 0x30) | cc;
    packet[4] = 183 - length;
    packet[5] = pcr ? 0x10 : 0;
    if (pcr) memset(packet + 6, 0, 6);
    else memcpy(packet + 188 - length, payload, length);
}

static void publish_pmt(unsigned tuner, unsigned sid, unsigned pmt, unsigned video, unsigned codec)
{
    uint8_t section[] = {0, 2, 0xb0, 18, sid >> 8, sid, 0xc1, 0, 0,
                         0xe0 | (video >> 8), video, 0xf0, 0, codec,
                         0xe0 | (video >> 8), video, 0xf0, 0, 0, 0, 0, 0};
    uint32_t crc = UINT32_MAX;
    for (unsigned j = 1; j < sizeof section - 4; ++j) {
        crc ^= (uint32_t)section[j] << 24;
        for (unsigned bit = 0; bit < 8; ++bit)
            crc = (crc << 1) ^ ((crc & 0x80000000u) ? 0x04c11db7u : 0);
    }
    for (unsigned j = 0; j < 4; ++j) section[sizeof section - 4 + j] = crc >> (24 - 8 * j);
    publish_packet(tuner, pmt, 0, section, sizeof section, 0);
}

static void publish_mux(unsigned tuner)
{
    static const uint8_t pat[] = {0};
    static const uint8_t mpeg[] = {0,0,1,0xe0,0,0,0x80,0,0,
                                  0,0,1,0xb3,'s','e','q',0,0,1,0,0,0x08};
    static const uint8_t h264[] = {0,0,1,0xe0,0,0,0x80,0,0,
                                  0,0,1,0x67,'s',0,0,1,0x68,'p',0,0,1,0x65,'k'};
    static const uint8_t next[] = {0,0,1,0xe0,0,0,0x80,0,0,0,0,1,0x41,'n'};
    ring[tuner].ready = 0;
    publish_packet(tuner, 0, 0, pat, sizeof pat, 0);
    for (unsigned j = 0; j < 4; ++j) {
        unsigned sid = 10 + tuner * 10 + j;
        unsigned pmt = 100 + tuner * 10 + j, video = pmt + 100;
        publish_pmt(tuner, sid, pmt, video, j ? 27 : 2);
        publish_packet(tuner, video, 0, NULL, 0, 1);
        publish_packet(tuner, video, 0, j ? h264 : mpeg, j ? sizeof h264 : sizeof mpeg, 0);
        publish_packet(tuner, video, 1, next, sizeof next, 0);
    }
}

unsigned ADPTSE_StartCapture(unsigned i, void *h)
{
    assert(i <= 1 && stage[i] == 2 && h == op[i]);
    if (getenv("MOCK_START_INACTIVE")) return FAILED;
    stage[i] = 3;
    if (getenv("MOCK_START_FAIL")) return FAILED;
    memset(ring[i].slots, 0, sizeof(ring[i].slots));
    if (buffered_fixture[i]) {
        publish_mux(i);
        stage[i] = 3;
        return OK;
    }
    if (op[i][24] > 256) {
        /* Fill the larger ring, keeping the old sparse fixture for 256. */
        for (unsigned j = 0; j < op[i][24]; j++) {
            unsigned char *slot = slot_at(i, j);
            unsigned len = op[i][23] - 4;
            memcpy(slot, &len, 4);
            for (unsigned off = 0; off < len; off += 188) {
                slot[4 + off] = 0x47;
                slot[6 + off] = (j || off) ? pid[i] : 0;
            }
        }
        ring[i].ready = op[i][24];
        write_pos[i] = 0;
        stage[i] = 3;
        return OK;
    }
    /* A sparse filter can publish an empty slot before the next packet. */
    for (unsigned j = 0; j < 2; j++) {
        unsigned char *slot = slot_at(i, j + 1);
        unsigned len = 188;
        memcpy(slot, &len, 4);
        slot[4] = j && getenv("BAD_SYNC") ? 0 : 0x47;
        slot[6] = j ? pid[i] : 0;
    }
    ring[i].ready = 3;
    stage[i] = 3;
    return OK;
}
/* Simulate new vendor arrivals reusing slots released during a partial drain.
 * The bridge's consumer runs this callback at a deterministic batch boundary. */
void MockAppend(unsigned i, unsigned count)
{
    assert(i <= 1 && stage[i] == 3 && op[i][24] > 256);
    pthread_mutex_lock(&ring[i].mutex);
    assert(count <= op[i][24] - ring[i].ready);
    for (unsigned j = 0; j < count; j++) {
        unsigned char *slot = slot_at(i, write_pos[i]);
        unsigned len = op[i][23] - 4;
        memcpy(slot, &len, 4);
        for (unsigned off = 0; off < len; off += 188) {
            slot[4 + off] = 0x47;
            slot[6 + off] = pid[i];
        }
        if (++write_pos[i] == op[i][24]) write_pos[i] = 0;
    }
    ring[i].ready += count;
    pthread_mutex_unlock(&ring[i].mutex);
}
/* Corrupt the last TS packet of the specified slot to ensure validation
 * covers the complete larger payload before invoking the consumer. */
void MockCorrupt(unsigned i, unsigned index)
{
    assert(i <= 1 && stage[i] == 3 && op[i][24] > 256);
    slot_at(i, index)[op[i][23] - 188] = 0;
}
/* Reserve one producer buffer, then complete it at the mock platform stop.
 * This is deterministic and independent of the ready queue. The earlier
 * firmware clears its publication flag before submitting platform stop. */
void MockReserve(unsigned i)
{
    assert(i <= 1 && stage[i] == 3 && !reservations[i]);
    assert(ring[i].ready < op[i][24]);
    reservations[i] = 1;
}
unsigned MockReady(unsigned i) { return ring[i].ready; }
unsigned MockCompleted(unsigned i) { return completed[i]; }
unsigned MockPlatformStops(unsigned i) { return platform_stops[i]; }

static void platform_stop(unsigned i)
{
    assert(!platform_stops[i]);
    ++platform_stops[i];
    pthread_mutex_lock(&ring[i].mutex);
    if (reservations[i]) {
        assert(ring[i].ready < op[i][24]);
        if (stage[i] == 3) ++ring[i].ready;
        reservations[i] = 0;
        ++completed[i];
    }
    pthread_mutex_unlock(&ring[i].mutex);
}

unsigned ADPTSE_StopCapture(unsigned i, void *h)
{
    assert(i <= 1 && h == op[i]);
    if (stage[i] == 2) {
        assert(getenv("MOCK_START_INACTIVE"));
        return INACTIVE;
    }
    assert(stage[i] == 3);
    if (getenv("MOCK_STOP_FAIL")) return FAILED;
#ifdef VJ26620
    platform_stop(i);
#endif
    stage[i] = 2;
    return OK;
}
unsigned ADPTSE_CloseStream(unsigned i, void *h)
{
    assert(i <= 1 && h == op[i]);
#ifdef VJ26620
    assert(stage[i] == 2);
    assert(platform_stops[i] == 1 || getenv("MOCK_START_INACTIVE"));
#else
    assert(stage[i] == 2 || (stage[i] == 3 && getenv("MOCK_STOP_FAIL")));
    platform_stop(i);
#endif
    assert(!reservations[i]);
    if (getenv("MOCK_CLOSE_FAIL")) return FAILED;
    stage[i] = 1;
    return OK;
}
unsigned ADPTSE_UnRegisterApp(unsigned i)
{
    assert(i <= 1 && stage[i] == 1);
    if (getenv("MOCK_STALE_LOCK")) notify(i, 3);
    stage[i] = 0;
    return OK;
}
unsigned ADPTSE_SystemDeInit(void)
{
    for (unsigned i = 0; i < 2; i++) {
        if (stage[i] == 3) {
#ifdef VJ26620
            assert(getenv("MOCK_STOP_FAIL") && !platform_stops[i]);
#else
            assert(0);
#endif
        } else if (stage[i] == 2) {
            assert(getenv("MOCK_CLOSE_FAIL"));
            assert(platform_stops[i] == 1);
        } else {
            assert(stage[i] == 0);
        }
        stage[i] = 0;
    }
    return OK;
}
