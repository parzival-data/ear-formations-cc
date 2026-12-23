"""Lieux imposés et classeur métier, avec le vrai optimiseur sur une petite liste."""

import csv
import json
import re
from pathlib import Path

import pytest
import yaml

from ear_campagne import campagne as module
from ear_campagne.campagne import Parametres, lancer_campagne
from ear_campagne.classeur import _sans_autre_lieu, preparer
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
    assert sum(c[8] for c in communes) == sum(s[5] for s in sessions) == 7
    assert all(cellule.data_type != "f" for ligne in classeur["Communes"].iter_rows() for cellule in ligne)
    resume = dict(classeur["Résumé"].iter_rows(values_only=True, max_col=2))
    assert re.fullmatch(r"Calcul du \d\d/\d\d/\d{4} à \d{1,2} h \d\d", resume["Version"])
    assert "Règle non respectée" not in resume
    for c in communes:
        assert dict(zip(entetes, c))["Territoire du lieu"] == next(s[3] for s in sessions if s[0] == c[0])

    # La carte et le classeur donnent les mêmes numéros de session et les mêmes trajets moyens.
    carte = (dossier / "resultats" / "carte_ear2028.html").read_text(encoding="utf-8")
    lire = lambda nom: json.loads(re.search(rf"^const {nom} = (.*);$", carte, re.M).group(1))
    assert {(s["numero"], s["code_pivot"], s["trajet_moyen"]) for s in lire("summary")} == {(s[0], s[2], s[8]) for s in sessions}
    assert lire("globalStats")["temps_moyen_par_CC"] == resume["Trajet moyen d'un coordonnateur (min)"]
    assert resume["Lieux imposés"] == "Commune 01005" and resume["Communes réparties"] == 6


def solution(tmp_path, sessions, communes, trajets, cout_interdit=1000000000):
    """Sorties d'un calcul, écrites à la main : (lieu, type) ; (code, catégorie, population, lieu, minutes)."""

    sortie = tmp_path / "calcul" / "optimiseur"
    (sortie / "solutions").mkdir(parents=True)
    (sortie / "reports").mkdir()

    def ecrire(chemin, lignes):
        with chemin.open("w", encoding="utf-8", newline="") as f:
            table = csv.DictWriter(f, lignes[0])
            table.writeheader()
            table.writerows(lignes)

    types = dict(sessions)
    ecrire(sortie / "solutions" / "sessions.csv", [
        {"id_session": f"{code}_1", "code_pivot": code, "nom_pivot": f"Commune {code}", "type_session": genre,
         "nombre_CC": 1, "places_restantes": 0, "cout_eligibilite_pivot": cout_interdit} for code, genre in sessions])
    ecrire(sortie / "solutions" / "communes_affectees.csv", [
        {"code_commune": code, "nom_commune": f"Commune {code}", "categorie": categorie, "territoire_EAR": "Nord",
         "population": population, "nombre_CC": 1, "id_session": f"{lieu}_1", "code_pivot": lieu,
         "nom_pivot": f"Commune {lieu}", "type_session": types[lieu], "temps_trajet_minutes": minutes}
        for code, categorie, population, lieu, minutes in communes])
    ecrire(sortie.parent / "trajets_utilises.csv", [
        dict(zip(("code_commune_origine", "code_commune_pivot", "temps_minutes"), t)) for t in trajets])
    (sortie / "reports" / "statistiques_solution.json").write_text(json.dumps({"T": 60}), encoding="utf-8")
    (sortie.parent / "config_utilisee.yaml").write_text(yaml.safe_dump({"parameters": REGLES}), encoding="utf-8")
    return sortie


def test_session_pc_dans_une_commune_trop_petite(tmp_path):
    # Coût abaissé par un assouplissement : la règle demandée reste enfreinte.
    sortie = solution(tmp_path, [("A", "PC"), ("B", "TPC")],
                      [("A", "PC", 400, "A", 0), ("B", "TPC", 400, "B", 0)], [("A", "A", 0)], cout_interdit=100000)
    sessions, _, stats = preparer(sortie, [])
    remarques = {s[2]: s[-1] for s in sessions}
    assert "Règle non respectée : session PC dans une commune de moins de 500 habitants" in remarques["A"]
    assert "Petite commune" not in remarques["A"]
    assert "Règle" not in remarques["B"] and "Petite commune (400" in remarques["B"]
    assert stats["lieux_interdits"] == ["Commune A"]


def test_accueil_qui_va_ailleurs_et_salle_indispensable(tmp_path):
    # A (PC) accueille une session TPC et va en B. C peut aller en A ou en B ; D n'a que A à 60 min.
    sortie = solution(tmp_path, [("A", "TPC"), ("B", "PC")], [
        ("A", "PC", 2000, "B", 20), ("B", "PC", 2000, "B", 0), ("C", "TPC", 300, "A", 10), ("D", "TPC", 300, "A", 10),
    ], [("A", "B", 20), ("B", "A", 20), ("C", "A", 10), ("C", "B", 50), ("D", "A", 10), ("D", "B", 65)])
    sessions, _, _ = preparer(sortie, [])
    remarques = {s[2]: s[-1] for s in sessions}
    assert "Commune A va elle-même en formation à Commune B : elle est PC, cette session est réservée aux TPC" in remarques["A"]
    assert "Salle à réserver en premier : 1 commune sans autre lieu" in remarques["A"]
    # A et B sont PC : la session TPC de A ne peut pas les recevoir.
    assert "Salle à réserver en premier : 2 communes sans autre lieu" in remarques["B"]


def test_sans_autre_lieu_ignore_deux_sessions_au_meme_endroit():
    sessions = [{"code_pivot": "A", "type_session": "PC"}, {"code_pivot": "A", "type_session": "TPC"}]
    affectations = [{"code_commune": "C", "categorie": "TPC", "id_session": "A_2", "code_pivot": "A"}]
    trajets = [{"code_commune_origine": "C", "code_commune_pivot": "A", "temps_minutes": "10"}]
    assert _sans_autre_lieu(sessions, affectations, trajets, 60) == {"A_2": 1}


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
