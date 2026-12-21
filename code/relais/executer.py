#!/usr/bin/env python3
"""Côté machine du calcul en ligne (D-042) : lancé par l'action « Calcul en ligne ».

Lit la demande et le fichier auprès du relais, lance ``ear campagne`` dans un
dossier temporaire (rien n'est écrit dans le dépôt), renvoie au relais l'état,
les messages et les résultats (classeur, carte, rapport, journal).

Variables d'environnement : ``DEMANDE`` (identifiant), ``RELAIS_URL``,
``RELAIS_SECRET`` ; facultatives : ``CF_ACCESS_CLIENT_ID`` et
``CF_ACCESS_CLIENT_SECRET`` (jeton de service Cloudflare Access), ``EXECUTION``
(adresse de l'exécution GitHub, gardée pour Timo).

Le fichier des communes n'est jamais affiché : seuls les messages de
``ear campagne`` (comptes, lignes refusées) vont dans le journal de l'action,
privé, et sur la page du relais.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

RACINE = Path(__file__).resolve().parents[2]
RE_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
RE_NOM = re.compile(r"[^A-Za-z0-9_.-]")
EXTENSIONS = {".ods", ".xlsx", ".csv"}
ATTENTE_MAX_S = 180  # KV de Cloudflare : une écriture peut mettre jusqu'à une minute à être visible ailleurs.


class Relais:
    def __init__(self, url: str, secret: str, demande: str, entetes: dict[str, str] | None = None) -> None:
        self.base = f"{url.rstrip('/')}/machine/demandes/{demande}"
        self.entetes = {"Authorization": f"Bearer {secret}", "User-Agent": "ear-calcul-en-ligne", **(entetes or {})}

    def requete(self, methode: str, chemin: str = "", corps: bytes | None = None,
                type_contenu: str | None = None) -> bytes:
        entetes = dict(self.entetes)
        if type_contenu:
            entetes["Content-Type"] = type_contenu
        requete = urllib.request.Request(self.base + chemin, data=corps, method=methode, headers=entetes)
        with urllib.request.urlopen(requete, timeout=60) as reponse:
            return reponse.read()

    def lire(self, chemin: str = "", attente_max: float = ATTENTE_MAX_S) -> bytes:
        debut = time.monotonic()
        while True:
            try:
                return self.requete("GET", chemin)
            except urllib.error.HTTPError as e:
                if e.code != 404 or time.monotonic() - debut > attente_max:
                    raise
            time.sleep(10)

    def etat(self, etat: str, messages: list[str], execution: str = "") -> None:
        corps = json.dumps({"etat": etat, "messages": messages[-60:], "execution": execution}).encode()
        self.requete("POST", "/etat", corps, "application/json")

    def deposer(self, nom: str, contenu: bytes) -> None:
        self.requete("PUT", f"/resultats/{nom}", contenu, "application/octet-stream")


def nom_sur(nom: str) -> str:
    """Nom de fichier sans chemin ni caractère spécial ; extension autorisée obligatoire."""

    nom = RE_NOM.sub("_", Path(nom).name)[:100] or "communes.csv"
    if Path(nom).suffix.lower() not in EXTENSIONS:
        raise ValueError(f"extension refusée : {Path(nom).suffix or '(aucune)'}")
    return nom


def fichiers_resultats(campagnes: Path) -> list[Path]:
    """Classeur, carte et rapport de la campagne, puis son journal."""

    resultats = sorted(p for p in campagnes.rglob("resultats/*") if p.is_file())
    journaux = sorted(campagnes.rglob("journal.md"))
    return resultats + journaux[:1]


def executer(relais: Relais, execution: str = "", lancer=None) -> int:
    if lancer is None:
        from ear_campagne.campagne import lancer_campagne as lancer
    from ear_campagne.campagne import Parametres

    demande = json.loads(relais.lire())
    messages: list[str] = []

    def afficher(ligne: str) -> None:
        print(ligne, flush=True)
        messages.extend(l for l in str(ligne).splitlines() if l.strip())

    relais.etat("en_cours", ["Calcul en cours…"], execution)
    with tempfile.TemporaryDirectory(prefix="ear-") as dossier:
        dossier = Path(dossier)
        fichier = dossier / nom_sur(demande["nom_fichier"])
        fichier.write_bytes(relais.lire("/fichier"))
        regles = demande["regles"]
        parametres = Parametres(T=regles["T"], Q=regles["Q"], L=regles["L"], f=regles["f"], k=regles["k"],
                                remarque=demande.get("remarque", ""))
        campagnes = dossier / "campagnes"
        code = lancer(fichier, demande["annee"], parametres, RACINE, campagnes=campagnes, afficher=afficher)
        for chemin in fichiers_resultats(campagnes):
            relais.deposer(chemin.name, chemin.read_bytes())
        if code == 0:
            relais.etat("termine", messages, execution)
        else:
            relais.etat("echec", messages + ["Le calcul s'est arrêté : corrigez le fichier si des lignes sont "
                                             "signalées, sinon prévenez la personne qui vous a donné l'accès."],
                        execution)
    return code


def main() -> int:
    demande = os.environ.get("DEMANDE", "")
    if not RE_ID.fullmatch(demande):
        print("Identifiant de demande invalide.", file=sys.stderr)
        return 2
    entetes = {}
    if os.environ.get("CF_ACCESS_CLIENT_ID"):
        entetes = {"CF-Access-Client-Id": os.environ["CF_ACCESS_CLIENT_ID"],
                   "CF-Access-Client-Secret": os.environ.get("CF_ACCESS_CLIENT_SECRET", "")}
    relais = Relais(os.environ["RELAIS_URL"], os.environ["RELAIS_SECRET"], demande, entetes)
    execution = os.environ.get("EXECUTION", "")
    try:
        return executer(relais, execution)
    except Exception:  # noqa: BLE001 - toute panne doit être signalée sur la page
        traceback.print_exc()
        try:
            relais.etat("echec", ["Erreur technique pendant le calcul. La personne qui vous a donné l'accès "
                                  "est prévenue automatiquement."], execution)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
