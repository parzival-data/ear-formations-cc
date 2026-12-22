#!/usr/bin/env python3
"""Calcul en ligne (D-043) : traite les demandes déposées par la page dans ce dépôt privé.

Lancé par l'action « Calcul » du dépôt des calculs, après chaque dépôt de
``demandes/<id>/demande.json``. Pour chaque demande sans état final :

1. contrôle de la demande (tout ce qui vient de la page est vérifié à nouveau) ;
2. ``etat.json`` passe à « en cours » et est publié tout de suite (la page le suit) ;
3. ``ear campagne`` (code du dépôt public, dossier ``CODE_EAR``) dans un dossier temporaire ;
4. classeur, carte, rapport et journal copiés dans ``demandes/<id>/resultats/`` ;
5. ``etat.json`` final (« terminé » ou « échec ») avec les messages du calcul.

Source de vérité : ``code/calcul-en-ligne/depot-calculs/`` du dépôt privé du stage ;
l'action l'exécute depuis la copie publique, jamais depuis le dépôt des calculs.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from datetime import UTC, datetime, timedelta
from pathlib import Path

RE_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
RE_FICHIER = re.compile(r"^communes_(?:ear\d{4}|essai)\.(?:csv|ods|xlsx)$")
TAILLE_MAX = 2 * 1024 * 1024
FINAUX = {"termine", "echec", "refuse"}
# Règles (D-026) : clé -> (minimum, maximum).
BORNES = {"T": (5, 240), "Q": (1, 200), "L": (1, 200), "f": (1, 500), "k": (1, 500)}
LIEUX_MAX = 100
RE_LIEU = re.compile(r"^(?:\d{5}|2[AB]\d{3})$")


def maintenant() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def lire_json(chemin: Path) -> dict:
    try:
        return json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def ecrire_etat(dossier: Path, etat: str, messages: list[str], **autres) -> None:
    contenu = {"etat": etat, "maj": maintenant(), "messages": [m[:400] for m in messages[-80:]], **autres}
    (dossier / "etat.json").write_text(json.dumps(contenu, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def controler(dossier: Path, annee_courante: int) -> tuple[dict | None, Path | None, str]:
    """Renvoie (demande, fichier, motif de refus)."""

    demande = lire_json(dossier / "demande.json")
    if not demande:
        return None, None, "demande.json illisible"
    annee = demande.get("annee")
    if annee != "essai" and not (isinstance(annee, int) and annee_courante - 1 <= annee <= annee_courante + 5):
        return None, None, "année de l'EAR invalide"
    regles = demande.get("regles")
    if not isinstance(regles, dict):
        return None, None, "règles absentes"
    for cle, (mini, maxi) in BORNES.items():
        valeur = regles.get(cle)
        if not isinstance(valeur, int) or isinstance(valeur, bool) or not mini <= valeur <= maxi:
            return None, None, f"règle {cle} invalide"
    if regles["L"] > regles["Q"]:
        return None, None, "minimum de coordonnateurs supérieur au maximum"
    fichiers = [p for p in dossier.iterdir() if p.is_file() and RE_FICHIER.fullmatch(p.name)]
    if len(fichiers) != 1:
        return None, None, "fichier des communes absent ou en double"
    fichier = fichiers[0]
    if not 0 < fichier.stat().st_size <= TAILLE_MAX:
        return None, None, "fichier vide ou trop gros (2 Mo au plus)"
    lieux = demande.get("lieux_imposes", [])
    if not isinstance(lieux, list) or len(lieux) > LIEUX_MAX:
        return None, None, "lieux imposés invalides"
    for lieu in lieux:
        if (not isinstance(lieu, dict) or not RE_LIEU.fullmatch(str(lieu.get("code", "")))
                or lieu.get("type") not in (None, "PC", "TPC")):
            return None, None, "lieu imposé invalide"
    if not isinstance(demande.get("remarque", ""), str):
        return None, None, "remarque invalide"
    return demande, fichier, ""


def a_traiter(demandes: Path) -> list[Path]:
    if not demandes.is_dir():
        return []
    dossiers = [d for d in demandes.iterdir() if d.is_dir() and RE_ID.fullmatch(d.name)
                and (d / "demande.json").is_file()]
    return sorted((d for d in dossiers if lire_json(d / "etat.json").get("etat") not in FINAUX),
                  key=lambda d: lire_json(d / "demande.json").get("cree", ""))


def deja_lances(demandes: Path, depuis: datetime) -> int:
    """Calculs commencés depuis cette date (limite par 24 heures)."""

    total = 0
    for etat in demandes.glob("*/etat.json"):
        debut = lire_json(etat).get("debut")
        try:
            if debut and datetime.fromisoformat(debut) >= depuis:
                total += 1
        except ValueError:
            continue
    return total


def fichiers_resultats(campagnes: Path) -> list[Path]:
    return sorted(p for p in campagnes.rglob("resultats/*") if p.is_file()) + sorted(campagnes.rglob("journal.md"))[:1]


def nettoyer(ligne: str) -> str:
    """Retire d'un message les chemins de la machine de calcul, inutiles à la personne."""

    ligne = re.sub(r" \((?:journal : |voir )calcul/optimiseur\.log\)", "", ligne)
    return re.sub(r"(?: → |\.? Résultats : )\S*/campagnes/\S*", "", ligne)


def garder_trajets(code_ear: Path, lignes_avant: int) -> None:
    """Range les trajets IGN calculés cette fois dans ``region/cache_en_ligne.csv``.

    L'action garde ce dossier d'une exécution à l'autre (actions/cache) : une nouvelle
    demande sur la même liste ne redemande rien à l'IGN.
    """

    trajets = code_ear / "campagnes" / "trajets"
    if not (trajets / "cache_trajets.csv").exists():
        return
    lignes = (trajets / "cache_trajets.csv").read_text(encoding="utf-8").splitlines(keepends=True)
    if len(lignes) <= max(lignes_avant, 1):
        return
    sortie = trajets / "region" / "cache_en_ligne.csv"
    sortie.parent.mkdir(exist_ok=True)
    if not sortie.exists():
        sortie.write_text(lignes[0], encoding="utf-8")
    with sortie.open("a", encoding="utf-8") as fichier:
        fichier.writelines(lignes[lignes_avant:])


def compter_lignes(chemin: Path) -> int:
    return len(chemin.read_text(encoding="utf-8").splitlines()) if chemin.exists() else 0


def interrompre(demandes: Path) -> list[Path]:
    """Demandes restées « en cours » alors que l'exécution s'arrête : passées en échec."""

    arretees = [d for d in a_traiter(demandes) if lire_json(d / "etat.json").get("etat") == "en_cours"]
    for dossier in arretees:
        ecrire_etat(dossier, "echec", ["Le calcul a été interrompu avant la fin (durée maximale atteinte ou panne). "
                                       "Relancez-le : les trajets déjà calculés sont gardés."],
                    debut=lire_json(dossier / "etat.json").get("debut"))
    return arretees


def git(*args: str, depot: Path) -> None:
    subprocess.run(["git", *args], cwd=depot, check=True)


def publier(depot: Path, message: str) -> None:
    """Commit de ``demandes/`` et push ; reprend si la page a déposé entre-temps."""

    git("add", "demandes", depot=depot)
    if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=depot).returncode == 0:
        return
    git("commit", "-q", "-m", message, depot=depot)
    for essai in range(5):
        try:
            git("pull", "-q", "--rebase", depot=depot)
            git("push", "-q", depot=depot)
            return
        except subprocess.CalledProcessError:
            time.sleep(5 * (essai + 1))
    raise RuntimeError("push impossible après 5 essais")


def traiter(dossier: Path, code_ear: Path, lancer, publier_etat) -> None:
    from ear_campagne.campagne import Parametres
    from ear_campagne.lieux import LieuImpose

    demande, fichier, motif = controler(dossier, datetime.now(UTC).year)
    if demande is None:
        ecrire_etat(dossier, "refuse", [f"Demande refusée : {motif}."])
        publier_etat(f"Demande {dossier.name} refusée")
        return
    messages: list[str] = []

    def afficher(ligne: object) -> None:
        print(ligne, flush=True)
        messages.extend(nettoyer(l) for l in str(ligne).splitlines() if l.strip())

    debut = maintenant()
    ecrire_etat(dossier, "en_cours", ["Calcul en cours…"], debut=debut)
    publier_etat(f"Demande {dossier.name} : calcul en cours")
    regles = demande["regles"]
    parametres = Parametres(T=regles["T"], Q=regles["Q"], L=regles["L"], f=regles["f"], k=regles["k"],
                            remarque=demande.get("remarque", "")[:1000],
                            lieux_imposes=list(dict.fromkeys(
                                LieuImpose(l["code"], l.get("type")) for l in demande.get("lieux_imposes", []))))
    with tempfile.TemporaryDirectory(prefix="ear-") as temporaire:
        campagnes = Path(temporaire) / "campagnes"
        copie = Path(temporaire) / fichier.name
        shutil.copy2(fichier, copie)
        cache = code_ear / "campagnes" / "trajets" / "cache_trajets.csv"
        lignes_avant = compter_lignes(cache)
        try:
            code = lancer(copie, demande["annee"], parametres, code_ear, campagnes=campagnes, afficher=afficher)
        except Exception:  # noqa: BLE001 - toute panne doit apparaître sur la page
            traceback.print_exc()
            messages.append("Erreur technique pendant le calcul.")
            code = 1
        finally:
            garder_trajets(code_ear, lignes_avant)
        if code != 0:  # pour Timo : la fin du journal du solveur, dans le journal (privé) de l'action
            for log in campagnes.rglob("optimiseur.log"):
                print("".join(log.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)[-40:]))
        sortie = dossier / "resultats"
        for chemin in fichiers_resultats(campagnes):
            sortie.mkdir(exist_ok=True)
            shutil.copy2(chemin, sortie / chemin.name)
    if code == 0:
        ecrire_etat(dossier, "termine", messages, debut=debut)
    else:
        ecrire_etat(dossier, "echec", messages + ["Le calcul s'est arrêté : corrigez le fichier si des lignes "
                                                  "sont signalées, sinon prévenez la personne qui vous a donné l'accès."],
                    debut=debut)
    publier_etat(f"Demande {dossier.name} : {'terminée' if code == 0 else 'échec'}")


def main() -> int:
    depot = Path(os.environ.get("GITHUB_WORKSPACE", ".")).resolve()
    if "--interrompu" in sys.argv[1:]:
        git("pull", "-q", "--rebase", depot=depot)
        if interrompre(depot / "demandes"):
            publier(depot, "Calcul interrompu")
        return 0
    code_ear = Path(os.environ["CODE_EAR"]).resolve()
    limite = int(os.environ.get("LIMITE_JOUR", "6"))
    demandes = depot / "demandes"
    from ear_campagne.campagne import lancer_campagne

    traitees: set[str] = set()
    code = 0
    while True:  # une demande déposée pendant le calcul est prise au tour suivant
        git("pull", "-q", "--rebase", depot=depot)
        restantes = [d for d in a_traiter(demandes) if d.name not in traitees]
        if not restantes:
            return code
        dossier = restantes[0]
        traitees.add(dossier.name)
        if deja_lances(demandes, datetime.now(UTC) - timedelta(days=1)) >= limite:
            ecrire_etat(dossier, "refuse", [f"Limite atteinte : {limite} calculs par 24 heures. Réessayez demain."])
            publier(depot, f"Demande {dossier.name} refusée (limite)")
            continue
        traiter(dossier, code_ear, lancer_campagne, lambda message: publier(depot, message))
        if lire_json(dossier / "etat.json").get("etat") != "termine":
            code = 1  # l'exécution apparaît en échec dans GitHub : Timo reçoit un e-mail


if __name__ == "__main__":
    sys.exit(main())
