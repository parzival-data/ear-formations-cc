from pathlib import Path

from ear_campagne.communes import controler_tableau
from ear_campagne.referentiel import (
    InfoCommune,
    Referentiel,
    completer_depuis_geo_api,
    departement_du_code,
    enrichir,
    importer_communes_geocodees,
    info_depuis_geo_api,
)

REPONSE_AIN = [
    {
        "nom": "L'Abergement-Clémenciat",
        "code": "01001",
        "codeDepartement": "01",
        "population": 859,
        "centre": {"type": "Point", "coordinates": [4.92, 46.15]},
        "mairie": {"type": "Point", "coordinates": [4.93, 46.16]},
    },
    {
        "nom": "Ambérieu-en-Bugey",
        "code": "01004",
        "codeDepartement": "01",
        "population": 14514,
        "centre": {"type": "Point", "coordinates": [5.37, 45.96]},
    },
]


def _lecture(lignes):
    return controler_tableau(["Code commune", "Commune", "Catégorie", "Territoire EAR", "Population"], lignes)


def test_departement_du_code():
    assert departement_du_code("01001") == "01"
    assert departement_du_code("2A004") == "2A"
    assert departement_du_code("97411") == "974"


def test_mairie_puis_centre():
    mairie = info_depuis_geo_api(REPONSE_AIN[0], "2026-12-04")
    centre = info_depuis_geo_api(REPONSE_AIN[1], "2026-12-04")
    assert (mairie.longitude, mairie.latitude, mairie.source_coordonnees) == (4.93, 46.16, "mairie")
    assert (centre.longitude, centre.source_coordonnees) == (5.37, "centre")


def test_un_appel_par_departement_manquant():
    appels = []

    def faux(url):
        appels.append(url)
        return REPONSE_AIN

    referentiel = Referentiel()
    anomalies = completer_depuis_geo_api(referentiel, ["01001", "01004"], telecharger=faux, jour="j")
    assert anomalies == [] and len(appels) == 1 and "/departements/01/communes" in appels[0]
    assert completer_depuis_geo_api(referentiel, ["01001"], telecharger=faux) == []
    assert len(appels) == 1  # deja connu : pas de nouvel appel


def test_reseau_indisponible_devient_message():
    def panne(url):
        raise OSError("connexion refusée")

    anomalies = completer_depuis_geo_api(Referentiel(), ["69123"], telecharger=panne)
    assert "injoignable pour le département 69" in anomalies[0].message


def test_enrichir_sources_de_population_et_code_inconnu():
    referentiel = Referentiel(info_depuis_geo_api(e, "j") for e in REPONSE_AIN)
    lecture = _lecture(
        [
            ["01001", "L'Abergement-Clémenciat", "PC", "Nord", "860"],
            ["01004", "Amberieu", "TPC", "Sud", ""],
            ["01999", "", "PC", "Nord", ""],
        ]
    )
    enrichies, anomalies = enrichir(lecture.communes, referentiel)
    assert [(c.code_commune, c.population, c.source_population) for c in enrichies] == [
        ("01001", 860, "fichier"),
        ("01004", 14514, "geo.api.gouv.fr"),
    ]
    erreurs = [str(a) for a in anomalies if a.bloquante]
    assert erreurs == ["Ligne 4 : code 01999 inconnu : commune fusionnée ou code erroné ?"]
    assert any("nom officiel" in str(a) for a in anomalies if not a.bloquante)


def test_aller_retour_csv(tmp_path: Path):
    chemin = tmp_path / "ref" / "communes_geo.csv"
    info = InfoCommune("2A004", "Ajaccio", 41.92, 8.74, "mairie", None, "2A", "2026-12-04")
    Referentiel([info]).enregistrer(chemin)
    assert Referentiel.charger(chemin).get("2A004") == info


def test_import_communes_geocodees_du_stage():
    lignes = [
        {"insee_code": "42001", "name": "Aboën", "lat": "45.4149", "lon": "4.1305", "coord_source": "mairie",
         "population": "481", "department_code": "42", "geocode_status": "ok"},
        {"insee_code": "42002", "name": "X", "geocode_status": "error"},
    ]
    infos = importer_communes_geocodees(lignes, "2026-06-20")
    assert len(infos) == 1 and infos[0].latitude == 45.4149 and infos[0].population == 481
