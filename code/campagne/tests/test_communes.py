from pathlib import Path

from ear_campagne.communes import (
    controler_fichier,
    controler_tableau,
    lire_csv_texte,
    verifier_nom_fichier,
)

ENTETES = ["Code commune", "Commune", "Catégorie", "Territoire EAR 2027", "Population 2023", "Logements 2023"]


def test_fichier_valide_en_tetes_du_stage():
    lignes = [
        ["01001", "L'Abergement-Clémenciat", "PC", "Nord", "860", "381"],
        ["2A004", "Ajaccio", "tpc", "Sud", "", ""],
    ]
    resultat = controler_tableau(ENTETES, lignes)
    assert resultat.valide
    assert resultat.colonnes["code_commune"] == "Code commune"
    assert resultat.colonnes["nom_commune"] == "Commune"
    assert resultat.colonnes["territoire_EAR"] == "Territoire EAR 2027"
    premiere, seconde = resultat.communes
    assert (premiere.code_commune, premiere.population, premiere.logements) == ("01001", 860, 381)
    assert seconde.categorie == "TPC" and seconde.population is None


def test_entetes_sans_accents_ni_majuscules_et_colonnes_en_plus():
    entetes, lignes = lire_csv_texte("code_commune;CATEGORIE;territoire ear;Remarque\n01001;PC;Nord;ok\n")
    resultat = controler_tableau(entetes, lignes)
    assert resultat.valide
    assert resultat.communes[0].autres == {"Remarque": "ok"}


def test_colonne_obligatoire_absente():
    resultat = controler_tableau(["Code commune", "Catégorie"], [["01001", "PC"]])
    assert not resultat.valide
    assert "Territoire EAR" in str(resultat.erreurs[0])


def test_erreurs_par_ligne_toutes_collectees():
    lignes = [
        ["01001", "A", "PC", "Nord", "860", ""],
        ["1002", "B", "TPC", "Nord", "", ""],  # zero perdu : alerte, pas erreur
        ["01001", "C", "PC", "Nord", "", ""],  # doublon
        ["0100X", "D", "PC", "Nord", "", ""],  # code invalide
        ["01004", "E", "XX", "", "1 2a", ""],  # categorie, territoire, population
        ["", "", "", "", "", ""],  # ligne vide ignoree
    ]
    resultat = controler_tableau(ENTETES, lignes)
    messages = [str(a) for a in resultat.erreurs]
    assert any(m.startswith("Ligne 4 : code 01001 en double (déjà présent ligne 2)") for m in messages)
    assert any(m.startswith("Ligne 5 : code commune « 0100X » invalide") for m in messages)
    assert sum(m.startswith("Ligne 6 :") for m in messages) == 3
    assert [str(a) for a in resultat.alertes] == [
        "Ligne 3 : code 1002 complété en 01002 (zéro initial perdu par le tableur)"
    ]
    assert [c.code_commune for c in resultat.communes] == ["01001", "01002"]


def test_population_avec_espaces_insecables():
    resultat = controler_tableau(ENTETES, [["69123", "Lyon", "PC", "Centre", "522 250", ""]])
    assert resultat.communes[0].population == 522250


def test_nom_de_fichier():
    assert verifier_nom_fichier("communes_ear2028.ods", 2028) == ("communes_ear2028.ods", None)
    nom, alerte = verifier_nom_fichier("liste communes.xlsx", 2028)
    assert nom == "communes_ear2028.xlsx" and alerte is not None and not alerte.bloquante
    _, erreur = verifier_nom_fichier("communes_ear2027.ods", 2028)
    assert erreur is not None and erreur.bloquante and "2027" in erreur.message


def test_csv_point_virgule_et_cp1252(tmp_path: Path):
    chemin = tmp_path / "communes_ear2028.csv"
    chemin.write_bytes("Code commune;Catégorie;Territoire EAR\n01001;PC;Nord\n".encode("cp1252"))
    assert controler_fichier(chemin).valide


def test_extension_refusee(tmp_path: Path):
    chemin = tmp_path / "communes.txt"
    chemin.write_text("x")
    resultat = controler_fichier(chemin)
    assert not resultat.valide and "non accepté" in str(resultat.erreurs[0])
