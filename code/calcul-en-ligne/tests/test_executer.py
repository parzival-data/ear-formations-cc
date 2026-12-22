"""Tests de l'action du dépôt des calculs : python -m pytest code/calcul-en-ligne/tests (ear_campagne installé)."""

from __future__ import annotations

import importlib.util
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

CHEMIN = Path(__file__).resolve().parents[1] / "depot-calculs" / "executer.py"
SPEC = importlib.util.spec_from_file_location("executer", CHEMIN)
executer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(executer)

ID = "0b6c1f3e-2a4d-4c8e-9f10-123456789abc"
ANNEE = datetime.now(UTC).year + 1


def demande(racine: Path, ident: str = ID, *, annee=ANNEE, regles=None, fichier="communes_ear{a}.csv",
            contenu=b"Code commune;Commune;Categorie\n01001;A;PC\n", cree="2026-12-22T10:00:00Z", **autres) -> Path:
    dossier = racine / "demandes" / ident
    dossier.mkdir(parents=True)
    corps = {"annee": annee, "regles": regles or {"T": 50, "Q": 14, "L": 6, "f": 40, "k": 5},
             "remarque": "", "cree": cree, **autres}
    (dossier / "demande.json").write_text(json.dumps(corps))
    if fichier:
        (dossier / fichier.format(a=annee)).write_bytes(contenu)
    return dossier


def faux_lancer(code_retour: int):
    def lancer(fichier, annee, parametres, racine, *, campagnes, afficher):
        assert parametres.T == 50 and parametres.f == 40
        sortie = campagnes / f"ear{annee}"
        (sortie / "resultats").mkdir(parents=True)
        if code_retour == 0:
            (sortie / "resultats" / f"repartition_ear{annee}.xlsx").write_bytes(b"xlsx")
            (sortie / "resultats" / f"carte_ear{annee}.html").write_text("<html></html>")
        (sortie / "journal.md").write_text("## journal\n")
        afficher("1/3 Fichier accepté : 1 communes (1 PC, 0 TPC)")
        return code_retour
    return lancer


def test_calcul_reussi(tmp_path):
    dossier = demande(tmp_path)
    publies = []
    executer.traiter(dossier, tmp_path, faux_lancer(0), publies.append)
    etat = json.loads((dossier / "etat.json").read_text())
    assert etat["etat"] == "termine" and etat["debut"]
    assert "1/3 Fichier accepté" in etat["messages"][0]
    assert sorted(p.name for p in (dossier / "resultats").iterdir()) == [
        f"carte_ear{ANNEE}.html", "journal.md", f"repartition_ear{ANNEE}.xlsx"]
    assert len(publies) == 2  # « en cours » publié avant le calcul, puis l'état final


def test_lieux_imposes_transmis(tmp_path):
    recus = []

    def lancer(fichier, annee, parametres, racine, *, campagnes, afficher):
        recus.extend(str(lieu) for lieu in parametres.lieux_imposes)
        return 1
    lieux = [{"code": "01001", "type": None}, {"code": "2A004", "type": "TPC"}, {"code": "01001", "type": None}]
    executer.traiter(demande(tmp_path, lieux_imposes=lieux), tmp_path, lancer, lambda m: None)
    assert recus == ["01001", "2A004:TPC"]


def test_calcul_arrete(tmp_path):
    dossier = demande(tmp_path)
    executer.traiter(dossier, tmp_path, faux_lancer(1), lambda m: None)
    assert json.loads((dossier / "etat.json").read_text())["etat"] == "echec"
    assert [p.name for p in (dossier / "resultats").iterdir()] == ["journal.md"]


def test_panne_du_calcul_signalee(tmp_path):
    def panne(*args, **kwargs):
        raise RuntimeError("boum")
    dossier = demande(tmp_path)
    executer.traiter(dossier, tmp_path, panne, lambda m: None)
    etat = json.loads((dossier / "etat.json").read_text())
    assert etat["etat"] == "echec" and "Erreur technique" in " ".join(etat["messages"])


@pytest.mark.parametrize("options, motif", [
    ({"annee": 1990}, "année"),
    ({"annee": "2028x"}, "année"),
    ({"regles": {"T": 50, "Q": 5, "L": 6, "f": 40, "k": 5}}, "minimum"),
    ({"regles": {"T": "50", "Q": 14, "L": 6, "f": 40, "k": 5}}, "règle T"),
    ({"regles": {"T": True, "Q": 14, "L": 6, "f": 40, "k": 5}}, "règle T"),
    ({"lieux_imposes": "01001"}, "lieux"),
    ({"lieux_imposes": [{"code": "../x", "type": None}]}, "lieu"),
    ({"lieux_imposes": [{"code": "01001", "type": "XX"}]}, "lieu"),
    ({"fichier": "communes.exe"}, "fichier"),
    ({"fichier": None}, "fichier"),
    ({"contenu": b""}, "vide"),
])
def test_demandes_refusees(tmp_path, options, motif):
    dossier = demande(tmp_path, **options)
    executer.traiter(dossier, tmp_path, faux_lancer(0), lambda m: None)
    etat = json.loads((dossier / "etat.json").read_text())
    assert etat["etat"] == "refuse" and motif in etat["messages"][0]
    assert not (dossier / "resultats").exists()


def test_a_traiter_ignore_les_etats_finaux_et_les_noms_invalides(tmp_path):
    vieille = demande(tmp_path, "11111111-1111-4111-8111-111111111111", cree="2026-12-01T00:00:00Z")
    demande(tmp_path, "22222222-2222-4222-8222-222222222222", cree="2026-12-02T00:00:00Z")
    finie = demande(tmp_path, "33333333-3333-4333-8333-333333333333")
    executer.ecrire_etat(finie, "termine", [])
    (tmp_path / "demandes" / "..pirate").mkdir()
    noms = [d.name for d in executer.a_traiter(tmp_path / "demandes")]
    assert noms == [vieille.name, "22222222-2222-4222-8222-222222222222"]


def test_limite_par_24_heures(tmp_path):
    for i in range(3):
        d = demande(tmp_path, f"{i}{i}{i}{i}{i}{i}{i}{i}-1111-4111-8111-111111111111")
        debut = (datetime.now(UTC) - timedelta(hours=30 if i == 0 else 2)).isoformat()
        executer.ecrire_etat(d, "termine", [], debut=debut)
    assert executer.deja_lances(tmp_path / "demandes", datetime.now(UTC) - timedelta(days=1)) == 2


def test_messages_sans_chemin_de_la_machine():
    assert executer.nettoyer("Essai → /tmp/ear-x/campagnes/essais/1") == "Essai"
    assert executer.nettoyer("Terminé en 20.1 min. Résultats : /tmp/ear-x/campagnes/essais/1/resultats") == "Terminé en 20.1 min"
    assert executer.nettoyer("3/3 Optimisation en cours (journal : calcul/optimiseur.log)…") == "3/3 Optimisation en cours…"


def test_trajets_calcules_gardes_pour_la_demande_suivante(tmp_path):
    trajets = tmp_path / "campagnes" / "trajets"
    trajets.mkdir(parents=True)
    cache = trajets / "cache_trajets.csv"
    cache.write_text("entete\nancien\n")
    executer.garder_trajets(tmp_path, executer.compter_lignes(cache))
    assert not (trajets / "region").exists()
    cache.write_text("entete\nancien\nneuf\n")
    executer.garder_trajets(tmp_path, 2)
    cache.write_text("entete\nancien\nneuf\nencore\n")
    executer.garder_trajets(tmp_path, 3)
    assert (trajets / "region" / "cache_en_ligne.csv").read_text() == "entete\nneuf\nencore\n"


def test_calcul_interrompu_passe_en_echec(tmp_path):
    dossier = demande(tmp_path)
    assert executer.interrompre(tmp_path / "demandes") == []  # pas encore commencée : reste à traiter
    executer.ecrire_etat(dossier, "en_cours", ["Calcul en cours…"], debut="2026-12-22T10:00:00+00:00")
    assert executer.interrompre(tmp_path / "demandes") == [dossier]
    etat = json.loads((dossier / "etat.json").read_text())
    assert etat["etat"] == "echec" and "interrompu" in etat["messages"][0] and etat["debut"]
