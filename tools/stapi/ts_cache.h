#ifndef VBOX_TS_CACHE_H
#define VBOX_TS_CACHE_H

#include <stddef.h>
#include <stdint.h>

#define TS_SIZE 188
#define TS_PREFIX_SIZE (TS_SIZE * 8)

struct ts_program {
    uint32_t sid, pmt_pid, pcr_pid, video_pid, video_type, count, pids[24];
};

struct ts_cache;
struct ts_cache *ts_cache_create(const struct ts_program *program);
void ts_cache_destroy(struct ts_cache *cache);
void ts_cache_push(struct ts_cache *cache, const uint8_t packet[TS_SIZE]);
void ts_cache_push_at(struct ts_cache *cache, const uint8_t packet[TS_SIZE], uint64_t now_ms);
int ts_cache_begin(struct ts_cache *cache, uint64_t *cursor,
                   uint8_t prefix[TS_PREFIX_SIZE], size_t *prefix_len);
int ts_cache_begin_audio(struct ts_cache *cache, unsigned pid, uint64_t *cursor,
                         uint64_t *end, uint8_t prefix[TS_PREFIX_SIZE], size_t *prefix_len);
size_t ts_cache_read_filtered(struct ts_cache *cache, uint64_t *cursor, uint64_t end,
                              unsigned pid, int match, uint8_t *out, size_t cap);
/* Queued packets, or SIZE_MAX if the reader has fallen behind history. */
size_t ts_cache_queued(struct ts_cache *cache, uint64_t cursor);
size_t ts_cache_read(struct ts_cache *cache, uint64_t *cursor, uint8_t *out, size_t cap);

#endif
