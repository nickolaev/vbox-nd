/* One SDK lifetime, one private data socket per live channel. */
#include "bridge.h"
#include <poll.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

/* The gateway closes its end on cancellation, including during lock wait.
 * Never issue competing hardware calls from a control thread. */
int disconnected(FILE *out)
{
    struct pollfd fd = {.fd = fileno(out), .events = POLLIN};
    return poll(&fd, 1, 0) > 0;
}

static int receive_channel(int *fd)
{
    char tag;
    struct iovec io = {&tag, 1};
    union { struct cmsghdr align; char bytes[CMSG_SPACE(sizeof(int))]; } rights;
    struct msghdr msg = {.msg_iov = &io, .msg_iovlen = 1,
                          .msg_control = rights.bytes, .msg_controllen = sizeof rights.bytes};
    ssize_t n = recvmsg(STDIN_FILENO, &msg, 0);
    if (n <= 0) return n;
    struct cmsghdr *c = CMSG_FIRSTHDR(&msg);
    if (tag != 'T' || msg.msg_flags & MSG_CTRUNC || !c || c->cmsg_level != SOL_SOCKET ||
        c->cmsg_type != SCM_RIGHTS || c->cmsg_len != CMSG_LEN(sizeof(int))) return -1;
    memcpy(fd, CMSG_DATA(c), sizeof *fd);
    return 1;
}

static int request(int fd, struct request *req)
{
    /* Local native-endian words, independent of the vendor struct layout.
     * The complete header is queued before the gateway passes this socket. */
    uint32_t words[28];
    if (recv(fd, words, sizeof words, MSG_WAITALL) != sizeof words) return 0;
    req->khz = words[0];
    req->modulation = words[1];
    req->symbol_rate = words[2];
    req->stream.count = words[3];
    if (req->khz < 50000 || req->khz > 862000 ||
        (req->modulation != 4 && req->modulation != 6) ||
        req->symbol_rate < 1000 || req->symbol_rate > 65535 ||
        !req->stream.count || req->stream.count > 24) return 0;
    for (unsigned i = 0; i < req->stream.count; i++) {
        unsigned pid = words[i + 4];
        if (pid > 8190) return 0;
        for (unsigned j = 0; j < i; j++)
            if (pid == req->stream.pids[j]) return 0;
        req->stream.pids[i] = pid;
    }
    return 1;
}

int live(void *lib)
{
    while (!stopping) {
        int fd;
        int n = receive_channel(&fd);
        if (!n) return 0;
        if (n < 0) return 1;
        struct request req = {.channel = 1, .live = 1, .stream = {.buffers = 256, .bytes = 1316}};
        if (!request(fd, &req)) {
            close(fd);
            continue;
        }
        FILE *out = fdopen(fd, "w");
        if (!out) { close(fd); return 1; }
        setbuf(out, NULL);
        /* Drain stop, close and unregister before accepting the next socket. */
        int failed = !disconnected(out) && tune(lib, out, &req);
        /* Don't accept a retry while the SDK is tearing down after an error. */
        if (failed) shutdown(STDIN_FILENO, SHUT_RDWR);
        fclose(out);
        if (failed) return 1;
    }
    return 0;
}
