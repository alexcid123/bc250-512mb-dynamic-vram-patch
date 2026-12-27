#!/usr/bin/env python3
"""Compare les performances du patch amdgpu BC-250 v1 et v2.

A lancer sur la BC-250 avec l'utilisateur normal (pas de sudo). Ne modifie ni
le systeme ni les jeux : lit des capteurs et le journal d'images de MangoHud,
et ecrit seulement dans ~/bc250-mesures.

  etat       version du patch chargee, limites de FPS, option de lancement
  mesurer    enregistre une mesure pendant que tu joues
  comparer   compare toutes les mesures v1 et v2, jeu par jeu
"""
import argparse, glob, json, os, re, statistics as st, subprocess, sys, time
from pathlib import Path

BASE = Path(os.environ.get("BC250_MESURES", Path.home() / "bc250-mesures"))
LOGS = BASE / "mangohud"
PAQUET = "kmod-amdgpu-bc250-512mb"
VERSIONS = {"2": "v1", "3": "v2", "4": "v3"}  # Release du RPM -> version du patch
PLAFONDS = (30, 40, 45, 50, 60, 72, 90, 120)
MIN_MESURES = 3
CHARGE_MIN = 70                            # % : en dessous, le GPU ne limite pas les FPS
SEUIL = 2.0                                # % : en dessous, on ne conclut rien


def cmd(*a):
    try:
        r = subprocess.run(a, capture_output=True, text=True, timeout=20)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def lire(p):
    try:
        return Path(p).read_text().strip()
    except (OSError, UnicodeDecodeError):
        return ""


def nombre(p, div=1):
    try:
        return int(lire(p)) / div
    except ValueError:
        return None


def carte():
    for d in sorted(glob.glob("/sys/class/drm/card[0-9]*/device")):
        if lire(d + "/device") == "0x13fe":
            return d
    return None


def version_patch():
    """v1/v2/v3 d'apres le RPM du systeme demarre, None si on ne peut pas savoir."""
    actif = lire("/sys/module/amdgpu/parameters/cyan_skillfish_dynamic_uma")
    if not actif:
        return None, "module amdgpu sans le patch"
    if actif != "1":
        return None, "patch desactive (cyan_skillfish_dynamic_uma=0)"
    if "/updates/" not in cmd("modinfo", "-n", "amdgpu"):
        return None, "le module du paquet n'est pas celui utilise"
    release = cmd("rpm", "-q", "--qf", "%{RELEASE}", PAQUET)
    v = VERSIONS.get(release.split(".")[0])
    return v, f"paquet {PAQUET} release {release or 'introuvable'}"


def contexte():
    return {"noyau": os.uname().release,
            "mesa": cmd("rpm", "-q", "--qf", "%{VERSION}-%{RELEASE}", "mesa-vulkan-drivers.x86_64"),
            "vram_mo": round(nombre(f"{carte()}/mem_info_vram_total", 2**20) or 0)}


def option_lancement():
    # Pas de no_display : MangoHud 0.8.4 n'ouvre alors jamais son journal
    return ("DXVK_FRAME_RATE=0 MANGOHUD=1 MANGOHUD_CONFIG=fps_only,"
            f"output_folder={LOGS},autostart_log=1,log_interval=0 %command%")


def erreurs_noyau():
    # None = journal illisible, a ne pas confondre avec "aucune erreur"
    if not cmd("journalctl", "-k", "-b", "-n", "1", "-o", "cat"):
        return None
    j = cmd("journalctl", "-k", "-b", "-o", "cat")
    return len(re.findall(r"Failed to pin framebuffer|flip_done timed out|ring \S+ timeout|GPU reset", j))


def capteurs(d):
    h = (glob.glob(d + "/hwmon/hwmon*") or [""])[0]
    mem = dict(re.findall(r"^(\w+):\s+(\d+)", lire("/proc/meminfo"), re.M))
    return {"gpu_c": nombre(h + "/temp1_input", 1000), "gpu_mhz": nombre(h + "/freq1_input", 1e6),
            "watts": nombre(h + "/power1_input", 1e6),
            "vram_mo": nombre(d + "/mem_info_vram_used", 2**20),
            "gtt_mo": nombre(d + "/mem_info_gtt_used", 2**20),
            "swap_mo": (int(mem.get("SwapTotal", 0)) - int(mem.get("SwapFree", 0))) / 1024}


def journal_actif():
    """Le CSV MangoHud en cours d'ecriture, ou None."""
    c = [p for p in LOGS.glob("*.csv") if not p.name.endswith("_summary.csv")]
    c = [p for p in c if time.time() - p.stat().st_mtime < 3]
    return max(c, key=lambda p: p.stat().st_mtime, default=None)


def entete(p):
    with open(p, errors="replace") as f:
        for ligne in f:
            if ligne.startswith("fps,"):
                return ligne.strip().split(",")
    return None


def temps_images(p, debut, fin):
    """Durees d'image (ms) et charge GPU (%) entre deux positions du fichier."""
    noms = entete(p)
    col, gpu = noms.index("frametime"), noms.index("gpu_load")
    with open(p, "rb") as f:
        f.seek(debut)
        lignes = f.read(fin - debut).decode(errors="replace").split("\n")
    t, charge = [], []
    for l in lignes[1:-1]:                 # premiere et derniere : peut-etre coupees
        try:
            champs = l.split(",")
            v, g = float(champs[col]), float(champs[gpu])
        except (ValueError, IndexError):
            continue
        if v > 0:
            t.append(v)
            charge.append(g)
    return t, st.mean(charge) if charge else 0


def resume(t):
    s = sorted(t)
    n = len(s)
    pire = s[-max(1, n // 100):]
    med, p10, p90 = s[n // 2], s[n // 10], s[n * 9 // 10]
    plafond = next((c for c in PLAFONDS if abs(1000 / med - c) < c * 0.015
                    and (p90 - p10) < med * 0.06), None)
    return {"images": n, "fps": 1000 * n / sum(s), "fps_1pc": 1000 * len(pire) / sum(pire),
            "p99_ms": s[min(n - 1, n * 99 // 100)], "plafond": plafond}


def etat(_):
    d = carte()
    if not d:
        sys.exit("Ce n'est pas une BC-250 (PCI 1002:13fe introuvable).")
    v, raison = version_patch()
    c = contexte()
    print(f"Patch charge : {v or 'INCONNU'} ({raison})")
    print(f"Noyau {c['noyau']}, Mesa {c['mesa']}, VRAM fixe {c['vram_mo']} Mo")
    if c["vram_mo"] > 1024:
        print("ATTENTION : VRAM fixe de plus de 1 Go, la redirection du patch est inactive.")
    x = capteurs(d)
    print(f"GPU {x['gpu_c']:.0f} °C, VRAM {x['vram_mo']:.0f} Mo, GTT {x['gtt_mo']:.0f} Mo, swap {x['swap_mo']:.0f} Mo")
    for f in glob.glob(str(Path.home() / ".config/environment.d/*.conf")):
        for l in lire(f).splitlines():
            if re.match(r"\s*\w*FRAME_RATE\s*=\s*[1-9]", l):
                print(f"Limite de FPS globale : {l.strip()} (annulee par l'option ci-dessous)")
    e = erreurs_noyau()
    print("Erreurs GPU/affichage depuis le demarrage :", "journal illisible" if e is None else e)
    print("\nOption de lancement Steam a mettre pour le jeu teste :\n  " + option_lancement())
    n = len(list(BASE.glob("*/v[12]-*.json")))
    print(f"\nMesures deja enregistrees : {n}")


def mesurer(a):
    d = carte()
    if not d:
        sys.exit("Ce n'est pas une BC-250 (PCI 1002:13fe introuvable).")
    v, raison = version_patch()
    if not v:
        sys.exit(f"Version du patch non reconnue : {raison}. Mesure annulee.")
    LOGS.mkdir(parents=True, exist_ok=True)
    p = journal_actif()
    if not p:
        sys.exit("Aucun jeu n'enregistre ses images. Mets cette option de lancement, "
                 "relance le jeu, puis recommence :\n  " + option_lancement())
    jeu = a.jeu or re.sub(r"(\.exe)?_\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d\.csv$", "", p.name, flags=re.I)
    jeu = re.sub(r"[^\w.-]+", "_", jeu)
    print(f"Patch {v}, jeu {jeu}. Place-toi dans ta scene de test.")
    for s in range(a.delai, 0, -1):
        print(f"\rDebut dans {s:2d} s ", end="", flush=True)
        time.sleep(1)
    e0, debut, t0, releves = erreurs_noyau(), p.stat().st_size, time.monotonic(), []
    while (reste := a.duree - (time.monotonic() - t0)) > 0:
        print(f"\rMesure en cours, encore {reste:3.0f} s ", end="", flush=True)
        releves.append(capteurs(d))
        time.sleep(min(1, reste))
    fin, e1 = p.stat().st_size, erreurs_noyau()
    print("\r" + " " * 40 + "\r", end="")
    t, charge = temps_images(p, debut, fin)
    # Le total des durees doit couvrir la mesure : sinon jeu ferme, en pause ou fige
    if len(t) < 100 or not a.duree * 900 < sum(t) < a.duree * 1100:
        sys.exit(f"Mesure rejetee : {len(t)} images, {sum(t) / 1000:.0f} s sur {a.duree} s. "
                 "Le jeu s'est arrete, a charge ou a ete mis en pause.")
    r = resume(t)
    moy = {k: st.mean(x) if (x := [q[k] for q in releves if q[k] is not None]) else None
           for k in releves[0]}
    m = {"patch": v, "jeu": jeu, "date": time.strftime("%Y-%m-%d %H:%M:%S"), "duree": a.duree,
         "note": a.note, "gpu_charge": charge, **contexte(), **r, "capteurs": moy,
         "erreurs": None if None in (e0, e1) else e1 - e0}
    (BASE / jeu).mkdir(exist_ok=True)
    f = BASE / jeu / f"{v}-{time.strftime('%Y%m%d-%H%M%S')}.json"
    f.write_text(json.dumps(m, indent=1, ensure_ascii=False))
    print(f"{r['fps']:.1f} FPS en moyenne, {r['fps_1pc']:.1f} FPS sur les 1 % pires ({r['images']} images)")
    print(f"GPU charge a {charge:.0f} %, {moy['gpu_c']:.0f} °C a {moy['gpu_mhz']:.0f} MHz, VRAM {moy['vram_mo']:.0f} Mo, "
          f"GTT {moy['gtt_mo']:.0f} Mo, swap {moy['swap_mo']:.0f} Mo")
    if r["plafond"]:
        print(f"ATTENTION : FPS bloques a {r['plafond']}. Mesure inutilisable : enleve la limite "
              "(synchro verticale, limite SteamOS) ou monte les graphismes.")
    if charge < CHARGE_MIN:
        print(f"ATTENTION : GPU charge a {charge:.0f} % seulement, ce n'est pas lui qui limite les FPS. "
              "Monte les graphismes, sinon le test ne verra pas l'effet du patch.")
    if m["erreurs"]:
        print(f"ATTENTION : {m['erreurs']} erreur(s) GPU/affichage pendant la mesure (journalctl -k -b).")
    n = len([q for q in (BASE / jeu).glob(v + "-*.json") if not json.loads(q.read_text())["plafond"]])
    print(f"Mesure {n} valable(s) pour {v} (il en faut {MIN_MESURES}). Enregistre : {f}")


def verdict(a, b):
    """Ecart de b par rapport a a. Conclut seulement si les series ne se recouvrent pas."""
    e = 100 * (st.median(b) / st.median(a) - 1)
    if min(len(a), len(b)) < MIN_MESURES:
        return e, "pas assez de mesures"
    if abs(e) >= SEUIL and (min(b) > max(a) or max(b) < min(a)):
        return e, "GAIN" if e > 0 else "PERTE"
    return e, "pas de difference mesurable"


def comparer(_):
    jeux = {}
    for f in sorted(BASE.glob("*/v[12]-*.json")):
        m = json.loads(f.read_text())
        jeux.setdefault(m["jeu"], []).append(m)
    if not jeux:
        sys.exit("Aucune mesure enregistree.")
    for jeu, ms in jeux.items():
        ok = [m for m in ms if not m["plafond"]]
        s = {v: [m for m in ok if m["patch"] == v] for v in ("v1", "v2")}
        print(f"\n=== {jeu} : {len(s['v1'])} mesure(s) v1, {len(s['v2'])} mesure(s) v2")
        if len(ok) < len(ms):
            print(f"    {len(ms) - len(ok)} mesure(s) ignoree(s) : FPS bloques par une limite")
        if not s["v1"] or not s["v2"]:
            print("    Il manque une des deux versions.")
            continue
        for cle, nom in (("fps", "FPS moyens"), ("fps_1pc", "1 % pires")):
            a, b = ([m[cle] for m in s[v]] for v in ("v1", "v2"))
            e, txt = verdict(a, b)
            print(f"    {nom:11s} v1 {st.median(a):6.1f} [{min(a):.1f}-{max(a):.1f}]   "
                  f"v2 {st.median(b):6.1f} [{min(b):.1f}-{max(b):.1f}]   {e:+.1f} %  {txt}")
        a, b = ([m["gpu_charge"] for m in s[v] if "gpu_charge" in m] for v in ("v1", "v2"))
        if a and b:
            print(f"    Charge GPU  v1 {st.median(a):6.0f} %   v2 {st.median(b):6.0f} %   (a FPS egaux, plus bas = mieux)")
        def cap(v, k):
            x = [m["capteurs"][k] for m in s[v] if m["capteurs"][k] is not None]
            return st.mean(x) if x else 0
        for k, nom, u, tol in (("gpu_c", "GPU", "°C", 5), ("gpu_mhz", "frequence", "MHz", 50),
                               ("swap_mo", "swap", "Mo", 500)):
            a, b = cap("v1", k), cap("v2", k)
            if abs(a - b) > tol:
                print(f"    A verifier : {nom} different, v1 {a:.0f} {u} / v2 {b:.0f} {u}")
        for k in ("noyau", "mesa", "vram_mo", "duree"):
            if len(x := {str(m[k]) for m in ok}) > 1:
                print(f"    A verifier : {k} a change entre les mesures ({', '.join(sorted(x))})")
        if faibles := [m for m in ok if m.get("gpu_charge", 100) < CHARGE_MIN]:
            print(f"    A verifier : {len(faibles)} mesure(s) ou le GPU n'etait pas charge a fond")
        for v in ("v1", "v2"):
            n = sum(m["erreurs"] or 0 for m in s[v])
            if n:
                print(f"    {v} : {n} erreur(s) GPU/affichage pendant les mesures")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    q = p.add_subparsers(dest="action", required=True)
    q.add_parser("etat").set_defaults(f=etat)
    m = q.add_parser("mesurer")
    m.add_argument("--duree", type=int, default=60, help="secondes (defaut 60)")
    m.add_argument("--delai", type=int, default=10, help="compte a rebours (defaut 10)")
    m.add_argument("--jeu", help="nom a utiliser (defaut : celui du jeu)")
    m.add_argument("--note", default="", help="scene, reglages...")
    m.set_defaults(f=mesurer)
    q.add_parser("comparer").set_defaults(f=comparer)
    a = p.parse_args()
    if a.action == "mesurer" and (a.duree < 10 or a.delai < 0):
        p.error("duree minimale 10 s, delai positif")
    try:
        a.f(a)
    except KeyboardInterrupt:
        sys.exit("\nArrete, rien n'a ete enregistre.")


if __name__ == "__main__":
    main()
