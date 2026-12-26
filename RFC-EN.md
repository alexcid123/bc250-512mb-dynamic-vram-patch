---
ontology: true
type: reference
domain: bc250
status: active
tags: [bc250, amdgpu, kernel, vram]
summary: Technical RFC for the BC-250 512MB dynamic VRAM amdgpu patch
related: [README, README-FR]
---

# [RFC / Patch] Fixing 512MB Dynamic VRAM (`UMA_SIZE=512`) Gamescope `-ENOMEM` Crashes on AMD BC-250 (Cyan Skillfish / DCN 2.0.1)

## Summary

Many AMD BC-250 owners (Cyan Skillfish, PCI `0x1002:0x13fe`, DCN 2.0.1) want to run **512 MiB static UMA (`UMA_SIZE=512`) + large dynamic GTT (`ttm.pages_limit`)** so the 16 GiB of unified GDDR6 can be shared dynamically between CPU and GPU instead of hard-splitting 8/8 or 6/10 GiB.

Currently, running demanding DX12/Vulkan games under **Gamescope** (e.g., Bazzite Deck / SteamOS Game Mode) with `UMA_SIZE=512` frequently crashes the entire Game Mode session with:

```text
kernel: [drm:amdgpu_dm_plane_helper_prepare_fb [amdgpu]] *ERROR* Failed to pin framebuffer: -ENOMEM
gamescope: drm: fatal flip error, aborting
```

This repository provides a minimal, **`CHIP_CYAN_SKILLFISH`-scoped `amdgpu` kernel patch** (with an emergency opt-out module parameter `amdgpu.cyan_skillfish_dynamic_uma=0`) plus both **Bazzite `rpm-ostree` kmod packaging** and **DKMS auto-rebuild support** for Arch/CachyOS/Fedora/Ubuntu.

> **Disclosure:** This patch and analysis were drafted with AI assistance, then built and hardware-verified by the author on a real AMD BC-250 across 4 games. Shared as an RFC for community testing and review by kernel/DRM maintainers.

---

## Verified Real-World Results (AMD BC-250, Bazzite Deck `7.3.6-ogc4.1`)

> **First v2 run on hardware** (26 December 2026, `7.3.9-ogc1.1.fc45`, Mesa 26.3.2): *Guardians of the Galaxy* at 2560x1440, three 60 s runs per version, median average FPS 53.0 (v1) vs 61.7 (v2), median 1% low 30.5 vs 45.1, no display errors. **Not a controlled comparison yet:** v2 was measured right after a reboot (90 MiB swap), v1 after almost two hours of uptime (1,083 MiB swap), so part of the difference may come from that. Only one game was measured and long-session stability is still untested. The results below were measured with v1. v2 makes redirected buffers write-combined, limits the 128 MiB reserve to UMA sizes of 1 GiB or less, and honours `amdgpu.sg_display=1` again.

**Test system:** AMD BC-250, `UMA_SIZE=512`, `ttm.pages_limit=3145728` (12 GiB GTT), Bazzite Deck 45 (`kernel-7.3.6-ogc4.1.fc45.x86_64`, `mesa-26.3.1`, `gamescope-3.17.0`), `amdgpu.cyan_skillfish_dynamic_uma=1` — **4 heavy titles across 4 engines and 3 graphics APIs (DX12/VKD3D-Proton, DX11/DXVK, native Linux Vulkan)** tested back-to-back under Gamescope:

| Title / Workload | Engine / API | Static VRAM Used (of 512 MiB) | Free Unfragmented VRAM | Peak Dynamic GTT (of 12 GiB) | RAM / Swap | `-ENOMEM` Errors |
| --- | --- | --- | --- | --- | --- | --- |
| **Stock unpatched** (*Guardians of the Galaxy*) | Dawn / DX12 (VKD3D) | **~502 MiB (~98%) → CRASH** | 0 contiguous blocks | Spills too late | — | **`Failed to pin framebuffer: -ENOMEM` (`SIGABRT`)** |
| **Gamescope + Steam UI (idle)** | DRM / Vulkan compositor | **64 MiB (12.5%)** | **447 MiB** | 635 MiB | 2.1 / 14 GiB (0 swap) | **0** |
| ***Marvel's Guardians of the Galaxy*** (15 min) | Dawn / DX12 (VKD3D) | **56 MiB (10.9%)** | **455 MiB** | **5,992 MiB (5.99 GiB)** | 11 / 14 GiB (86 MiB swap) | **0** |
| ***STAR WARS Jedi: Survivor*** | Unreal Engine 4 / DX12 (VKD3D) | **49 MiB (9.6%)** | **462 MiB** (`2×128 MiB` contiguous) | **6,082 MiB (6.08 GiB)** | 13 / 14 GiB (4.0 GiB swap) | **0** |
| ***BeamNG.drive*** (map + AI traffic) | Torque3D / **Native Linux Vulkan** | **50 MiB (9.8%)** | **461 MiB** (`2×128 MiB` contiguous) | **6,018 MiB (6.02 GiB)** | 13 / 14 GiB (2.6 GiB swap) | **0** |
| ***A Plague Tale: Innocence*** | Zouna / **DX11 (DXVK)** | **48 MiB (9.4%)** | **463 MiB** (`2×128 MiB` contiguous) | **2,085 MiB (2.08 GiB)** | 8.5 / 14 GiB (1.0 GiB swap) | **0** |

> Across all four titles — even with **6 GiB dynamic GTT** and **17 GiB combined memory pressure** (*Jedi: Survivor*) — static VRAM stayed flat at **48–56 MiB / 512 MiB (< 11%)**, holding only kernel structures and Gamescope's contiguous display scanout framebuffers, with **zero `-ENOMEM` errors**.

---

## Root Cause Analysis (Verified on Linux `v7.3.6` & `OpenGamingCollective/linux v7.3.6-ogc4`)

### 1. DCN 2.0.1 has no hardware display GPUVM / Scatter-Gather (`sg_display`) support
Unlike Renoir/Van Gogh/Rembrandt APUs, Cyan Skillfish's **DCN 2.0.1** cannot scan out display framebuffers from GTT:
- `drivers/gpu/drm/amd/include/asic_reg/dcn/dcn_2_0_1_offset.h` defines **no** `DCN_VM_*` or `VM_CONTEXT0_*` registers.
- `drivers/gpu/drm/amd/display/dc/hubbub/dcn201/dcn201_hubbub.c` sets `.init_dchub_sys_ctx = NULL` and `.init_vm_ctx = NULL`.
- `drivers/gpu/drm/amd/display/dc/resource/dcn201/dcn201_resource.c` sets `.gpuvm_enable = 0`.

Therefore, **every display scanout framebuffer MUST be pinned contiguously in static UMA VRAM**.

### 2. Upstream `amdgpu_dm.c` leaves `gpu_vm_support = true` on DCN 2.0.1
In `drivers/gpu/drm/amd/amdgpu/amdgpu_drv.c`, `0x13FE` carries `AMD_IS_APU`. In `drivers/gpu/drm/amd/display/amdgpu_dm/amdgpu_dm.c` (`amdgpu_dm_init()`), only `IP_VERSION(2, 0, 3)` is excluded — `IP_VERSION(2, 0, 1)` falls through and gets `gpu_vm_support = true`, contradicting DCN 2.0.1 hardware.

### 3. Userspace allocations exhaust and fragment the 512 MiB static VRAM window
Vulkan/DX12 games request `AMDGPU_GEM_DOMAIN_VRAM` via `amdgpu_gem_create_ioctl()`, filling the 512 MiB carve-out to ~98% and fragmenting the buddy allocator before spilling to GTT. When Gamescope subsequently pins a contiguous scanout framebuffer in `amdgpu_dm_plane_helper_prepare_fb()`, `amdgpu_bo_pin()` fails with `-ENOMEM` and Gamescope aborts.

Because static UMA VRAM and GTT are backed by the **exact same physical 16 GiB GDDR6** on BC-250 (and heavy games in `UMA_SIZE=512` mode already keep ~94% of their memory in GTT), routing non-contiguous game buffers directly to GTT preserves the 512 MiB window clean and unfragmented exclusively for kernel objects and contiguous DCN 2.0.1 display scanout.

---

## Patch Overview (`0001-drm-amdgpu-cyan-skillfish-fix-512mb-dynamic-uma-scanout.patch`)

6 files changed — strictly scoped to `CHIP_CYAN_SKILLFISH` / `IP_VERSION(2, 0, 1)`:

1. **`amdgpu_dm.c`** (`amdgpu_dm_init`): Default `init_data.flags.gpu_vm_support` to `false` for `IP_VERSION(2, 0, 1)`, like `IP_VERSION(2, 0, 3)`, to match DCN 2.0.1 hardware. `amdgpu.sg_display=1` still forces it on.
2. **`amdgpu_gem.c`** (`amdgpu_gem_create_ioctl`): When `adev->asic_type == CHIP_CYAN_SKILLFISH && adev->gmc.real_vram_size <= (1ULL << 30)`, redirect non-contiguous userspace `AMDGPU_GEM_DOMAIN_VRAM` allocations (`!(flags & AMDGPU_GEM_CREATE_VRAM_CONTIGUOUS)`) to `AMDGPU_GEM_DOMAIN_GTT`, and set `AMDGPU_GEM_CREATE_CPU_GTT_USWC` so they are write-combined like VRAM mappings instead of cached and snooped. Mesa made [the same change in RADV](https://gitlab.freedesktop.org/mesa/mesa/-/commit/ce25af1f) for evicted VRAM buffers; it is not in 26.3.1 or 26.3.2.
3. **`amdgpu_dm_plane.c`** (`amdgpu_dm_plane_helper_prepare_fb`): Once a local (non-imported) scanout framebuffer is pinned into `TTM_PL_VRAM`, promote `rbo->preferred_domains = AMDGPU_GEM_DOMAIN_VRAM` and `rbo->allowed_domains |= AMDGPU_GEM_DOMAIN_VRAM` to prevent per-frame GTT↔VRAM ping-pong.
4. **`amdgpu_vram_mgr.c`** (`amdgpu_vram_mgr_new`): Reserve **128 MiB** of static VRAM headroom (`max_bytes -= 128 MiB` when `real_vram_size <= 1 GiB` and `max_bytes > 256 MiB`) for kernel and contiguous scanout allocations. Fixed 4/6/8 GiB UMA splits are untouched.
5. **`amdgpu.h` / `amdgpu_drv.c`**: Expose `amdgpu.cyan_skillfish_dynamic_uma` (int, `0444`, default `1`; pass `amdgpu.cyan_skillfish_dynamic_uma=0` on the kernel command line to disable items 2–4 for A/B testing or troubleshooting without rebuilding).

---

## Installation & Kernel Upgrades

### Patch Verification
Verified clean apply (`patch -p1 --dry-run -F 0`, zero fuzz) against:
- Upstream Linux `v7.3.6`
- `OpenGamingCollective/linux` `v7.3.6-ogc4` (Bazzite Deck `7.3.6-ogc4.1.fc45`), `v7.3.9-ogc1` and `v7.3.9-ogc2`

### Mutable Distros (Arch, CachyOS, Fedora Workstation, Nobara, Debian, Ubuntu) — Automatic DKMS
```bash
sudo ./dkms/install-dkms.sh
# Regenerate initramfs (e.g. sudo mkinitcpio -P / sudo dracut --force / sudo update-initramfs -u) and reboot.
```
DKMS automatically rebuilds the patched `amdgpu.ko` on every kernel upgrade. Uninstall with `sudo ./dkms/install-dkms.sh --uninstall`.

### Immutable Distros (Bazzite Deck / Fedora Atomic) — Safe `rpm-ostree` kmod RPM
```bash
./build-and-test-bc250.sh --package-rpm
sudo rpm-ostree install ./out/kmod-amdgpu-bc250-512mb-*.rpm
sudo rpm-ostree initramfs --enable
sudo bc250memcfg UMA_SIZE 512
sudo systemctl reboot
```
Your stock Bazzite deployment remains intact as GRUB entry #2. Run `./build-and-test-bc250.sh --check` for a passive health check, or `./build-and-test-bc250.sh --upgrade-help` for the safe kernel upgrade workflow (`Requires: kernel-core = <kver>` ensures `rpm-ostree` never mismatches the module with a newer kernel).

---

## Open Questions for Upstream / OpenGamingCollective

- Should the dynamic-UMA redirect threshold in `amdgpu_gem.c` remain `<= 1 GiB` (`1ULL << 30`), or also include `<= 2 GiB`?
- Would `OpenGamingCollective/linux` (Bazzite's upstream kernel) consider carrying this patch directly so BC-250 users no longer need an out-of-tree kmod?
- Should part 1 (`IP_VERSION(2, 0, 1)` → `gpu_vm_support = false` in `amdgpu_dm.c`) be submitted as a standalone upstream bugfix to `amd-gfx` first?
