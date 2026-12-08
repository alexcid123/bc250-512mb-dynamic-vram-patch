# AMD BC-250 (Cyan Skillfish) — 512MB Dynamic VRAM Kernel Patch (`amdgpu`)

A minimal, `CHIP_CYAN_SKILLFISH`-scoped Linux `amdgpu` kernel patch that makes **512 MiB dynamic UMA (`UMA_SIZE=512` + `ttm.pages_limit`)** work reliably under **Gamescope** (Bazzite Deck / SteamOS Game Mode / Arch / CachyOS) without `Failed to pin framebuffer: -ENOMEM` crashes.

> **Documentation:** [Français (`README-FR.md`)](./README-FR.md) · [Technical RFC / Upstream Analysis (`RFC-EN.md`)](./RFC-EN.md)
>
> **Transparency note:** This patch and documentation were drafted with AI assistance, then compiled and verified on real AMD BC-250 hardware across 4 games by the repository author. It is shared as an open RFC for community testing and review by experienced kernel/DRM developers. Use at your own risk (rollback instructions and an emergency kernel opt-out parameter are included).

---

## Why This Patch Exists

On the **AMD BC-250** (Cyan Skillfish, PCI `0x1002:0x13fe`, **DCN 2.0.1**), all 16 GiB of GDDR6 are unified behind a single memory controller. Running `UMA_SIZE=512` lets CPU and GPU share ~15.5 GiB dynamically instead of wasting memory on a fixed 8/8 or 6/10 split.

However, **DCN 2.0.1 has no hardware display GPUVM / S/G scanout** (`dcn_2_0_1_offset.h` has no `DCN_VM_*` registers; `dcn201_resource.c` sets `.gpuvm_enable = 0`). Display framebuffers **must** be pinned contiguously in the 512 MiB static VRAM window. Without this patch, games fill and fragment that 512 MiB window to ~98%, causing `amdgpu_dm_plane_helper_prepare_fb()` to fail with `-ENOMEM` and Gamescope to abort (`SIGABRT`).

### What the Patch Does (strictly `CHIP_CYAN_SKILLFISH` / `DCN 2.0.1` only)
1. **`amdgpu_dm.c`**: Sets `gpu_vm_support = false` for `IP_VERSION(2, 0, 1)` to match DCN 2.0.1 hardware.
2. **`amdgpu_gem.c`**: When `real_vram_size <= 1 GiB` on `CHIP_CYAN_SKILLFISH`, routes non-contiguous userspace VRAM allocations straight to unified GDDR6 GTT so games never starve or fragment display scanout VRAM.
3. **`amdgpu_dm_plane.c`**: Keeps pinned local scanout framebuffers resident in VRAM to avoid GTT↔VRAM ping-pong between frames.
4. **`amdgpu_vram_mgr.c`**: Reserves **128 MiB** of static VRAM headroom for kernel and contiguous display scanout allocations (also protects fixed 4/6/8 GiB splits).
5. **`amdgpu.h` / `amdgpu_drv.c`**: Adds an emergency opt-out kernel parameter **`amdgpu.cyan_skillfish_dynamic_uma`** (`1` = enabled by default, `0` = disabled in GRUB for A/B testing or troubleshooting).

---

## Verified Results on AMD BC-250

Tested on **Bazzite Deck 45** (`kernel-7.3.6-ogc4.1.fc45.x86_64`, `mesa-26.3.1`, `gamescope-3.17.0`), `UMA_SIZE=512`, `ttm.pages_limit=3145728` (12 GiB GTT), `amdgpu.cyan_skillfish_dynamic_uma=1`:

| Title / Workload | Engine / API | Static VRAM Used (/ 512 MiB) | Free Unfragmented VRAM | Peak Dynamic GTT (/ 12 GiB) | RAM / Swap | `-ENOMEM` Errors |
| --- | --- | --- | --- | --- | --- | --- |
| **Unpatched stock** (*Guardians of the Galaxy*) | Dawn / DX12 (VKD3D) | **~502 MiB (~98%) → CRASH** | 0 contiguous blocks | Spills too late | — | **`-ENOMEM` (`SIGABRT`)** |
| **Gamescope + Steam UI** | DRM / Vulkan | **64 MiB (12.5%)** | **447 MiB** | 635 MiB | 2.1 / 14 GiB (0 swap) | **0** |
| ***Marvel's Guardians of the Galaxy*** (15 min) | Dawn / DX12 (VKD3D) | **56 MiB (10.9%)** | **455 MiB** | **5,992 MiB (5.99 GiB)** | 11 / 14 GiB (86 MiB swap) | **0** |
| ***STAR WARS Jedi: Survivor*** | UE4 / DX12 (VKD3D) | **49 MiB (9.6%)** | **462 MiB** (`2×128 MiB`) | **6,082 MiB (6.08 GiB)** | 13 / 14 GiB (4.0 GiB swap) | **0** |
| ***BeamNG.drive*** (map + AI traffic) | Torque3D / **Native Vulkan** | **50 MiB (9.8%)** | **461 MiB** (`2×128 MiB`) | **6,018 MiB (6.02 GiB)** | 13 / 14 GiB (2.6 GiB swap) | **0** |
| ***A Plague Tale: Innocence*** | Zouna / **DX11 (DXVK)** | **48 MiB (9.4%)** | **463 MiB** (`2×128 MiB`) | **2,085 MiB (2.08 GiB)** | 8.5 / 14 GiB (1.0 GiB swap) | **0** |

---

## Quick Start

### Option A — Bazzite Deck / Fedora Atomic (`rpm-ostree`, GRUB rollback safe)
```bash
./build-and-test-bc250.sh --package-rpm
sudo rpm-ostree install ./out/kmod-amdgpu-bc250-512mb-*.rpm
sudo rpm-ostree initramfs --enable
sudo bc250memcfg UMA_SIZE 512   # or set UMA Frame Buffer Size = 512M in BIOS
sudo systemctl reboot
```
After reboot, verify passively with:
```bash
./build-and-test-bc250.sh --check
```
Before a Bazzite kernel upgrade, see `./build-and-test-bc250.sh --upgrade-help`.

### Option B — Arch / CachyOS / Fedora Workstation / Nobara / Ubuntu (Automatic DKMS)
```bash
sudo ./dkms/install-dkms.sh
# Regenerate initramfs (e.g. sudo mkinitcpio -P / sudo dracut --force / sudo update-initramfs -u) and reboot.
```
DKMS automatically rebuilds `amdgpu.ko` on every kernel upgrade. Uninstall with `sudo ./dkms/install-dkms.sh --uninstall`.

### Emergency Opt-Out (no rebuild needed)
Add to your kernel command line in GRUB:
```text
amdgpu.cyan_skillfish_dynamic_uma=0
```

---

## Repository Layout

- [`0001-drm-amdgpu-cyan-skillfish-fix-512mb-dynamic-uma-scanout.patch`](./0001-drm-amdgpu-cyan-skillfish-fix-512mb-dynamic-uma-scanout.patch) — Zero-fuzz patch verified against Linux `v7.3.6` and `OpenGamingCollective/linux v7.3.6-ogc4`.
- [`build-and-test-bc250.sh`](./build-and-test-bc250.sh) — Out-of-tree `amdgpu.ko` builder, debug-stripper, `rpm-ostree` kmod packager, `--check`, and `--upgrade-help`.
- [`dkms/`](./dkms/) — Automatic DKMS build/install hooks for mutable Linux distributions.
- [`RFC-EN.md`](./RFC-EN.md) — Detailed upstream/community technical write-up in English.
- [`README-FR.md`](./README-FR.md) — Full French guide.

## License

- Kernel patch (`*.patch`): **GPL-2.0-only** (compatible with Linux kernel `drivers/gpu/drm/amd/`).
- Helper scripts, DKMS configuration, and documentation: **MIT**.
