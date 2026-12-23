# The vendor ABI requires 32-bit SH4 glibc. Build outside the read-only source tree.
CC = sh4-linux-gnu-gcc
OUT ?= ../../build/stapi
CFLAGS ?= -O0
WARNINGS = -std=gnu11 -Wall -Wextra -Werror
OBJECTS = $(addprefix $(OUT)/,bridge.o sdk.o tuner.o capture.o live.o)

.PHONY: all mock
all: $(OUT)/bridge

$(OUT):
	mkdir -p "$@"

$(OUT)/%.o: %.c bridge.h | $(OUT)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(WARNINGS) -pthread -c $< -o "$@"

# The shared libraries resolve stapp_main and VboxLog* from the executable.
$(OUT)/bridge: $(OBJECTS)
	$(CC) $(LDFLAGS) -rdynamic $^ -ldl -pthread -o "$@"

mock: $(OUT)/bridge $(OUT)/libAdptseLib.so
	ln -sf libAdptseLib.so "$(OUT)/libics.so"
	ln -sf libAdptseLib.so "$(OUT)/libmme.so"

$(OUT)/libAdptseLib.so: mock.c | $(OUT)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(WARNINGS) -shared -fPIC $< -o "$@"
