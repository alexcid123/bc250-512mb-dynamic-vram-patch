#!/usr/bin/env bash
# Etape 1 : compile amdgpu.ko et prepare l'arborescence a copier dans l'image.
set -euo pipefail
# shellcheck source=image/kver.sh
. "$(dirname "$0")/kver.sh"

KVER="$(noyau_image)"
export KVER WORK_DIR=/var/tmp/bc250-build OUT_DIR=/var/tmp/bc250-out
bash /src/build-and-test-bc250.sh --build-only

install -D -m 0644 "${OUT_DIR}/amdgpu-${KVER}.ko" "/rootfs/usr/lib/modules/${KVER}/updates/amdgpu.ko"
install -d -m 0755 /rootfs/usr/lib/depmod.d
echo "override amdgpu * updates" > /rootfs/usr/lib/depmod.d/bc250-amdgpu.conf
