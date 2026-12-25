/* Single-threaded programme demultiplexing and bounded transport history. */
#include "ts_cache.h"

#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define HISTORY_PACKETS (8 * 1024 * 1024 / TS_SIZE)
#define PMT_PACKETS 6
#define MAX_AGE_MS 3500
#define AUDIO_KEY_AGE_MS 2000
#define ACCESS_POINTS 16
#define AUDIO_SNAPSHOT_PACKETS 24576

struct access_point {
    uint64_t packet, time;
    size_t length;
    uint8_t prefix[TS_PREFIX_SIZE];
};

struct ts_cache {
    struct ts_program program;
    uint8_t *history;
    uint64_t oldest, next, received;
    uint64_t invalid_packets, continuity_gaps, keyframes, overwritten_packets, overrun_reads;
    size_t peak_queued;
    unsigned write_pos;
    uint8_t selected[8192], continuity[8192], seen[8192];
    uint8_t pat[TS_SIZE], pat_cc;
    uint8_t pmt[PMT_PACKETS * TS_SIZE], pending_pmt[PMT_PACKETS * TS_SIZE];
    uint8_t section[1024];
    unsigned pmt_count, pending_count, section_length, section_size;
    uint32_t pmt_crc;
    uint8_t pcr[6];
    uint64_t pcr_time;
    int have_pcr;
    struct access_point candidate, latest, access[ACCESS_POINTS];
    unsigned access_next, access_count;
    int scanning, sequence, sps, pps, picture_bytes, key;
    uint32_t start_code;
};

static uint64_t milliseconds(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

static uint32_t crc32(const uint8_t *bytes, size_t length)
{
    uint32_t crc = UINT32_MAX;
    for (size_t i = 0; i < length; ++i) {
        crc ^= (uint32_t)bytes[i] << 24;
        for (unsigned j = 0; j < 8; ++j)
            crc = (crc << 1) ^ ((crc & 0x80000000u) ? 0x04c11db7u : 0);
    }
    return crc;
}

static void make_pat(struct ts_cache *c)
{
    uint8_t *p = c->pat;
    memset(p, 0xff, TS_SIZE);
    const uint8_t head[] = {0x47, 0x40, 0, 0x10, 0, 0, 0xb0, 13,
                            0, 1, 0xc1, 0, 0};
    memcpy(p, head, sizeof head);
    p[13] = c->program.sid >> 8;
    p[14] = c->program.sid;
    p[15] = 0xe0 | (c->program.pmt_pid >> 8);
    p[16] = c->program.pmt_pid;
    uint32_t crc = crc32(p + 5, 12);
    for (unsigned i = 0; i < 4; ++i) p[17 + i] = crc >> (24 - 8 * i);
}

struct ts_cache *ts_cache_create(const struct ts_program *program)
{
    if (!program || !program->sid || program->sid > 65535 ||
        !program->pmt_pid || program->pmt_pid > 8190 ||
        !program->video_pid || program->video_pid > 8190 ||
        !program->pcr_pid || program->pcr_pid > 8190 ||
        !program->count || program->count > 24 ||
        (program->video_type != 2 && program->video_type != 27)) return NULL;
    struct ts_cache *c = calloc(1, sizeof *c);
    if (!c) return NULL;
    c->program = *program;
    for (unsigned i = 0; i < program->count; ++i) {
        unsigned pid = program->pids[i];
        if (pid > 8190 || c->selected[pid]) goto fail;
        c->selected[pid] = 1;
    }
    if (!c->selected[0] || !c->selected[program->pmt_pid] ||
        !c->selected[program->video_pid] || !c->selected[program->pcr_pid]) goto fail;
    c->history = malloc(HISTORY_PACKETS * TS_SIZE);
    if (!c->history) goto fail;
    make_pat(c);
    return c;
fail:
    free(c);
    return NULL;
}

void ts_cache_destroy(struct ts_cache *c)
{
    if (!c) return;
    fprintf(stderr, "cache sid %" PRIu32 " invalid %" PRIu64 " gaps %" PRIu64
            " keyframes %" PRIu64 " overwritten %" PRIu64 " overruns %" PRIu64
            " peak queued packets %zu\n",
            c->program.sid, c->invalid_packets, c->continuity_gaps,
            c->keyframes, c->overwritten_packets, c->overrun_reads, c->peak_queued);
    free(c->history);
    free(c);
}

static void reset_candidate(struct ts_cache *c)
{
    c->scanning = c->key = c->sequence = c->sps = c->pps = c->picture_bytes = 0;
    c->start_code = UINT32_MAX;
    c->candidate.length = 0;
}

static void advance(struct ts_cache *c)
{
    ++c->next;
    if (++c->write_pos == HISTORY_PACKETS) c->write_pos = 0;
    if (c->next - c->oldest > HISTORY_PACKETS) {
        ++c->oldest;
        ++c->overwritten_packets;
    }
}

static void gap(struct ts_cache *c)
{
    /* A gap invalidates the next join, not an already playing decoder.
     * Preserve the original CC discontinuity for active readers so they
     * can recover on the next broadcast access point. */
    c->latest.length = 0;
    c->access_count = 0;
    reset_candidate(c);
    c->have_pcr = 0;
    c->pending_count = c->pmt_count = 0;
    memset(c->seen, 0, sizeof c->seen);
}

/* Validate the section's descriptor/elementary stream boundaries and
 * advertised video/PCR against the configured programme. */
static int valid_pmt(const struct ts_cache *c)
{
    const uint8_t *s = c->section;
    unsigned end = c->section_size - 4;
    if (s[0] != 2 || !(s[1] & 0x80) || !(s[5] & 1) ||
        (((unsigned)s[3] << 8) | s[4]) != c->program.sid ||
        (((unsigned)(s[8] & 31) << 8) | s[9]) != c->program.pcr_pid ||
        s[6] || s[7]) return 0;
    unsigned pos = 12 + (((unsigned)s[10] & 15) << 8) + s[11];
    int video = 0;
    while (pos < end) {
        if (end - pos < 5) return 0;
        unsigned pid = ((unsigned)(s[pos + 1] & 31) << 8) | s[pos + 2];
        if (pid == c->program.video_pid && s[pos] == c->program.video_type) video = 1;
        pos += 5 + (((unsigned)s[pos + 3] & 15) << 8) + s[pos + 4];
    }
    return pos == end && video && crc32(s, c->section_size) == 0;
}

/* Retain a CRC-checked complete PMT section, including its original packets. */
static void pmt(struct ts_cache *c, const uint8_t *packet,
                const uint8_t *payload, size_t length, int start)
{
    if (start) {
        c->pending_count = c->section_length = c->section_size = 0;
        if (!length || payload[0] >= length - 1) return;
        length -= payload[0] + 1;
        payload += payload[0] + 1;
    } else if (!c->pending_count) return;
    if (c->pending_count == PMT_PACKETS) {
        c->pending_count = 0;
        return;
    }
    memcpy(c->pending_pmt + c->pending_count++ * TS_SIZE, packet, TS_SIZE);
    while (length && c->section_length < sizeof c->section) {
        c->section[c->section_length++] = *payload++;
        --length;
        if (c->section_length == 3) {
            c->section_size = 3 + ((c->section[1] & 15) << 8) + c->section[2];
            if (c->section_size < 16 || c->section_size > sizeof c->section) {
                c->pending_count = 0;
                return;
            }
        }
        if (c->section_size && c->section_length == c->section_size) {
            uint8_t *s = c->section;
            if (valid_pmt(c)) {
                unsigned end = c->section_size - 4;
                uint32_t crc = ((uint32_t)s[end] << 24) |
                    ((uint32_t)s[end + 1] << 16) | ((uint32_t)s[end + 2] << 8) | s[end + 3];
                if (c->pmt_count && c->pmt_crc != crc) {
                    c->latest.length = 0;
                    c->access_count = 0;
                    reset_candidate(c);
                }
                c->pmt_crc = crc;
                c->pmt_count = c->pending_count;
                memcpy(c->pmt, c->pending_pmt, c->pmt_count * TS_SIZE);
            }
            break;
        }
    }
    if (c->section_size && (c->section_length >= c->section_size ||
                            c->section_size > sizeof c->section))
        c->pending_count = 0;
}

static void candidate(struct ts_cache *c, const uint8_t *packet, uint64_t now)
{
    struct access_point *a = &c->candidate;
    if (!c->pmt_count || !c->have_pcr || now - c->pcr_time > 1000) return;
    a->packet = c->next;
    a->time = now;
    a->length = (2 + c->pmt_count) * TS_SIZE;
    memcpy(a->prefix, c->pat, TS_SIZE);
    a->prefix[3] = 0x10 | ((c->pat_cc - 1) & 15);
    memcpy(a->prefix + TS_SIZE, c->pmt, c->pmt_count * TS_SIZE);
    uint8_t *p = a->prefix + (1 + c->pmt_count) * TS_SIZE;
    unsigned pid = c->program.pcr_pid;
    memset(p, 0xff, TS_SIZE);
    p[0] = 0x47;
    p[1] = pid >> 8;
    p[2] = pid;
    p[3] = 0x20 | (pid == c->program.video_pid ? (packet[3] - 1) & 15 : c->continuity[pid]);
    p[4] = 183;
    p[5] = 0x90; /* discontinuity and PCR, adaptation only */
    memcpy(p + 6, c->pcr, 6);
}

/* MPEG-2 sequence + I picture, or H.264 SPS + PPS + IDR. Never use a
 * mere SPS as an access point. The start code can span TS boundaries. */
static void scan_video(struct ts_cache *c, const uint8_t *p, size_t n)
{
    while (n-- && c->scanning && !c->key) {
        unsigned b = *p++;
        if (c->picture_bytes && --c->picture_bytes == 0) {
            if (((b >> 3) & 7) == 1 && c->sequence) c->key = 1;
            else c->scanning = 0;
        }
        c->start_code = (c->start_code << 8) | b;
        if ((c->start_code >> 8) != 1) continue;
        if (c->program.video_type == 2) {
            if (b == 0xb3) c->sequence = 1;
            else if (b == 0) c->picture_bytes = 2;
        } else {
            unsigned type = b & 31;
            if (type == 7) c->sps = 1;
            else if (type == 8) c->pps = 1;
            else if (type == 5 && c->sps && c->pps) c->key = 1;
            else if (type >= 1 && type <= 5 && !c->key) c->scanning = 0;
        }
    }
}

void ts_cache_push_at(struct ts_cache *c, const uint8_t packet[TS_SIZE], uint64_t now)
{
    if (packet[0] != 0x47) {
        ++c->invalid_packets;
        gap(c);
        return;
    }
    unsigned pid = ((packet[1] & 31) << 8) | packet[2];
    if (!c->selected[pid]) return;
    unsigned control = (packet[3] >> 4) & 3;
    unsigned offset = control == 1 ? 4 : 5 + packet[4];
    int payload = control & 1, start = packet[1] & 64;
    if (!control || offset > TS_SIZE || (packet[1] & 0x80) || (packet[3] & 0xc0)) {
        ++c->invalid_packets;
        gap(c);
        return;
    }
    unsigned cc = packet[3] & 15;
    int discontinuity = (control & 2) && packet[4] && (packet[5] & 0x80);
    if (pid && pid != 17 && (discontinuity ||
        (payload && c->seen[pid] && cc != ((c->continuity[pid] + 1) & 15)))) {
        ++c->continuity_gaps;
        gap(c);
    }
    if (payload) {
        c->continuity[pid] = cc;
        c->seen[pid] = 1;
    }
    c->received = now;
    uint8_t *target = c->history + c->write_pos * TS_SIZE;
    if (!pid) {
        if (!start || !payload) return;
        memcpy(target, c->pat, TS_SIZE);
        target[3] = 0x10 | c->pat_cc;
        c->pat_cc = (c->pat_cc + 1) & 15;
    } else {
        memcpy(target, packet, TS_SIZE);
        if (pid == c->program.pmt_pid && payload)
            pmt(c, packet, packet + offset, TS_SIZE - offset, start);
        if (pid == c->program.video_pid && payload) {
            const uint8_t *p = packet + offset;
            size_t n = TS_SIZE - offset;
            if (start) {
                if (c->key && c->candidate.length) {
                    c->latest = c->candidate;
                    c->access[c->access_next] = c->latest;
                    c->access_next = (c->access_next + 1) % ACCESS_POINTS;
                    if (c->access_count < ACCESS_POINTS) ++c->access_count;
                    ++c->keyframes;
                    if (c->latest.packet >= c->oldest &&
                        c->next - c->latest.packet < HISTORY_PACKETS) {
                        unsigned distance = (unsigned)(c->next - c->latest.packet);
                        unsigned pos = c->write_pos + HISTORY_PACKETS - distance;
                        if (pos >= HISTORY_PACKETS) pos -= HISTORY_PACKETS;
                        uint8_t *first = c->history + pos * TS_SIZE;
                        if ((first[3] & 0x20) && first[4]) first[5] |= 0x40;
                    }
                }
                /* Encoders may place SPS/PPS (or the sequence header) in a
                 * preceding PES. Carry a short, still undecoded candidate. */
                int continuing = c->scanning && !c->key &&
                    (c->sequence || c->sps) && now - c->candidate.time <= 400;
                if (!continuing) reset_candidate(c);
                if (n >= 9 && !p[0] && !p[1] && p[2] == 1 &&
                    (p[3] & 0xf0) == 0xe0 && 9u + p[8] <= n) {
                    if (!continuing) {
                        candidate(c, packet, now);
                        c->scanning = c->candidate.length != 0;
                    }
                    n -= 9 + p[8];
                    p += 9 + p[8];
                } else reset_candidate(c);
            }
            scan_video(c, p, n);
        }
        if (pid == c->program.pcr_pid && (control & 2) &&
            packet[4] >= 7 && (packet[5] & 0x10)) {
            memcpy(c->pcr, packet + 6, 6);
            c->pcr_time = now;
            c->have_pcr = 1;
        }
    }
    advance(c);
}

void ts_cache_push(struct ts_cache *c, const uint8_t packet[TS_SIZE])
{
    ts_cache_push_at(c, packet, milliseconds());
}

int ts_cache_begin(struct ts_cache *c, uint64_t *cursor,
                   uint8_t prefix[TS_PREFIX_SIZE], size_t *prefix_len)
{
    uint64_t now = milliseconds();
    if (!c || !c->latest.length || c->latest.packet < c->oldest ||
        now - c->latest.time > MAX_AGE_MS || now - c->received > 1000) return 0;
    *cursor = c->latest.packet;
    *prefix_len = c->latest.length;
    memcpy(prefix, c->latest.prefix, c->latest.length);
    return 1;
}

size_t ts_cache_queued(struct ts_cache *c, uint64_t cursor)
{
    if (cursor < c->oldest) return SIZE_MAX;
    size_t count = cursor > c->next ? 0 : (size_t)(c->next - cursor);
    if (count > c->peak_queued) c->peak_queued = count;
    return count;
}

size_t ts_cache_read(struct ts_cache *c, uint64_t *cursor, uint8_t *out, size_t cap)
{
    if (*cursor < c->oldest) {
        ++c->overrun_reads;
        return SIZE_MAX;
    }
    if (*cursor > c->next) return 0;
    size_t count = cap / TS_SIZE;
    if (count > c->next - *cursor) count = c->next - *cursor;
    unsigned distance = (unsigned)(c->next - *cursor);
    unsigned pos = c->write_pos + HISTORY_PACKETS - distance;
    if (pos >= HISTORY_PACKETS) pos -= HISTORY_PACKETS;
    size_t first = HISTORY_PACKETS - pos;
    if (first > count) first = count;
    memcpy(out, c->history + pos * TS_SIZE, first * TS_SIZE);
    if (count > first) memcpy(out + first * TS_SIZE, c->history, (count - first) * TS_SIZE);
    *cursor += count;
    return count * TS_SIZE;
}

/* Browser-only snapshot: select the newest valid key at least two seconds old,
 * or the oldest available key while the cache warms. Normal joins stay unchanged. */
int ts_cache_begin_audio(struct ts_cache *c, unsigned pid, uint64_t *cursor,
                         uint64_t *end, uint8_t prefix[TS_PREFIX_SIZE], size_t *len)
{
    uint64_t now = milliseconds();
    if (!c || pid >= 8192 || !c->selected[pid] || !pid || pid == 17 ||
        pid == c->program.pmt_pid || pid == c->program.video_pid ||
        pid == c->program.pcr_pid) return -1;
    if (ts_cache_begin(c, cursor, prefix, len) != 1) return 0;
    const struct access_point *chosen = &c->latest;
    for (unsigned i = 0; i < c->access_count; ++i) {
        unsigned index = (c->access_next + ACCESS_POINTS - 1 - i) % ACCESS_POINTS;
        const struct access_point *point = &c->access[index];
        if (!point->length || point->packet < c->oldest || now < point->time ||
            now - point->time > MAX_AGE_MS) continue;
        chosen = point;
        if (now - point->time >= AUDIO_KEY_AGE_MS) break;
    }
    *cursor = chosen->packet;
    *len = chosen->length;
    memcpy(prefix, chosen->prefix, *len);
    *end = c->next;
    if (*end - *cursor > AUDIO_SNAPSHOT_PACKETS) *end = *cursor + AUDIO_SNAPSHOT_PACKETS;
    fprintf(stderr, "browser audio-ahead sid %u key age ms %llu snapshot packets %llu\n",
            c->program.sid, (unsigned long long)(now - chosen->time),
            (unsigned long long)(*end - *cursor));
    return 1;
}

/* Return only matching (or nonmatching) packets, limiting scan work per call. */
size_t ts_cache_read_filtered(struct ts_cache *c, uint64_t *cursor, uint64_t end,
                              unsigned pid, int match, uint8_t *out, size_t cap)
{
    if (*cursor < c->oldest) { ++c->overrun_reads; return SIZE_MAX; }
    if (end > c->next) end = c->next;
    size_t written = 0;
    unsigned scanned = 0;
    while (*cursor < end && scanned++ < 2048 && cap - written >= TS_SIZE) {
        unsigned distance = (unsigned)(c->next - *cursor);
        unsigned pos = c->write_pos + HISTORY_PACKETS - distance;
        if (pos >= HISTORY_PACKETS) pos -= HISTORY_PACKETS;
        const uint8_t *packet = c->history + pos * TS_SIZE;
        unsigned packet_pid = ((packet[1] & 31) << 8) | packet[2];
        if ((packet_pid == pid) == !!match) {
            memcpy(out + written, packet, TS_SIZE);
            written += TS_SIZE;
        }
        ++*cursor;
    }
    return written;
}
