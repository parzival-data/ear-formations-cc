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
FINAUX = ("termine", "echec", "refuse")  # tuple : « in » accepte alors toute valeur lue dans un JSON
# Règles (D-026) : clé -> (minimum, maximum).
BORNES = {"T": (5, 240), "Q": (1, 200), "L": (1, 200), "f": (1, 500), "k": (1, 500)}
# Noms des règles, pour les messages lus sur la page.
NOMS_REGLES = {"T": "Trajet maximal", "Q": "Coordonnateurs au plus par session",
               "L": "Coordonnateurs au moins par session", "f": "Sessions PC au plus", "k": "Sessions TPC au plus"}
LIEUX_MAX = 100
RE_LIEU = re.compile(r"^(?:\d{5}|2[AB]\d{3})$")


def maintenant() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def lire_json(chemin: Path) -> dict:
    """Objet JSON du fichier ; ``{}`` s'il est absent, illisible ou d'une autre forme."""

    try:
        contenu = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return contenu if isinstance(contenu, dict) else {}


def ecrire_etat(dossier: Path, etat: str, messages: list[str], **autres) -> None:
    contenu = {"etat": etat, "maj": maintenant(), "messages": [m[:400] for m in messages[-80:]], **autres}
    (dossier / "etat.json").write_text(json.dumps(contenu, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def controler(dossier: Path, annee_courante: int) -> tuple[dict | None, Path | None, str]:
    """Renvoie (demande, fichier, motif de refus)."""

    demande = lire_json(dossier / "demande.json")
    if not demande:
        return None, None, "elle est illisible. Déposez à nouveau le fichier sur la page"
    annee = demande.get("annee")
    if annee != "essai" and not (isinstance(annee, int) and annee_courante - 1 <= annee <= annee_courante + 5):
        return None, None, f"l'année de l'EAR doit être comprise entre {annee_courante - 1} et {annee_courante + 5}"
    regles = demande.get("regles")
    if not isinstance(regles, dict):
        return None, None, "les règles sont absentes. Rechargez la page, puis relancez le calcul"
    for cle, (mini, maxi) in BORNES.items():
        valeur = regles.get(cle)
        if not isinstance(valeur, int) or isinstance(valeur, bool) or not mini <= valeur <= maxi:
            unite = " minutes" if cle == "T" else ""
            return None, None, f"« {NOMS_REGLES[cle]} » doit être un nombre entier compris entre {mini} et {maxi}{unite}"
    if regles["L"] > regles["Q"]:
        return None, None, "le nombre minimum de coordonnateurs par session dépasse le maximum"
    fichiers = [p for p in dossier.iterdir() if p.is_file() and RE_FICHIER.fullmatch(p.name)]
    if len(fichiers) != 1:
        return None, None, "le fichier des communes est absent ou en double. Déposez-le à nouveau sur la page"
    fichier = fichiers[0]
    if not 0 < fichier.stat().st_size <= TAILLE_MAX:
        return None, None, "le fichier des communes est vide ou dépasse 2 Mo"
    lieux = demande.get("lieux_imposes", [])
    if not isinstance(lieux, list) or len(lieux) > LIEUX_MAX:
        return None, None, f"la liste des lieux imposés est illisible ou en compte plus de {LIEUX_MAX}"
    for lieu in lieux:
        if (not isinstance(lieu, dict) or not RE_LIEU.fullmatch(str(lieu.get("code", "")))
                or lieu.get("type") not in (None, "PC", "TPC")):
            return None, None, "un lieu imposé est invalide. Retirez les lieux imposés, puis ajoutez-les à nouveau"
    if not isinstance(demande.get("remarque", ""), str):
        return None, None, "la remarque est illisible. Écrivez-la à nouveau"
    return demande, fichier, ""


def a_traiter(demandes: Path) -> list[Path]:
    if not demandes.is_dir():
        return []
    dossiers = [d for d in demandes.iterdir() if d.is_dir() and RE_ID.fullmatch(d.name)
                and (d / "demande.json").is_file()]
    return sorted((d for d in dossiers if lire_json(d / "etat.json").get("etat") not in FINAUX),
                  key=lambda d: str(lire_json(d / "demande.json").get("cree", "")))


def deja_lances(demandes: Path, depuis: datetime) -> int:
    """Calculs commencés depuis cette date (limite par 24 heures)."""

    total = 0
    for etat in demandes.glob("*/etat.json"):
        debut = lire_json(etat).get("debut")
        try:
            if debut and datetime.fromisoformat(debut) >= depuis:
                total += 1
        except (TypeError, ValueError):  # nombre, date sans fuseau…
            continue
    return total


def fichiers_resultats(campagnes: Path) -> list[Path]:
    return sorted(p for p in campagnes.rglob("resultats/*") if p.is_file()) + sorted(campagnes.rglob("journal.md"))[:1]


def nettoyer(ligne: str) -> str:
    """Retire d'un message les chemins de la machine de calcul, inutiles à la personne."""

    ligne = re.sub(r" \((?:journal : |voir )calcul/optimiseur\.log\)", "", ligne)
    return re.sub(r"(?: → |\.? Résultats : )\S*/campagnes/\S*", "", ligne)


def compter_lignes(chemin: Path) -> int:
    """Lignes complètes : une dernière ligne coupée est retirée à l'ouverture du cache."""

    return chemin.read_bytes().count(b"\n") if chemin.exists() else 0


def repere_trajets(code_ear: Path) -> Path:
    """Longueur du cache avant le calcul, écrite sur disque : elle survit à un processus tué.

    Hors de ``region/``, que l'action garde d'une exécution à l'autre.
    """

    return code_ear / "campagnes" / "trajets" / "lignes_avant_calcul.txt"


def marquer_trajets(code_ear: Path) -> None:
    trajets = code_ear / "campagnes" / "trajets"
    trajets.mkdir(parents=True, exist_ok=True)
    repere_trajets(code_ear).write_text(str(compter_lignes(trajets / "cache_trajets.csv")), encoding="utf-8")


def garder_trajets(code_ear: Path) -> None:
    """Range les trajets IGN calculés depuis ``marquer_trajets`` dans ``region/cache_en_ligne.csv``.

    L'action garde ce dossier d'une exécution à l'autre (actions/cache) : une nouvelle
    demande sur la même liste ne redemande rien à l'IGN. Un en-tête recopié ou une ligne
    coupée rendrait ce fichier illisible pour tous les calculs suivants : seules les lignes
    complètes après l'en-tête sont prises, et le fichier est remplacé d'un seul coup.
    """

    repere = repere_trajets(code_ear)
    if not repere.exists():  # aucun calcul commencé, ou trajets déjà rangés
        return
    trajets = code_ear / "campagnes" / "trajets"
    cache = trajets / "cache_trajets.csv"
    lignes = lignes_completes(cache)
    neuves = lignes[max(int(repere.read_text(encoding="utf-8") or 0), 1):]
    if neuves:
        sortie = trajets / "region" / "cache_en_ligne.csv"
        sortie.parent.mkdir(exist_ok=True)
        temporaire = sortie.with_suffix(".tmp")
        temporaire.write_bytes(b"".join((lignes_completes(sortie) or lignes[:1]) + neuves))
        temporaire.replace(sortie)
    repere.unlink()


def lignes_completes(chemin: Path) -> list[bytes]:
    if not chemin.exists():
        return []
    return [ligne for ligne in chemin.read_bytes().splitlines(keepends=True) if ligne.endswith(b"\n")]


def demandes_au_declenchement(depot: Path, commit: str) -> set[str]:
    """Demandes déjà déposées quand cette exécution a été déclenchée (``GITHUB_SHA``).

    Une demande arrivée depuis a sa propre exécution, qui attend son tour.
    """

    if not commit:
        return set()
    liste = subprocess.run(["git", "ls-tree", "-r", "--name-only", commit, "demandes/"], cwd=depot,
                           capture_output=True, text=True)
    return {c.split("/")[1] for c in liste.stdout.splitlines() if c.endswith("/demande.json")}


def interrompre(demandes: Path, sans_suite: set[str] = frozenset()) -> list[Path]:
    """L'exécution s'arrête : passe en échec les demandes que plus rien ne traitera.

    Ce sont celles restées « en cours » et, parmi ``sans_suite``, celles jamais commencées.
    """

    arretees = []
    for dossier in a_traiter(demandes):
        etat = lire_json(dossier / "etat.json")
        if etat.get("etat") == "en_cours":
            message = ("Le calcul a été interrompu avant la fin (durée maximale atteinte ou panne). "
                       "Relancez-le : les trajets déjà calculés sont gardés.")
        elif dossier.name in sans_suite:
            message = ("Le calcul n'a pas pu démarrer. Relancez-le ; si cela se répète, "
                       "prévenez la personne qui vous a donné l'accès.")
        else:
            continue
        ecrire_etat(dossier, "echec", [message], debut=etat.get("debut"))
        arretees.append(dossier)
    return arretees


class PublicationImpossible(RuntimeError):
    """Le dépôt des calculs n'accepte pas le push : l'état local, lui, est juste."""


def git(*args: str, depot: Path) -> None:
    subprocess.run(["git", *args], cwd=depot, check=True)


def publier(depot: Path, message: str) -> None:
    """Commit de ``demandes/`` et push ; reprend si la page a déposé entre-temps.

    Un commit resté local après un push manqué est poussé aussi.
    """

    git("add", "demandes", depot=depot)
    if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=depot).returncode != 0:
        git("commit", "-q", "-m", message, depot=depot)
    en_avance = subprocess.run(["git", "rev-list", "--count", "@{upstream}..HEAD"], cwd=depot, check=True,
                               capture_output=True, text=True).stdout.strip()
    if en_avance == "0":
        return
    for essai in range(5):
        try:
            git("pull", "-q", "--rebase", depot=depot)
            git("push", "-q", depot=depot)
            return
        except subprocess.CalledProcessError:
            time.sleep(5 * (essai + 1))
    raise PublicationImpossible("push impossible après 5 essais")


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
                                LieuImpose(str(l["code"]), l.get("type")) for l in demande.get("lieux_imposes", []))))
    with tempfile.TemporaryDirectory(prefix="ear-") as temporaire:
        campagnes = Path(temporaire) / "campagnes"
        copie = Path(temporaire) / fichier.name
        shutil.copy2(fichier, copie)
        marquer_trajets(code_ear)
        try:
            code = lancer(copie, demande["annee"], parametres, code_ear, campagnes=campagnes, afficher=afficher)
        except Exception:  # noqa: BLE001 - toute panne doit apparaître sur la page
            traceback.print_exc()
            messages.append("Erreur technique pendant le calcul.")
            code = 1
        finally:
            garder_trajets(code_ear)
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
    code_ear = Path(os.environ["CODE_EAR"]).resolve()
    if "--interrompu" in sys.argv[1:]:
        try:
            garder_trajets(code_ear)
        except (OSError, ValueError):  # ne doit pas empêcher de prévenir la page
            traceback.print_exc()
        interrompre(depot / "demandes", demandes_au_declenchement(depot, os.environ.get("GITHUB_SHA", "")))
        publier(depot, "Calcul interrompu")  # avant tout pull, qu'un etat.json modifié bloquerait
        return 0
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
        try:
            traiter(dossier, code_ear, lancer_campagne, lambda message: publier(depot, message))
        except PublicationImpossible:
            raise
        except Exception:  # noqa: BLE001 - une demande inattendue ne doit pas bloquer les suivantes
            traceback.print_exc()
            ecrire_etat(dossier, "echec", ["Erreur technique : le calcul n'a pas pu être fait. "
                                           "Prévenez la personne qui vous a donné l'accès."],
                        debut=lire_json(dossier / "etat.json").get("debut"))
            publier(depot, f"Demande {dossier.name} : échec")
        if lire_json(dossier / "etat.json").get("etat") != "termine":
            code = 1  # l'exécution apparaît en échec dans GitHub : Timo reçoit un e-mail


if __name__ == "__main__":
    sys.exit(main())
