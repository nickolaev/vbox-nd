/* Bounded warm programme capture. All SDK operations stay on this thread. */
#define _GNU_SOURCE
#include "bridge.h"
#include "ts_cache.h"
#include <errno.h>
#include <poll.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#define TUNERS 2
#define PROGRAMMES 4
#define PROGRAMME_WORDS 30
#define CONFIG_WORDS (5 + PROGRAMMES * PROGRAMME_WORDS)

struct group {
    struct request request;
    struct tuner_capture *capture;
    struct ts_program programmes[PROGRAMMES];
    struct ts_cache *caches[PROGRAMMES];
    unsigned count;
    int active;
    uint64_t stamp;
    uint8_t routes[8192];
};

struct output {
    int fd;
    struct ts_cache *cache;
    uint64_t cursor, deadline, flush_at, start, snapshot;
    unsigned audio_pid;
    int audio_ahead;
    int started;
    size_t sent, length;
    uint8_t pending[188 * 128];
};

static uint64_t milliseconds(void)
{
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (uint64_t)now.tv_sec * 1000 + now.tv_nsec / 1000000;
}

static void close_output(struct output *out)
{
    if (out->fd >= 0) close(out->fd);
    *out = (struct output){.fd = -1};
}

static int close_group(struct group *group)
{
    int error = group->capture ? tuner_capture_stop(group->capture) : 0;
    for (unsigned i = 0; i < group->count; i++)
        ts_cache_destroy(group->caches[i]);
    memset(group, 0, sizeof *group);
    return error;
}

/* The complete short header is queued before passing the private descriptor.
 * Never block waiting for a command body while capturing. */
static int read_words(int fd, uint32_t *words, size_t count)
{
    size_t length = count * sizeof *words;
    for (size_t read = 0; read < length;) {
        ssize_t got = recv(fd, (uint8_t *)words + read, length - read, MSG_DONTWAIT);
        if (got <= 0) return 0;
        read += (size_t)got;
    }
    return 1;
}

static int add_pid(struct request *req, unsigned pid)
{
    for (unsigned i = 0; i < req->stream.count; i++)
        if (req->stream.pids[i] == pid) return 1;
    if (req->stream.count >= 24) return 0;
    req->stream.pids[req->stream.count++] = pid;
    return 1;
}

static int configure(void *lib, struct group groups[TUNERS], const uint32_t *words,
                     unsigned slots, unsigned bytes)
{
    unsigned index = words[0], count = words[4];
    if (index >= TUNERS || groups[index].capture || groups[index].count ||
        !count || count > PROGRAMMES ||
        words[1] < 50000 || words[1] > 862000 ||
        (words[2] != 4 && words[2] != 6) ||
        words[3] < 1000 || words[3] > 7500) return 0;
    struct group *group = &groups[index];
    group->request = (struct request){
        .tuner = index, .channel = 1, .khz = words[1],
        .modulation = words[2], .symbol_rate = words[3], .live = 1,
        .stream = {.buffers = slots, .bytes = bytes}
    };
    for (unsigned i = 0; i < count; i++) {
        const uint32_t *p = words + 5 + i * PROGRAMME_WORDS;
        struct ts_program *program = &group->programmes[i];
        program->sid = p[0];
        program->pmt_pid = p[1];
        program->pcr_pid = p[2];
        program->video_pid = p[3];
        program->video_type = p[4];
        program->count = p[5];
        if (!program->count || program->count > 24) goto fail;
        for (unsigned j = 0; j < i; j++)
            if (program->sid == group->programmes[j].sid) goto fail;
        for (unsigned j = 0; j < program->count; j++) {
            unsigned pid = p[6 + j];
            if (pid > 8190 || !add_pid(&group->request, pid)) goto fail;
            program->pids[j] = pid;
            group->routes[pid] |= 1u << i;
        }
        struct ts_cache *cache = ts_cache_create(program);
        if (!cache) goto fail;
        group->caches[group->count++] = cache;
    }
    if (tuner_capture_begin(lib, &group->request, &group->capture)) goto fail;
    fprintf(stderr, "buffered tuner %u frequency %u programmes %u pids %u\n",
            index, words[1], count, group->request.stream.count);
    return 1;
fail:
    close_group(group);
    return 0;
}

static struct ts_cache *find_cache(struct group groups[TUNERS], unsigned index, unsigned sid)
{
    if (index < TUNERS)
        for (unsigned i = 0; i < groups[index].count; i++)
            if (groups[index].programmes[i].sid == sid) return groups[index].caches[i];
    return NULL;
}

/* Returns 0 on EOF, -1 on malformed command, 1 on handled command. */
static int control(void *lib, struct group groups[TUNERS], struct output *out,
                   unsigned slots, unsigned bytes)
{
    char tag;
    struct iovec io = {&tag, 1};
    union { struct cmsghdr align; char bytes[CMSG_SPACE(sizeof(int))]; } rights;
    struct msghdr msg = {.msg_iov = &io, .msg_iovlen = 1,
                         .msg_control = rights.bytes, .msg_controllen = sizeof rights.bytes};
    ssize_t n = recvmsg(STDIN_FILENO, &msg, MSG_CMSG_CLOEXEC);
    if (n <= 0) return (int)n;
    struct cmsghdr *c = CMSG_FIRSTHDR(&msg);
    if (!c || c->cmsg_level != SOL_SOCKET || c->cmsg_type != SCM_RIGHTS ||
        c->cmsg_len != CMSG_LEN(sizeof(int))) return -1;
    int fd;
    memcpy(&fd, CMSG_DATA(c), sizeof fd);
    if (msg.msg_flags & MSG_CTRUNC) { close(fd); return -1; }
    if (tag == 'C') {
        uint32_t words[CONFIG_WORDS];
        int success = read_words(fd, words, CONFIG_WORDS) &&
                      configure(lib, groups, words, slots, bytes);
        const char reply = success ? '1' : '0';
        (void)send(fd, &reply, 1, MSG_DONTWAIT | MSG_NOSIGNAL);
        close(fd);
        return 1;
    }
    uint32_t words[3] = {0};
    struct ts_cache *cache = read_words(fd, words, tag == 'F' ? 3 : 2) ?
                             find_cache(groups, words[0], words[1]) : NULL;
    if ((tag == 'S' || tag == 'F') && cache) {
        close_output(out);
        out->fd = fd;
        out->cache = cache;
        if (tag == 'F') { out->audio_pid = words[2]; out->audio_ahead = 1; }
        out->deadline = milliseconds() + 8000;
        return 1;
    }
    if (tag == 'R') {
        uint8_t prefix[TS_PREFIX_SIZE];
        size_t length;
        uint64_t cursor;
        char reply = cache && ts_cache_begin(cache, &cursor, prefix, &length) == 1 ? '1' : '0';
        (void)send(fd, &reply, 1, MSG_DONTWAIT | MSG_NOSIGNAL);
    }
    close(fd);
    return 1;
}

static int consume(void *opaque, const uint8_t *packets, size_t length)
{
    struct group *group = opaque;
    for (size_t i = 0; i < length; i += TS_SIZE) {
        unsigned pid = ((packets[i + 1] & 31) << 8) | packets[i + 2];
        unsigned mask = group->routes[pid];
        for (unsigned j = 0; mask; j++, mask >>= 1)
            if (mask & 1) ts_cache_push_at(group->caches[j], packets + i, group->stamp);
    }
    return 0;
}

static void flush_output(struct output *out)
{
    if (out->fd < 0) return;
    struct pollfd fd = {.fd = out->fd, .events = POLLIN};
    if (poll(&fd, 1, 0) != 0) { close_output(out); return; }
    if (!out->started) {
        int result = out->audio_ahead ?
            ts_cache_begin_audio(out->cache, out->audio_pid, &out->cursor, &out->snapshot,
                                 out->pending, &out->length) :
            ts_cache_begin(out->cache, &out->cursor, out->pending, &out->length);
        if (result != 1) {
            if (result < 0 || milliseconds() >= out->deadline) {
                fprintf(stderr, "buffered output timed out waiting for an access point\n");
                close_output(out);
            }
            return;
        }
        out->start = out->cursor;
        out->started = 1;
    }
    /* A stalled client cannot prevent either tuner from being drained. */
    for (unsigned i = 0; i < 2; i++) {
        if (out->sent == out->length) {
            /* Coalesce small live writes into near-record-sized TLS writes.
             * A startup burst and a reader catching up remain unthrottled. */
            uint64_t now = milliseconds();
            size_t queued = ts_cache_queued(out->cache, out->cursor);
            if (!out->audio_ahead && queued < 64 && now < out->flush_at) return;
            out->sent = 0;
            if (out->audio_ahead == 1) {
                out->length = ts_cache_read_filtered(out->cache, &out->cursor, out->snapshot,
                    out->audio_pid, 1, out->pending, sizeof out->pending);
                if (out->cursor == out->snapshot) {
                    out->audio_ahead = 2;
                    out->cursor = out->start;
                }
            } else if (out->audio_ahead == 2) {
                out->length = ts_cache_read_filtered(out->cache, &out->cursor, out->snapshot,
                    out->audio_pid, 0, out->pending, sizeof out->pending);
                if (out->cursor == out->snapshot) out->audio_ahead = 0;
            } else {
                out->length = ts_cache_read(out->cache, &out->cursor, out->pending,
                                            sizeof out->pending);
            }
            if (!out->length) return;
            if (out->length == SIZE_MAX) {
                fprintf(stderr, "buffered output history overwritten\n");
                close_output(out);
                return;
            }
            out->flush_at = now + 16;
        }
        ssize_t n = send(out->fd, out->pending + out->sent, out->length - out->sent,
                         MSG_DONTWAIT | MSG_NOSIGNAL);
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR)) return;
        if (n <= 0) { close_output(out); return; }
        out->sent += (size_t)n;
    }
}

static unsigned setting(const char *name, unsigned fallback, unsigned minimum,
                        unsigned maximum)
{
    const char *value = getenv(name);
    if (!value) return fallback;
    char *end;
    unsigned long number = strtoul(value, &end, 10);
    if (!*value || *end || number < minimum || number > maximum) return 0;
    return number;
}

int buffered(void *lib)
{
    unsigned slots = setting("VBOX_CAPTURE_SLOTS", 512, 256, 1024);
    unsigned budget = setting("VBOX_CAPTURE_DRAIN", 16, 8, 128);
    unsigned packets = setting("VBOX_CAPTURE_PACKETS", 14, 7, 14);
    if ((slots != 256 && slots != 512 && slots != 1024) || !budget ||
        (packets != 7 && packets != 14)) {
        fprintf(stderr, "invalid buffered capture settings\n");
        return 1;
    }
    unsigned bytes = packets * TS_SIZE;
    fprintf(stderr, "buffered capture slots %u slot bytes %u drain budget %u\n",
            slots, bytes, budget);
    struct group groups[TUNERS] = {0};
    struct output out = {.fd = -1};
    struct pollfd input = {.fd = STDIN_FILENO, .events = POLLIN};
    int error = 0;
    unsigned backlog = 0, first = 0;
    while (!stopping) {
        int ready = poll(&input, 1, backlog ? 0 : 6);
        if (ready < 0) { if (errno == EINTR) continue; error = 1; break; }
        if (ready) {
            int rc = control(lib, groups, &out, slots, bytes);
            if (rc <= 0) { error = rc < 0; break; }
        }
        /* Poll the new tuner lock without blocking another active capture. */
        backlog = 0;
        for (unsigned n = 0; n < TUNERS; n++) {
            unsigned i = (first + n) % TUNERS;
            struct group *group = &groups[i];
            if (!group->capture) continue;
            int state = group->active ? 1 : tuner_capture_poll(group->capture);
            if (state < 0) { error = 1; break; }
            if (!state) continue;
            group->active = 1;
            group->stamp = milliseconds();
            unsigned remaining = 0;
            if (tuner_capture_drain_budget(group->capture, consume, group,
                                           budget, &remaining)) { error = 1; break; }
            backlog |= remaining;
        }
        first = (first + 1) % TUNERS;
        if (error) break;
        flush_output(&out);
    }
    close_output(&out);
    for (unsigned i = 0; i < TUNERS; i++)
        error |= close_group(&groups[i]);
    return error;
}
