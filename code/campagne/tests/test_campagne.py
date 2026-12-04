from pathlib import Path

import yaml

from ear_campagne import campagne as module
from ear_campagne.campagne import Parametres, dossier_campagne, lancer_campagne

RACINE = Path(__file__).resolve().parents[3]


def test_parametres_par_defaut_et_controle():
    p = Parametres()
    assert (p.T, p.Q, p.L, p.f, p.k, p.B) == (60, 14, 6, 50, 5, 55)
    assert Parametres(L=15).controler()  # min > max
    assert Parametres(T=0).controler()


def test_essai_suivant_sans_ecraser(tmp_path: Path):
    assert dossier_campagne(tmp_path, 2028) == tmp_path / "ear2028"
    (tmp_path / "ear2028" / "entree").mkdir(parents=True)
    assert dossier_campagne(tmp_path, 2028) == tmp_path / "ear2028" / "essai-02"
    (tmp_path / "ear2028" / "essai-02").mkdir()
    assert dossier_campagne(tmp_path, 2028) == tmp_path / "ear2028" / "essai-03"


def _fichier(tmp_path: Path, contenu: str) -> Path:
    chemin = tmp_path / "communes_ear2028.csv"
    chemin.write_text(contenu, encoding="utf-8")
    return chemin


def _referentiel(racine: Path) -> None:
    ref = racine / "campagnes" / "referentiel" / "communes_geo.csv"
    ref.parent.mkdir(parents=True)
    ref.write_text(
        "code_commune,nom_commune,latitude,longitude,source_coordonnees,population,departement,date_maj\n"
        "01001,A,46.1,4.9,mairie,860,01,j\n01004,B,45.9,5.3,mairie,14514,01,j\n",
        encoding="utf-8",
    )


def test_campagne_preparee_hors_ligne(tmp_path: Path, monkeypatch):
    racine = tmp_path / "depot"
    _referentiel(racine)
    config = racine / "code" / "optimiseur" / "config"
    config.mkdir(parents=True)
    (config / "config_ear2027.yaml").write_text(
        (RACINE / "code" / "optimiseur" / "config" / "config_ear2027.yaml").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    paires = [("01001", "01001", 0), ("01001", "01004", 31), ("01004", "01004", 0)]
    monkeypatch.setattr(module, "trajets_depuis_cache",
                        lambda communes, racine, T, hors_ligne: (paires, {"cached": 2}, []))
    messages = []
    fichier = _fichier(tmp_path, "Code commune;Catégorie;Territoire EAR\n01001;PC;Nord\n01004;TPC;Nord\n")
    code = lancer_campagne(fichier, 2028, Parametres(T=45, f=40, k=4), racine,
                           hors_ligne=True, sans_optimisation=True, afficher=messages.append)
    assert code == 0
    dossier = racine / "campagnes" / "ear2028"
    assert (dossier / "entree" / "communes_ear2028.csv").exists()
    utilisee = yaml.safe_load((dossier / "calcul" / "config_utilisee.yaml").read_text(encoding="utf-8"))
    assert utilisee["parameters"]["T"] == 45
    assert utilisee["parameters"]["formation_budgets"] == {"B": 44, "f": 40, "k": 4}
    assert Path(utilisee["inputs"]["travel_times_path"]).is_absolute()
    trajets = (dossier / "calcul" / "trajets_utilises.csv").read_text(encoding="utf-8").splitlines()
    assert trajets[0] == "code_commune_origine,code_commune_pivot,temps_minutes" and len(trajets) == 4
    communes = (dossier / "calcul" / "communes_clean.csv").read_text(encoding="utf-8").splitlines()
    assert communes[1].startswith("01001,A,PC,Nord,860,,46.1,4.9")
    assert "préparé" in (dossier / "journal.md").read_text(encoding="utf-8")


def test_campagne_arretee_sur_fichier_errone(tmp_path: Path):
    racine = tmp_path / "depot"
    _referentiel(racine)
    fichier = _fichier(tmp_path, "Code commune;Catégorie;Territoire EAR\n01999;PC;Nord\n01004;XX;Nord\n")
    messages = []
    code = lancer_campagne(fichier, 2028, Parametres(), racine, hors_ligne=True,
                           sans_optimisation=True, afficher=messages.append)
    assert code == 1
    journal = (racine / "campagnes" / "ear2028" / "journal.md").read_text(encoding="utf-8")
    assert "Ligne 3 : catégorie « XX » non reconnue" in journal
    assert not (racine / "campagnes" / "ear2028" / "calcul").exists()


def test_essai_hors_historique(tmp_path: Path, monkeypatch):
    from ear_campagne.campagne import ESSAI, etiquette
    from ear_campagne.communes import verifier_nom_fichier

    assert verifier_nom_fichier("n'importe quoi 2019.xlsx", ESSAI) == ("communes_essai.xlsx", None)
    assert etiquette(ESSAI) == "essai" and etiquette(2028) == "ear2028"
    dossier = dossier_campagne(tmp_path, ESSAI)
    assert dossier.parent == tmp_path / "essais"

    racine = tmp_path / "depot"
    _referentiel(racine)
    config = racine / "code" / "optimiseur" / "config"
    config.mkdir(parents=True)
    (config / "config_ear2027.yaml").write_text(
        (RACINE / "code" / "optimiseur" / "config" / "config_ear2027.yaml").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    monkeypatch.setattr(module, "trajets_depuis_cache",
                        lambda communes, racine, T, hors_ligne: ([("01001", "01001", 0)], {"cached": 0}, []))
    fichier = _fichier(tmp_path, "Code commune;Catégorie;Territoire EAR\n01001;PC;Nord\n")
    code = lancer_campagne(fichier, ESSAI, Parametres(), racine, hors_ligne=True,
                           sans_optimisation=True, afficher=lambda *_: None)
    assert code == 0
    assert not list((racine / "campagnes").glob("ear*"))
    (essai,) = (racine / "campagnes" / "essais").iterdir()
    assert (essai / "entree" / "communes_essai.csv").exists()


def test_cli_annee_ou_essai():
    import argparse

    import pytest

    from ear_campagne.cli import annee_ou_essai

    assert annee_ou_essai("2028") == 2028
    assert annee_ou_essai("Test") == "essai"
    with pytest.raises(argparse.ArgumentTypeError):
        annee_ou_essai("demain")
