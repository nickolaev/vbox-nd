/* Vendor library lifecycle and callbacks exported by the executable. */
#define _GNU_SOURCE
#include "bridge.h"
#include <dlfcn.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>

static unsigned sdk_result = 1;

/* The stock logger needs a separate shared memory service. */
void *VboxLogAtach(unsigned module, void **entry)
{
    static unsigned token;
    (void)module;
    *entry = &token;
    return &token;
}
void VboxLogDetach(void) {}
void VboxLogBacktrace(void) {}
void VboxLogPrint(unsigned level, void *entry, const char *fmt, ...)
{
    (void)entry;
    if (level > 4 || !fmt) return;
    va_list ap;
    va_start(ap, fmt);
    vfprintf(stderr, fmt, ap);
    va_end(ap);
}

static void *load(const char *path)
{
    void *lib = dlopen(path, RTLD_NOW | RTLD_GLOBAL);
    if (!lib) {
        fprintf(stderr, "%s\n", dlerror());
        exit(1);
    }
    return lib;
}

void *symbol(void *lib, const char *name)
{
    void *fn = dlsym(lib, name);
    if (!fn) {
        fprintf(stderr, "%s\n", dlerror());
        exit(1);
    }
    return fn;
}

static const char *revision(void *lib, const char *name)
{
    const char *(*get)(void) = symbol(lib, name);
    const char *s = get();
    if (!s || !*s || strspn(s, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_.") != strlen(s)) {
        fprintf(stderr, "%s failed\n", name);
        exit(1);
    }
    return s;
}

/* Same SDK setup as stapp_main, minus the interactive test tool fork. */
unsigned stapp_main(void)
{
    unsigned (*sdk_init)(unsigned) = symbol(RTLD_DEFAULT, "STSDK_Init");
    fprintf(stderr, "starting SDK without test tool\n");
    sdk_result = sdk_init(0x2ef & ~0x20);
    fprintf(stderr, "SDK result %#x\n", sdk_result);
    return sdk_result;
}

int run_sdk(FILE *out, struct request *req, int probe)
{
    load("./libics.so");
    load("./libmme.so");
    void *lib = load("./libAdptseLib.so");
    const char *fe = revision(lib, "STFRONTEND_GetRevision");
    const char *pti = revision(lib, "STPTI_GetRevision");
    const char *sdk = revision(lib, "STSDK_GetRevision");
    if (probe) {
        fprintf(out, "{\"frontend\":\"%s\",\"transport\":\"%s\",\"sdk\":\"%s\"}\n", fe, pti, sdk);
        return 0;
    }
    unsigned (*init)(void) = symbol(lib, "ADPTSE_SystemInit");
    unsigned (*term)(void) = symbol(lib, "ADPTSE_SystemDeInit");
    unsigned (*query)(unsigned *) = symbol(lib, "ADPTSE_QueryNumBoards");
    unsigned (*tuners)(void) = symbol(lib, "GetBoardTunerNum");
    unsigned (*type)(void) = symbol(lib, "GetBoardType");
    unsigned count = 0;
    fprintf(stderr, "initializing\n");
    unsigned rc = init();
    fprintf(stderr, "init %#x\n", rc);
    if (rc != OK) return 1;
    rc = sdk_result || stopping ? 1 : query(&count);
    if (rc == OK && (req->khz || req->live)) {
        if (count != 2 || tuners() != 2 || type() != 0x3452 ||
            (req->live == 2 ? buffered(lib) : req->live ? live(lib) : tune(lib, out, req))) rc = 1;
    } else if (rc == OK)
        fprintf(out, "{\"boards\":%u,\"board_type\":\"%04x\",\"tuners\":%u}\n",
                count, type(), tuners());
    fprintf(stderr, "query %#x, terminating\n", rc);
    unsigned end = term();
    fprintf(stderr, "term %#x\n", end);
    return rc != OK || end != OK || stopping;
}
