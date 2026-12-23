"""Tests de l'action du dépôt des calculs : python -m pytest code/calcul-en-ligne/tests (ear_campagne installé)."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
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
    ({"regles": {"T": 50, "Q": 5, "L": 6, "f": 40, "k": 5}}, "minimum de coordonnateurs"),
    ({"regles": {"T": "50", "Q": 14, "L": 6, "f": 40, "k": 5}}, "« Trajet maximal » doit être un nombre entier compris entre 5 et 240 minutes"),
    ({"regles": {"T": True, "Q": 14, "L": 6, "f": 40, "k": 5}}, "« Trajet maximal » doit être un nombre entier compris entre 5 et 240 minutes"),
    ({"lieux_imposes": "01001"}, "lieux imposés"),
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


ENTETE = "origine,destination,minutes,km,date_calcul,source\n"


def ligne(origine: str) -> str:
    return f"{origine},01002,12.5,9.0,2026-12-22T10:00:00+00:00,ign-geoplateforme/bdtopo-osrm/car/fastest\n"


@pytest.fixture
def cache(tmp_path) -> Path:
    chemin = tmp_path / "campagnes" / "trajets" / "cache_trajets.csv"
    chemin.parent.mkdir(parents=True)
    chemin.write_text(ENTETE + ligne("ancien"))
    return chemin


def test_trajets_calcules_gardes_pour_la_demande_suivante(tmp_path, cache):
    gardes = cache.parent / "region" / "cache_en_ligne.csv"
    executer.marquer_trajets(tmp_path)
    executer.garder_trajets(tmp_path)
    assert not gardes.exists()
    for neuf in ("neuf", "encore"):
        executer.marquer_trajets(tmp_path)
        with cache.open("a") as f:
            f.write(ligne(neuf))
        executer.garder_trajets(tmp_path)
        executer.garder_trajets(tmp_path)  # étape « --interrompu » après un calcul normal : pas de doublon
    assert gardes.read_text() == ENTETE + ligne("neuf") + ligne("encore")


def test_trajets_sans_cache_au_depart_ni_ligne_coupee(tmp_path):
    """L'en-tête recopié comme un trajet rendrait le cache illisible pour tous les calculs suivants."""

    cache = tmp_path / "campagnes" / "trajets" / "cache_trajets.csv"
    executer.marquer_trajets(tmp_path)
    cache.write_text(ENTETE + ligne("neuf") + "coupe,010")
    executer.garder_trajets(tmp_path)
    assert (cache.parent / "region" / "cache_en_ligne.csv").read_text() == ENTETE + ligne("neuf")


def git(*args: str, cwd: Path) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def depots(tmp_path, monkeypatch) -> tuple[Path, Path]:
    """Dépôt des calculs : un dépôt nu (GitHub) et le clone de l'action."""

    for cle, valeur in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t",
                        "GIT_COMMITTER_EMAIL": "t@example.com", "GIT_CONFIG_GLOBAL": os.devnull}.items():
        monkeypatch.setenv(cle, valeur)
    nu, clone = tmp_path / "github.git", tmp_path / "depot"
    git("init", "-q", "--bare", "-b", "main", str(nu), cwd=tmp_path)
    git("clone", "-q", str(nu), str(clone), cwd=tmp_path)
    git("checkout", "-q", "-B", "main", cwd=clone)
    demande(clone)
    git("add", ".", cwd=clone)
    git("commit", "-q", "-m", "demande", cwd=clone)
    git("push", "-q", "-u", "origin", "main", cwd=clone)
    monkeypatch.setenv("GITHUB_WORKSPACE", str(clone))
    monkeypatch.setenv("CODE_EAR", str(tmp_path / "code-ear"))
    monkeypatch.setenv("GITHUB_SHA", git("rev-parse", "HEAD", cwd=clone))
    monkeypatch.setattr(executer.time, "sleep", lambda s: None)
    monkeypatch.setattr(sys, "argv", ["executer.py", "--interrompu"])
    return nu, clone


def etat_publie(nu: Path, ident: str = ID) -> dict:
    return json.loads(git("show", f"main:demandes/{ident}/etat.json", cwd=nu))


def test_processus_tue_trajets_gardes_et_page_prevenue(tmp_path, depots):
    nu, clone = depots
    code_ear = tmp_path / "code-ear"
    cache = code_ear / "campagnes" / "trajets" / "cache_trajets.csv"
    cache.parent.mkdir(parents=True)
    cache.write_text(ENTETE + ligne("ancien"))
    programme = f"""
import importlib.util, os, signal, pathlib
spec = importlib.util.spec_from_file_location("executer", {str(CHEMIN)!r})
e = importlib.util.module_from_spec(spec); spec.loader.exec_module(e)
def lancer(*a, **k):
    with open({str(cache)!r}, "a") as f:
        f.write({ligne("neuf")!r}); f.flush()
        os.kill(os.getpid(), signal.SIGKILL)
depot = pathlib.Path({str(clone)!r})
e.traiter(depot / "demandes" / {ID!r}, pathlib.Path({str(code_ear)!r}), lancer, lambda m: e.publier(depot, m))
"""
    assert subprocess.run([sys.executable, "-c", programme]).returncode == -9
    assert etat_publie(nu)["etat"] == "en_cours"
    assert executer.main() == 0
    assert (cache.parent / "region" / "cache_en_ligne.csv").read_text() == ENTETE + ligne("neuf")
    assert etat_publie(nu)["etat"] == "echec" and "interrompu" in etat_publie(nu)["messages"][0]


def test_installation_en_echec_ne_laisse_pas_en_attente(depots, tmp_path):
    nu, clone = depots
    autre = "22222222-2222-4222-8222-222222222222"
    page = tmp_path / "page"  # une demande arrive entre-temps : elle a sa propre exécution
    git("clone", "-q", str(nu), str(page), cwd=tmp_path)
    demande(page, autre)
    git("add", ".", cwd=page)
    git("commit", "-q", "-m", "autre", cwd=page)
    git("push", "-q", cwd=page)
    assert executer.main() == 0
    assert etat_publie(nu)["etat"] == "echec" and "pas pu démarrer" in etat_publie(nu)["messages"][0]
    git("pull", "-q", cwd=clone)
    assert executer.main() == 0
    assert not (clone / "demandes" / autre / "etat.json").exists()


def test_resultat_reste_local_pousse_en_fin_d_execution(depots):
    nu, clone = depots
    dossier = clone / "demandes" / ID
    git("remote", "set-url", "origin", str(nu) + "-absent", cwd=clone)
    executer.ecrire_etat(dossier, "termine", ["Terminé"], debut="2026-12-22T10:00:00+00:00")
    with pytest.raises(executer.PublicationImpossible):
        executer.publier(clone, "terminée")
    git("remote", "set-url", "origin", str(nu), cwd=clone)
    assert executer.main() == 0
    assert etat_publie(nu)["etat"] == "termine"


def test_demande_mal_formee_ne_bloque_pas_les_autres(depots, monkeypatch):
    import ear_campagne.campagne
    nu, clone = depots
    mauvaises = {"33333333-3333-4333-8333-333333333333": "[1]", "44444444-4444-4444-8444-444444444444": '{"cree": 3}',
                 "55555555-5555-4555-8555-555555555555": "[" * 200_000}
    for ident, corps in mauvaises.items():
        (demande(clone, ident) / "demande.json").write_text(corps)
    for debut in (12, "2026-12-22T10:00:00", [1]):  # ni nombre, ni date sans fuseau, ni liste
        executer.ecrire_etat(clone / "demandes" / ID, ["liste"], [], debut=debut)
        assert executer.deja_lances(clone / "demandes", datetime.now(UTC)) == 0
        assert executer.interrompre(clone / "demandes") == []
    executer.publier(clone, "demandes")
    monkeypatch.setattr(ear_campagne.campagne, "lancer_campagne", faux_lancer(0))
    monkeypatch.setattr(sys, "argv", ["executer.py"])
    assert executer.main() == 1
    assert etat_publie(nu)["etat"] == "termine"
    assert {etat_publie(nu, i)["etat"] for i in mauvaises} == {"refuse"}


def test_erreur_inattendue_isolee(depots, monkeypatch):
    nu, _ = depots

    def panne(*args):
        raise KeyError("imprévu")
    monkeypatch.setattr(executer, "controler", panne)
    monkeypatch.setattr(sys, "argv", ["executer.py"])
    assert executer.main() == 1
    assert etat_publie(nu)["etat"] == "echec" and "Erreur technique" in etat_publie(nu)["messages"][0]


def test_calcul_interrompu_passe_en_echec(tmp_path):
    dossier = demande(tmp_path)
    assert executer.interrompre(tmp_path / "demandes") == []  # pas encore commencée : reste à traiter
    executer.ecrire_etat(dossier, "en_cours", ["Calcul en cours…"], debut="2026-12-22T10:00:00+00:00")
    assert executer.interrompre(tmp_path / "demandes") == [dossier]
    etat = json.loads((dossier / "etat.json").read_text())
    assert etat["etat"] == "echec" and "interrompu" in etat["messages"][0] and etat["debut"]
