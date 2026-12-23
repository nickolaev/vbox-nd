PYTHON ?= python3
OUT ?= build
# Let Docker choose the builder architecture. Preserve the existing Make override.
ifneq ($(strip $(DOCKER_PLATFORM)),)
export DOCKER_DEFAULT_PLATFORM := $(DOCKER_PLATFORM)
endif
ROOTFS ?= stock
VBOX_HOSTNAME ?= vbox
ROOTFS_SIZE ?= 2G
GROW_ROOTFS ?= $(if $(filter debian-file,$(ROOTFS)),no,yes)
DEBIAN_CACHE ?= .debian-cache
DEBIAN_TOOLKIT ?= standard
# Firmware is supplied by the user and kept outside the source checkout.
FIRMWARE_DIR ?= $(HOME)/.local/share/vbox-nd/firmware
ifeq ($(ROOTFS),debian)
ifneq ($(wildcard $(DEBIAN_CACHE)/tuner/bridge),)
UPDATE ?= $(FIRMWARE_DIR)/SWUpdateAll_WithCleanUp__XTI_VJ.2.66.20.ub
endif
endif
UPDATE ?=
CACHE_DIR = $$(cd "$(DEBIAN_CACHE)" && pwd -P)
ifneq ($(filter debian debian-file,$(ROOTFS)),)
PROFILE_ARGS = --rootfs $(ROOTFS) --hostname "$(VBOX_HOSTNAME)" --size "$(ROOTFS_SIZE)" --grow "$(GROW_ROOTFS)"
IMAGE_BUILDER = vbox-nd-debian
IMAGE_OPTIONS = -v "$(CACHE_DIR):/cache:ro"
CACHE_ARGS = --cache /cache
else ifeq ($(ROOTFS),stock)
IMAGE_BUILDER = vbox-nd-build
IMAGE_OPTIONS = --user "$$(id -u):$$(id -g)"
else
$(error ROOTFS must be stock, debian or debian-file)
endif

.PHONY: all extract image test
all: image

extract:
	@test -n "$(UPDATE)" || { echo "Set UPDATE to the vendor update image"; exit 1; }
	$(PYTHON) scripts/firmware.py "$(UPDATE)" "$(OUT)/extracted"

image:
	@test -n "$(UPDATE)" || { echo "Set UPDATE to the vendor update image"; exit 1; }
	@test -f "$(UPDATE)" || { echo "Firmware not found: $(UPDATE). Set UPDATE or FIRMWARE_DIR." >&2; exit 1; }
	$(PYTHON) scripts/build.py "$(UPDATE)" "$(OUT)" $(PROFILE_ARGS) $(if $(CACHE_ARGS),--cache "$(DEBIAN_CACHE)")

test:
	$(PYTHON) -m unittest discover -s tests -v

.PHONY: docker-build docker-image
docker-build:
	docker build -t vbox-nd-build .

docker-image:
	@test -n "$(UPDATE)" || { echo "Set UPDATE to the vendor update image"; exit 1; }
	@test -f "$(UPDATE)" || { echo "Firmware not found: $(UPDATE). Set UPDATE or FIRMWARE_DIR." >&2; exit 1; }
	mkdir -p "$(OUT)"
	docker run --rm $(IMAGE_OPTIONS) --network none -v "$(CURDIR):/work:ro" -v "$$(cd "$$(dirname "$(UPDATE)")" && pwd -P)/$$(basename "$(UPDATE)"):/input/update.ub:ro" -v "$$(cd "$(OUT)" && pwd):/output" $(IMAGE_BUILDER) python3 scripts/build.py /input/update.ub /output $(PROFILE_ARGS) $(CACHE_ARGS)

.PHONY: verify qemu-check
verify:
	$(PYTHON) scripts/verify.py "$(OUT)"

qemu-check:
	@test -n "$(UPDATE)" || { echo "Set UPDATE to the vendor update image"; exit 1; }
	@test -n "$(SH_CC)" || { echo "Set SH_CC to a static SH4 compiler"; exit 1; }
	@test -n "$(QEMU_SH4)" || { echo "Set QEMU_SH4 to an SH4 emulator"; exit 1; }
	SH_CC="$(SH_CC)" QEMU_SH4="$(QEMU_SH4)" sh tools/qemu/check.sh "$$(cd "$$(dirname "$(UPDATE)")" && pwd -P)/$$(basename "$(UPDATE)")" "$$(cd "$(OUT)" && pwd)"

.PHONY: docker-test docker-verify
docker-test:
	docker run --rm --network none --user "$$(id -u):$$(id -g)" -e PYTHONDONTWRITEBYTECODE=1 -v "$(CURDIR):/work:ro" vbox-nd-build python3 -m unittest discover -s tests -v

docker-verify:
	docker run --rm --network none --user "$$(id -u):$$(id -g)" -e PYTHONDONTWRITEBYTECODE=1 -v "$(CURDIR):/work:ro" -v "$$(cd "$(OUT)" && pwd -P):/output:ro" vbox-nd-build python3 scripts/verify.py /output

.PHONY: qemu-setup docker-qemu
qemu-setup:
	docker build -t vbox-nd-qemu:local -f tools/qemu/Dockerfile .

docker-qemu:
	@test -n "$(UPDATE)" || { echo "Set UPDATE to the vendor update image"; exit 1; }
	sh tools/qemu/docker-check.sh "$(UPDATE)" "$(OUT)"

.PHONY: setup
setup: docker-build qemu-setup

# QEMU system emulation uses an R2D kernel rather than the VBox kernel.
SYSTEM_OUT ?= build/system
.PHONY: system-setup system-fetch system-boot system-smoke
system-setup:
	docker build -t vbox-nd-system -f tools/system/Dockerfile .

system-fetch:
	mkdir -p "$(SYSTEM_OUT)"
	docker run --rm --user "$$(id -u):$$(id -g)" -v "$(CURDIR):/work:ro" -v "$$(cd "$(SYSTEM_OUT)" && pwd -P):/system" vbox-nd-system python3 scripts/fetch_kernel.py /system/zImage

system-boot:
	docker run --rm -it --network none --user "$$(id -u):$$(id -g)" -v "$(CURDIR):/work:ro" -v "$$(cd "$(SYSTEM_OUT)" && pwd -P):/system:ro" -v "$$(cd "$(OUT)" && pwd -P):/image:ro" vbox-nd-system sh tools/system/boot.sh /system/zImage /image/rootfs-ssh.ext2

system-smoke:
ifneq ($(filter debian debian-file,$(ROOTFS)),)
	docker run --rm --network none --user "$$(id -u):$$(id -g)" -v "$(CURDIR):/work:ro" -v "$$(cd "$(SYSTEM_OUT)" && pwd -P):/system:ro" -v "$$(cd "$(OUT)" && pwd -P):/image:ro" vbox-nd-system python3 tools/system/debian-smoke.py /system/$(if $(filter debian-file,$(ROOTFS)),file-zImage,zImage) /image
else
	docker run --rm --network none --user "$$(id -u):$$(id -g)" -v "$(CURDIR):/work:ro" -v "$$(cd "$(SYSTEM_OUT)" && pwd -P):/system:ro" -v "$$(cd "$(OUT)" && pwd -P):/image:ro" vbox-nd-system python3 tools/system/smoke.py /system/zImage /image/rootfs-ssh.ext2
endif

.PHONY: debian-setup debian-grow debian-builder debian-tuner debian-tuner-test
debian-builder:
	docker build -t vbox-nd-debian -f tools/debian/Dockerfile .

debian-setup: docker-build debian-builder debian-grow
	docker run --rm -e DEBIAN_TOOLKIT="$(DEBIAN_TOOLKIT)" --cap-add SYS_ADMIN --security-opt apparmor=unconfined -v "$(CURDIR)/tools/debian:/work/tools/debian:ro" -v "$(CACHE_DIR):/cache" vbox-nd-debian bash tools/debian/cache.sh

debian-grow: qemu-setup
	mkdir -p "$(DEBIAN_CACHE)"
	docker run --rm --network none --user "$$(id -u):$$(id -g)" -v "$(CURDIR):/work:ro" -v "$(CACHE_DIR):/cache" vbox-nd-qemu:local sh -ec '"$$SH_CC" -O0 -static -no-pie -Wall -Wextra -Werror tools/debian/grow.c -o /cache/grow'

# Optional TV gateway for the partitioned Debian image.
debian-tuner: qemu-setup
	mkdir -p "$(DEBIAN_CACHE)/tuner"
	docker run --rm --network none --user "$$(id -u):$$(id -g)" -v "$(CURDIR):/work:ro" -v "$(CACHE_DIR):/cache" vbox-nd-qemu:local make -C tools/stapi OUT=/cache/tuner

debian-tuner-test:
	DEBIAN_CACHE="$(DEBIAN_CACHE)" sh tools/stapi/check.sh
