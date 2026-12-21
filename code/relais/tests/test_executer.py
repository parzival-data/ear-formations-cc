"""Tests du côté machine du calcul en ligne : python -m pytest code/relais/tests (ear_campagne installé)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location("executer", Path(__file__).resolve().parents[1] / "executer.py")
executer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(executer)

ID = "0b6c1f3e-2a4d-4c8e-9f10-123456789abc"


class FauxRelais:
    def __init__(self, nom_fichier: str = "communes_ear2028.csv") -> None:
        self.demande = {"id": ID, "nom_fichier": nom_fichier, "annee": 2028, "remarque": "",
                        "regles": {"T": 50, "Q": 14, "L": 6, "f": 40, "k": 5}}
        self.etats: list[tuple[str, list[str]]] = []
        self.depots: dict[str, bytes] = {}

    def lire(self, chemin: str = "") -> bytes:
        return b"code;categorie;territoire\n01001;PC;A\n" if chemin == "/fichier" else json.dumps(self.demande).encode()

    def etat(self, etat: str, messages: list[str], execution: str = "") -> None:
        self.etats.append((etat, list(messages)))

    def deposer(self, nom: str, contenu: bytes) -> None:
        self.depots[nom] = contenu


def faux_lancer(code_retour: int):
    def lancer(fichier, annee, parametres, racine, *, campagnes, afficher):
        assert fichier.read_bytes().startswith(b"code;")
        assert parametres.T == 50 and parametres.f == 40
        dossier = campagnes / f"ear{annee}"
        (dossier / "resultats").mkdir(parents=True)
        if code_retour == 0:
            (dossier / "resultats" / f"repartition_ear{annee}.xlsx").write_bytes(b"xlsx")
            (dossier / "resultats" / f"carte_ear{annee}.html").write_text("<html></html>")
        (dossier / "journal.md").write_text("## journal\n")
        afficher("1/3 Fichier accepté : 1 communes (1 PC, 0 TPC)")
        return code_retour
    return lancer


def test_calcul_reussi_envoie_resultats_et_etat_termine():
    relais = FauxRelais()
    assert executer.executer(relais, lancer=faux_lancer(0)) == 0
    assert [e for e, _ in relais.etats] == ["en_cours", "termine"]
    assert set(relais.depots) == {"repartition_ear2028.xlsx", "carte_ear2028.html", "journal.md"}
    assert "1/3 Fichier accepté" in relais.etats[-1][1][0]


def test_calcul_arrete_passe_en_echec_avec_le_journal():
    relais = FauxRelais()
    assert executer.executer(relais, lancer=faux_lancer(1)) == 1
    assert relais.etats[-1][0] == "echec"
    assert set(relais.depots) == {"journal.md"}


@pytest.mark.parametrize("nom", ["../../etc/passwd", "communes.exe", "sans_extension"])
def test_nom_de_fichier_dangereux_refuse(nom):
    with pytest.raises(ValueError):
        executer.nom_sur(nom)


def test_nom_de_fichier_nettoye():
    assert executer.nom_sur("dossier/communes ear 2028.ods") == "communes_ear_2028.ods"


def test_identifiant_invalide_refuse(monkeypatch):
    monkeypatch.setenv("DEMANDE", "$(rm -rf /)")
    assert executer.main() == 2
