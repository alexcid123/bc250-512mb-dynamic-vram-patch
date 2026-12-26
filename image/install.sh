#!/usr/bin/env bash
# Etape 2 : active le module dans l'image finale, refait l'initramfs et verifie
# que c'est bien lui qui sera charge au demarrage.
set -euo pipefail
# shellcheck source=image/kver.sh
. "$(dirname "$0")/kver.sh"

KVER="$(noyau_image)"
MODULE="/usr/lib/modules/${KVER}/updates/amdgpu.ko"
INITRAMFS="/usr/lib/modules/${KVER}/initramfs.img"
erreur() { echo "ERREUR : $*" >&2; exit 1; }

depmod -a "${KVER}"
[[ "$(readlink -f "$(modinfo -k "${KVER}" -n amdgpu)")" == "$(readlink -f "${MODULE}")" ]] \
  || erreur "modprobe ne choisirait pas le module BC-250"
[[ "$(modinfo -F vermagic "${MODULE}")" == "${KVER} "* ]] \
  || erreur "module compile pour un autre noyau"
modinfo -F parm "${MODULE}" | grep -q '^cyan_skillfish_dynamic_uma:' \
  || erreur "le patch n'est pas dans le module"

# /root pointe vers /var/roothome, absent de l'image finale mais attendu par dracut
mkdir -p /var/roothome
# Memes options que Bazzite (build_files/build-initramfs.sh)
DRACUT_NO_XATTR=1 dracut --no-hostonly --kver "${KVER}" --reproducible --add fido2 -f "${INITRAMFS}"
chmod 0600 "${INITRAMFS}"
rmdir /var/roothome

# dracut copie aussi l'amdgpu d'origine : c'est modules.dep qui decide lequel est charge
charge="$(lsinitrd -f "usr/lib/modules/${KVER}/modules.dep" "${INITRAMFS}" | grep -oE '^([^:]*/)?amdgpu\.ko[^:]*' || true)"
[[ "${charge}" == updates/amdgpu.ko ]] || erreur "amdgpu choisi au demarrage : ${charge:-aucun}"
lsinitrd -f "${MODULE#/}" "${INITRAMFS}" | cmp - "${MODULE}" \
  || erreur "l'initramfs contient un autre amdgpu.ko"

echo "Module BC-250 actif pour le noyau ${KVER}."
