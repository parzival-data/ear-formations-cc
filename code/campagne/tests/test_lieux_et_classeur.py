"""Lieux imposés et classeur métier, avec le vrai optimiseur sur une petite liste."""

from pathlib import Path

import pytest
import yaml

from ear_campagne import campagne as module
from ear_campagne.campagne import Parametres, lancer_campagne
from ear_campagne.cli import construire_parseur
from ear_campagne.lieux import LieuImpose, controler_lieux, controler_portee
from ear_campagne.referentiel import CommuneEnrichie

RACINE = Path(__file__).resolve().parents[3]
REGLES = yaml.safe_load((RACINE / "code/optimiseur/config/config_ear2027.yaml").read_text(encoding="utf-8"))["parameters"]


def commune(code, categorie, population):
    return CommuneEnrichie(ligne=1, code_commune=code, nom_commune=f"Commune {code}", categorie=categorie,
                           territoire_EAR="Nord", population=population, source_population="fichier", logements=None,
                           source_coordonnees="mairie", latitude=46.0, longitude=5.0)


COMMUNES = [commune("01001", "PC", 6000), commune("01002", "PC", 900), commune("01003", "TPC", 200)]


def test_lire_un_lieu():
    assert LieuImpose.lire(" 38185:tpc ") == LieuImpose("38185", "TPC")
    assert LieuImpose.lire("2A004") == LieuImpose("2A004")
    with pytest.raises(ValueError):
        LieuImpose.lire("Grenoble")
    args = construire_parseur().parse_args(["campagne", "2028", "f.csv", "--lieu", "01001", "--lieu", "01003:TPC"])
    assert args.lieu == [LieuImpose("01001"), LieuImpose("01003", "TPC")]


@pytest.mark.parametrize("lieux, f, k, motif", [
    ([LieuImpose("99999")], 5, 5, "absente du fichier"),
    ([LieuImpose("01003", "PC")], 5, 5, "trop petite"),
    ([LieuImpose("01001", "PC"), LieuImpose("01002", "PC")], 1, 5, "2 sessions PC imposées pour 1"),
    ([LieuImpose("01001"), LieuImpose("01002")], 1, 0, "2 sessions imposées pour 1"),
])
def test_lieux_refuses(lieux, f, k, motif):
    (anomalie,) = controler_lieux(lieux, COMMUNES, REGLES, f, k)
    assert motif in str(anomalie)


def test_lieux_acceptes_et_portee():
    lieux = [LieuImpose("01001"), LieuImpose("01003")]
    assert controler_lieux(lieux, COMMUNES, REGLES, 5, 5) == []
    paires = [(c.code_commune, d, 10) for c in COMMUNES for d in ("01001", "01003")]
    assert controler_portee(lieux, COMMUNES, paires, REGLES, 60, 1) == []
    (anomalie,) = controler_portee(lieux, COMMUNES, paires, REGLES, 60, 4)  # 4 CC à 01001, 1 seul TPC à 01003
    assert "01003" in str(anomalie) and "1 coordonnateur(s) TPC" in str(anomalie)


def test_campagne_complete_avec_lieu_impose(tmp_path, monkeypatch):
    pytest.importorskip("cc_formation_optimizer")
    openpyxl = pytest.importorskip("openpyxl")
    racine = tmp_path / "depot"
    (racine / "code").mkdir(parents=True)
    (racine / "code" / "optimiseur").symlink_to(RACINE / "code" / "optimiseur")
    ref = racine / "campagnes" / "referentiel" / "communes_geo.csv"
    ref.parent.mkdir(parents=True)
    codes = [f"0100{i}" for i in range(1, 7)]
    ref.write_text("code_commune,nom_commune,latitude,longitude,source_coordonnees,population,departement,date_maj\n"
                   + "".join(f"{c},Commune {c},46.{i},4.9,mairie,{6000 if i == 0 else 300},01,j\n" for i, c in enumerate(codes)),
                   encoding="utf-8")
    fichier = tmp_path / "communes_ear2028.csv"
    fichier.write_text("Code commune;Catégorie;Territoire EAR\n" + "".join(
        f"{c};{'PC' if i < 2 else 'TPC'};{'=Nord' if i < 3 else 'Sud'}\n" for i, c in enumerate(codes)), encoding="utf-8")
    paires = [(a, b, 0 if a == b else 58 if (a, b) == ("01002", "01001") else 20) for a in codes for b in codes]
    monkeypatch.setattr(module, "trajets_depuis_cache", lambda *a, **k: (paires, {"cached": 0}, []))
    messages = []
    parametres = Parametres(L=2, f=2, k=1, lieux_imposes=[LieuImpose("01005")])
    code = lancer_campagne(fichier, 2028, parametres, racine, hors_ligne=True, temps_limite=5, afficher=messages.append)
    assert code == 0, messages
    dossier = racine / "campagnes" / "ear2028"
    assert "Lieux imposés : Commune 01005" in messages
    assert 'lieux_imposes: ["01005"]' in (dossier / "entree" / "parametres.yaml").read_text(encoding="utf-8")

    classeur = openpyxl.load_workbook(dossier / "resultats" / "repartition_ear2028.xlsx")
    assert classeur.sheetnames == ["Résumé", "Sessions", "Communes"]
    entetes, *sessions = classeur["Sessions"].iter_rows(values_only=True)
    assert len(entetes) == 13 and not any("_" in e for e in entetes)
    par_lieu = {s[2]: dict(zip(entetes, s)) for s in sessions}
    impose = par_lieu["01005"]
    assert impose["Session pour"] == "TPC" and impose["Lieu imposé"] == "oui" and "Petite commune (300" in impose["À vérifier"]
    assert "Trajet long : 58 min depuis Commune 01002" in par_lieu["01001"]["À vérifier"]
    entetes, *communes = classeur["Communes"].iter_rows(values_only=True)
    assert sorted(c[3] for c in communes) == codes
    assert sum(c[7] for c in communes) == sum(s[5] for s in sessions) == 7
    assert all(cellule.data_type != "f" for ligne in classeur["Communes"].iter_rows() for cellule in ligne)
    resume = dict(classeur["Résumé"].iter_rows(values_only=True, max_col=2))
    assert resume["Lieux imposés"] == "Commune 01005" and resume["Communes réparties"] == 6


def test_lieu_impose_impossible_arrete_avant_le_calcul(tmp_path, monkeypatch):
    racine = tmp_path / "depot"
    (racine / "code" / "optimiseur").mkdir(parents=True)
    (racine / "code" / "optimiseur" / "config").symlink_to(RACINE / "code" / "optimiseur" / "config")
    ref = racine / "campagnes" / "referentiel" / "communes_geo.csv"
    ref.parent.mkdir(parents=True)
    ref.write_text("code_commune,nom_commune,latitude,longitude,source_coordonnees,population,departement,date_maj\n"
                   "01001,A,46.1,4.9,mairie,860,01,j\n", encoding="utf-8")
    fichier = tmp_path / "communes_ear2028.csv"
    fichier.write_text("Code commune;Catégorie;Territoire EAR\n01001;PC;Nord\n", encoding="utf-8")
    monkeypatch.setattr(module, "trajets_depuis_cache", lambda *a, **k: pytest.fail("trajets demandés trop tôt"))
    messages = []
    assert lancer_campagne(fichier, 2028, Parametres(lieux_imposes=[LieuImpose("01999")]), racine,
                           hors_ligne=True, afficher=messages.append) == 1
    assert "absente du fichier" in " ".join(messages)
