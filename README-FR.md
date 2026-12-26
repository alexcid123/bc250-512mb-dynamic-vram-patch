---
ontology: true
type: reference
domain: bc250
status: active
tags: [bc250, amdgpu, kernel, vram]
summary: Guide du patch amdgpu 512 Mo de VRAM dynamique pour la BC-250
related: [README, RFC-EN]
---

# Patch noyau `amdgpu` — Mode 512 Mo VRAM dynamique sous Gamescope (AMD BC-250)

Patch noyau Linux ciblé (`CHIP_CYAN_SKILLFISH` uniquement) permettant d'utiliser le mode **512 Mo de VRAM statique + GTT dynamique** (`UMA_SIZE=512` + `ttm.pages_limit`) sur l'**AMD BC-250** (Cyan Skillfish, PCI `1002:13fe`, DCN 2.0.1) **sans crash Gamescope** (`Failed to pin framebuffer: -ENOMEM`).

> **Note de transparence :** Ce patch et cette documentation ont été rédigés avec assistance IA, puis compilés et validés sur une vraie AMD BC-250 sur 4 jeux par l'auteur du dépôt. Ce dépôt est partagé en tant que RFC ouvert pour tests communautaires et relecture par des développeurs noyau/DRM. Utilisation sous votre propre responsabilité (rollback GRUB et paramètre noyau d'urgence inclus).

---

## 1. Résultats mesurés en conditions réelles (BC-250, Bazzite Deck `7.3.6-ogc4.1`)

Configuration testée : **AMD BC-250**, `UMA_SIZE=512`, `ttm.pages_limit=3145728` (12 Go GTT), Bazzite Deck 45 (`kernel-7.3.6-ogc4.1.fc45.x86_64`, `mesa-26.3.1`, `gamescope-3.17.0`), `amdgpu.cyan_skillfish_dynamic_uma=1` — **4 jeux lourds / 4 moteurs / 3 API (DX12, DX11/DXVK, Vulkan natif)** testés à la suite sous Gamescope :

| Jeu / Scénario | Moteur / API | VRAM statique utilisée (sur 512 Mo) | VRAM libre non fragmentée | GTT dynamique (sur 12 Go) | RAM / Swap | Erreurs `-ENOMEM` |
| --- | --- | --- | --- | --- | --- | --- |
| **Avant patch** (*Guardians of the Galaxy*) | Dawn / DX12 (VKD3D) | **~502 Mo (~98 %) → CRASH** | 0 bloc contigu | Débordement tardif | — | **`Failed to pin framebuffer: -ENOMEM` (`SIGABRT`)** |
| **Gamescope + Steam UI (menu)** | Compositor DRM/Vulkan | **64 Mo (12,5 %)** | **447 Mo** | 635 Mo | 2,1 / 14 Go (0 swap) | **0** |
| ***Marvel's Guardians of the Galaxy*** (15 min) | Dawn / DX12 (VKD3D) | **56 Mo (10,9 %)** | **455 Mo** | **5 992 Mo (5,99 Go)** | 11 / 14 Go (86 Mo swap) | **0** |
| ***STAR WARS Jedi: Survivor*** | Unreal Engine 4 / DX12 (VKD3D) | **49 Mo (9,6 %)** | **462 Mo** (`2×128 Mo` contigus) | **6 082 Mo (6,08 Go)** | 13 / 14 Go (4,0 Go swap) | **0** |
| ***BeamNG.drive*** (map + trafic IA) | Torque3D / **Linux + Vulkan natif** | **50 Mo (9,8 %)** | **461 Mo** (`2×128 Mo` contigus) | **6 018 Mo (6,02 Go)** | 13 / 14 Go (2,6 Go swap) | **0** |
| ***A Plague Tale: Innocence*** | Zouna / **DX11 (DXVK)** | **48 Mo (9,4 %)** | **463 Mo** (`2×128 Mo` contigus) | **2 085 Mo (2,08 Go)** | 8,5 / 14 Go (1,0 Go swap) | **0** |

> Sur tous ces jeux — y compris lorsque la GTT monte à **6 Go** et la mémoire combinée à **17 Go** (*Jedi: Survivor*) — la VRAM statique reste figée entre **48 et 56 Mo / 512 Mo (< 11 %)**, contenant uniquement le noyau et les framebuffers contigus d'affichage de Gamescope.

---

## 2. Pourquoi le mode 512 Mo dynamique plante sans patch ?

Sur la BC-250, les **16 Go de GDDR6 sont unifiés** : la VRAM statique et la RAM/GTT se trouvent sur les **mêmes puces GDDR6**, avec la même bande passante.

Pourtant, dans les jeux exigeants sous Gamescope :
```text
kernel: [drm:amdgpu_dm_plane_helper_prepare_fb [amdgpu]] *ERROR* Failed to pin framebuffer: -ENOMEM
gamescope: drm: fatal flip error, aborting
```

### Cause exacte vérifiée dans le code source Linux (`v7.3.6` / `v7.3.6-ogc4`)
1. **Limite matérielle de DCN 2.0.1 (Cyan Skillfish) :**
   - `dcn_2_0_1_offset.h` n'a aucun registre `DCN_VM_*` ni `VM_CONTEXT0_*` ;
   - `dcn201_hubbub.c` met `.init_dchub_sys_ctx = NULL` et `.init_vm_ctx = NULL` ;
   - `dcn201_resource.c` fixe `.gpuvm_enable = 0`.
   Conséquence : **les framebuffers d'affichage DOIVENT être épinglés de façon contiguë en VRAM statique (512 Mo)**.
2. **Bug amont dans `amdgpu_dm.c` :** `0x13FE` porte le flag `AMD_IS_APU` et seul `IP_VERSION(2, 0, 3)` est filtré, laissant `gpu_vm_support = true` à tort sur DCN `2.0.1`.
3. **Saturation et fragmentation du « parking » de 512 Mo :** sans patch, les jeux remplissent et fragmentent les 512 Mo à ~98 % avant de déborder vers la GTT, empêchant `amdgpu_bo_pin()` de trouver un bloc contigu pour Gamescope.

---

## 3. Ce que fait le patch (6 fichiers, strictement limité à `CHIP_CYAN_SKILLFISH`)

| Fichier | Modification | Effet concret |
| --- | --- | --- |
| `amdgpu_dm.c` | Met `gpu_vm_support` à `false` par défaut pour `IP_VERSION(2, 0, 1)`, comme pour DCN 2.0.3. | Aligne le pilote avec le matériel réel DCN 2.0.1. `amdgpu.sg_display=1` permet encore de le forcer pour un dépannage. |
| `amdgpu_gem.c` | Si `CHIP_CYAN_SKILLFISH` et `real_vram_size <= 1 GiB`, redirige les allocations userspace VRAM non-contiguës vers `AMDGPU_GEM_DOMAIN_GTT`, en mode write-combined (`AMDGPU_GEM_CREATE_CPU_GTT_USWC`). | Les jeux utilisent directement la GDDR6 unifiée (GTT) sans jamais saturer ni fragmenter les 512 Mo d'affichage, et le GPU n'a pas à surveiller le cache du CPU à chaque accès. |
| `amdgpu_dm_plane.c` | Maintient en VRAM les framebuffers locaux une fois épinglés (`preferred_domains = VRAM`, `allowed_domains |= VRAM`). | Évite tout aller-retour GTT ↔ VRAM entre chaque image. |
| `amdgpu_vram_mgr.c` | Réserve **128 Mo** de marge en VRAM statique (VRAM entre 256 Mo et 1 Go) pour le noyau et les buffers contigus d'affichage. | Filet de sécurité du mode dynamique ; les splits fixes 4/6/8 Go gardent toute leur VRAM. |
| `amdgpu.h` / `amdgpu_drv.c` | Ajoute le paramètre noyau **`amdgpu.cyan_skillfish_dynamic_uma`** (`1` = activé par défaut, `0` = désactivé). | **Interrupteur d'urgence** au démarrage dans GRUB (test A/B ou dépannage sans recompiler). Ne change pas la correction de `amdgpu_dm.c`. |

### Changements de la v2 (25 décembre 2026)

- Mémoire des jeux redirigée en write-combined au lieu de cachée.
- Réserve de 128 Mo limitée aux réglages de 1 Go et moins.
- `amdgpu.sg_display=1` de nouveau respecté.
- `--package-rpm` recompile le module si le patch a changé.

> **Premier essai de la v2 sur la BC-250** (26 décembre 2026, noyau `7.3.9-ogc1.1.fc45`, Mesa 26.3.2) : *Guardians of the Galaxy* en 2560x1440, 3 mesures de 60 s par version, 0 erreur d'affichage.
>
> | | v1 | v2 |
> | --- | --- | --- |
> | FPS moyens (médiane) | 53,0 (50,8 à 54,2) | 61,7 (60,5 à 61,8) |
> | 1 % pires (médiane) | 30,5 (24,6 à 33,7) | 45,1 (44,2 à 46,4) |
>
> **Écart à confirmer :** la v2 a été mesurée juste après un redémarrage (90 Mo de swap), la v1 après presque deux heures d'utilisation (1 083 Mo de swap). Une partie de l'écart peut venir de là. Un seul jeu a été mesuré et la stabilité sur une longue session reste à vérifier. Les résultats de la section 1 viennent de la v1.

---

## 4. Contenu du dossier

- [`0001-drm-amdgpu-cyan-skillfish-fix-512mb-dynamic-uma-scanout.patch`](./0001-drm-amdgpu-cyan-skillfish-fix-512mb-dynamic-uma-scanout.patch) — Patch `git format-patch` vérifié **sans fuzz** (`-F 0`) sur Linux `v7.3.6` et `OpenGamingCollective/linux` `v7.3.6-ogc4`, `v7.3.9-ogc1` et `v7.3.9-ogc2`.
- [`RFC-EN.md`](./RFC-EN.md) — Publication technique complète en anglais (prête pour `r/BC250Gaming`, OpenGamingCollective ou `amd-gfx`).
- [`build-and-test-bc250.sh`](./build-and-test-bc250.sh) — Script pour **Bazzite / Fedora Atomic (`rpm-ostree`)** : compile uniquement `amdgpu.ko`, strip les symboles debug (~46 Mo), génère un RPM `kmod-amdgpu-bc250-512mb` + outils `--check`, `--upgrade-help` et `--rollback-help`.
- [`image/`](./image/) et [`bazzite-image.yml`](./.github/workflows/bazzite-image.yml) — Construction quotidienne de l'image Bazzite avec le patch intégré.
- [`mesure-v1-v2.py`](./mesure-v1-v2.py) — Compare les performances de la v1 et de la v2 sur la BC-250 (voir section 6).
- [`dkms/`](./dkms/) (`dkms.conf`, `dkms-build.sh`, `install-dkms.sh`) — Installation **DKMS automatique** pour les distributions classiques (**Arch, CachyOS, Fedora Workstation, Nobara, Debian, Ubuntu**) afin que le module se recompile tout seul à chaque mise à jour du noyau.

---

## 5. Installation & gestion des mises à jour de noyau

### Option A — Bazzite Deck : image avec le patch intégré (mises à jour automatiques)

Chaque jour, GitHub Actions regarde si Bazzite `stable` a changé. Si oui, il recompile le module pour le nouveau noyau et publie `ghcr.io/alexcid123/bazzite-deck-bc250:stable`. La console se met ensuite à jour normalement, depuis Steam ou avec `ujust update`.

Installation, ou passage depuis le RPM de l'option B :
```bash
sudo rpm-ostree rebase ostree-unverified-image:docker://ghcr.io/alexcid123/bazzite-deck-bc250:stable --uninstall kmod-amdgpu-bc250-512mb
```
```bash
sudo rpm-ostree initramfs --disable
```
Sans le RPM installé, retirer `--uninstall kmod-amdgpu-bc250-512mb`. Redémarrer, puis vérifier avec `./build-and-test-bc250.sh --check`. L'ancien système reste disponible dans GRUB.

À savoir :
- **Si le patch ne s'applique plus** à un nouveau noyau, rien n'est publié : la console garde sa dernière version et GitHub signale l'échec par e-mail. Il faut alors adapter le patch.
- **Ne pas changer de canal de mise à jour dans Steam** (stable, bêta…) : Bazzite reviendrait à son image officielle, sans le patch.
- **GitHub suspend la vérification quotidienne après 60 jours sans activité** sur le dépôt. Elle se réactive dans l'onglet *Actions*.
- **L'image n'est pas signée** : sa sécurité dépend de celle du compte GitHub.

Revenir à Bazzite officiel : `sudo rpm-ostree rebase ostree-image-signed:docker://ghcr.io/ublue-os/bazzite-deck:stable`.

### Option B — Bazzite Deck / Fedora Atomic : RPM (`rpm-ostree`, avec rollback GRUB)

1. **Compiler et empaqueter le RPM :**
   ```bash
   ./build-and-test-bc250.sh --package-rpm
   ```
2. **Installer dans un déploiement `rpm-ostree` séparé** (ton déploiement actuel reste intact en entrée n°2 dans GRUB) :
   ```bash
   sudo rpm-ostree install ./out/kmod-amdgpu-bc250-512mb-*.rpm
   sudo rpm-ostree initramfs --enable
   ```
3. **Passer en 512 Mo dynamique et redémarrer :**
   ```bash
   sudo bc250memcfg UMA_SIZE 512
   sudo systemctl reboot
   ```
4. **Vérifier (100 % passif) :**
   ```bash
   ./build-and-test-bc250.sh --check
   ```

#### Lors d'une future mise à jour de noyau Bazzite
Le RPM `kmod-amdgpu-bc250-512mb` dépend de la version exacte du noyau (`Requires: kernel-core = ...`). Avant une grosse MAJ noyau Bazzite (`./build-and-test-bc250.sh --upgrade-help`) :
```bash
sudo rpm-ostree uninstall kmod-amdgpu-bc250-512mb
sudo rpm-ostree initramfs --disable
ujust update
sudo systemctl reboot
# Après redémarrage sur le nouveau noyau :
./build-and-test-bc250.sh --package-rpm
sudo rpm-ostree install ./out/kmod-amdgpu-bc250-512mb-*.rpm
sudo rpm-ostree initramfs --enable
sudo systemctl reboot
```

### Option C — Arch / CachyOS / Fedora Workstation / Nobara / Ubuntu (DKMS automatique)

```bash
sudo ./dkms/install-dkms.sh
# Puis régénérer l'initramfs (ex. Arch/CachyOS : sudo mkinitcpio -P) et redémarrer.
```
DKMS recompile et réinstalle automatiquement le module patché à chaque mise à jour du noyau. Pour désinstaller : `sudo ./dkms/install-dkms.sh --uninstall`.

### Interrupteur d'urgence & Rollback
- **Désactiver le patch au démarrage sans rien désinstaller** (ajouter dans GRUB) :
  ```text
  amdgpu.cyan_skillfish_dynamic_uma=0
  ```
- **Rollback complet sous Bazzite** : choisir l'entrée n°2 dans GRUB, ou lancer `sudo rpm-ostree uninstall kmod-amdgpu-bc250-512mb && sudo rpm-ostree initramfs --disable`.

---

## 6. Comparer la v1 et la v2

`mesure-v1-v2.py` se lance sur la BC-250 sans `sudo`. Il lit les capteurs et le journal d'images de MangoHud, et n'écrit que dans `~/bc250-mesures`.

1. `python3 mesure-v1-v2.py etat` affiche la version chargée et l'option de lancement à mettre dans Steam pour le jeu testé. Désactiver aussi la synchro verticale et la limite de FPS de SteamOS.
2. Dans le jeu, charger une sauvegarde et rester dans la même scène, puis lancer `python3 mesure-v1-v2.py mesurer`. Faire **3 mesures** de 60 s.
3. Installer la v2, redémarrer, refaire 3 mesures dans la même scène avec les mêmes réglages.
4. `python3 mesure-v1-v2.py comparer` donne le résultat.

Le script n'annonce un gain ou une perte que si l'écart atteint 2 % et si les mesures des deux versions ne se recouvrent pas. Il écarte les mesures où les FPS sont bloqués par une limite.
