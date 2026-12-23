import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from ear_campagne import campagne as module
from ear_campagne.campagne import Parametres, dossier_campagne, lancer_campagne
from ear_campagne.referentiel import CommuneEnrichie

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
                        lambda *a, **k: (paires, {"cached": 2}, []))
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
                        lambda *a, **k: ([("01001", "01001", 0)], {"cached": 0}, []))
    fichier = _fichier(tmp_path, "Code commune;Catégorie;Territoire EAR\n01001;PC;Nord\n")
    code = lancer_campagne(fichier, ESSAI, Parametres(), racine, hors_ligne=True,
                           sans_optimisation=True, afficher=lambda *_: None)
    assert code == 0
    assert not list((racine / "campagnes").glob("ear*"))
    (essai,) = (racine / "campagnes" / "essais").iterdir()
    assert (essai / "entree" / "communes_essai.csv").exists()


def test_cli_annee_ou_essai():
    import argparse

    from ear_campagne.cli import annee_ou_essai

    assert annee_ou_essai("2028") == 2028
    assert annee_ou_essai("Test") == "essai"
    with pytest.raises(argparse.ArgumentTypeError):
        annee_ou_essai("demain")


def _depot_trajets(racine: Path) -> None:
    (racine / "code" / "temps-trajet" / "config").mkdir(parents=True)
    (racine / "code" / "temps-trajet" / "config" / "settings.yml").write_text(
        (RACINE / "code" / "temps-trajet" / "config" / "settings.yml").read_text(encoding="utf-8"), encoding="utf-8")
    trajets = racine / "campagnes" / "trajets"
    (trajets / "region").mkdir(parents=True)
    source = f"{datetime.now(UTC).isoformat()},ign-geoplateforme/bdtopo-osrm/car/fastest\n"
    entete = "origine,destination,minutes,km,date_calcul,source\n"
    (trajets / "cache_trajets.csv").write_text(entete + "01001,01002,10.2,8," + source)
    (trajets / "region" / "cache_01.csv").write_text(entete + "01002,01001,11.5,8," + source)
    page = racine / "web" / "donnees" / "trajets"
    page.mkdir(parents=True)
    (page.parent / "communes.json").write_text(json.dumps([{"code": c} for c in ("01001", "01002", "01003")]))
    (page / "01.json").write_text(json.dumps(
        {"departement": "01", "paires": [0, 1, 99, 0, 2, 20, 2, 0, 21, 1, 2, 121, 2, 1, 50]}))


def test_trajets_du_cache_du_precalcul_et_de_la_page(tmp_path: Path):
    """Les trois sources servent, le cache l'emporte, et rien n'est redemandé à l'IGN."""

    _depot_trajets(tmp_path)
    communes = [CommuneEnrichie(ligne=i, code_commune=f"0100{i}", nom_commune="X", categorie="PC", territoire_EAR="N",
                                population=900, source_population="fichier", logements=None,
                                source_coordonnees="mairie", latitude=46.0 + i / 100, longitude=5.0)
                for i in (1, 2, 3)]
    paires, rapport, anomalies = module.trajets_depuis_cache(communes, tmp_path, 60, hors_ligne=True)
    assert anomalies == [] and rapport["missing_or_expired"] == 0
    assert [p for p in paires if p[0] != p[1]] == [
        ("01001", "01002", 11), ("01001", "01003", 20), ("01002", "01001", 12), ("01003", "01001", 21), ("01003", "01002", 50)]
    # Au-delà de 120 min, la page dit seulement « trop long » : la paire est à demander.
    assert module.trajets_depuis_cache(communes, tmp_path, 150, hors_ligne=True)[1]["missing_or_expired"] == 1
    # Avec un plafond plus haut que T, « trop long » (121) n'est jamais pris pour une durée.
    longues = module.trajets_depuis_cache(communes, tmp_path, 60, hors_ligne=True, plafond=130)
    assert longues[0] == paires and longues[1]["missing_or_expired"] == 0
    courtes = module.trajets_depuis_cache(communes, tmp_path, 20, hors_ligne=True, plafond=21)[0]
    assert ("01003", "01001", 21) in courtes and ("01003", "01002", 50) not in courtes


def test_assouplissements_en_clair(tmp_path: Path):
    assert module.lire_assouplissements(tmp_path) == (None, [])
    journal = tmp_path / "optimiseur" / "reports" / "journal_assouplissements.json"
    journal.parent.mkdir(parents=True)
    tentative = {"is_solution_accepted": False, "parameter_changes": []}
    journal.write_text(json.dumps([tentative]))
    assert module.lire_assouplissements(tmp_path) == (False, [])
    change = {"parameter": "parameters.L", "old_value": 6, "new_value": 5, "reason": ""}
    journal.write_text(json.dumps([tentative, {"is_solution_accepted": True, "parameter_changes": [change]}]))
    trouvee, regles = module.lire_assouplissements(tmp_path)
    assert trouvee and regles == ["Nombre minimal de coordonnateurs par session : 5 au lieu de 6"]


def _communes_voisines(n: int) -> list[CommuneEnrichie]:
    return [CommuneEnrichie(ligne=i, code_commune=f"0100{i}", nom_commune=f"Ville {i}", categorie="PC", territoire_EAR="N",
                            population=900, source_population="fichier", logements=None,
                            source_coordonnees="mairie", latitude=46.0 + i / 100, longitude=5.0) for i in range(1, n + 1)]


def _faux_ign(monkeypatch, statut):
    """``statut(origine, destination)`` ; renvoie la liste des paires demandées."""

    from travel_times.ign_client import IgnRouteClient
    from travel_times.models import RouteResult

    demandes = []

    def route(self, origine, destination):
        paire = (origine.insee_code, destination.insee_code)
        demandes.append(paire)
        return RouteResult(*paire, statut(*paire), duration_sec=600, distance_m=9000, resource="bdtopo-osrm")

    monkeypatch.setattr(IgnRouteClient, "route", route)
    return demandes


def test_trajet_sans_itineraire_ecarte_avec_alerte(tmp_path: Path, monkeypatch):
    """INFO-3 : une paire sans itinéraire n'arrête plus le calcul ; une panne passagère est reprise sans la redemander."""

    _depot_trajets(tmp_path)
    pannes = {("01004", "01002")}

    def statut(o, d):
        if (o, d) == ("01004", "01001"):
            return "no_path"
        if (o, d) in pannes:
            pannes.discard((o, d))
            return "timeout"
        return "ok"

    demandes = _faux_ign(monkeypatch, statut)
    paires, _, alertes = module.trajets_depuis_cache(_communes_voisines(4), tmp_path, 60, hors_ligne=False)
    assert [str(a) for a in alertes] == [
        "Aucun itinéraire trouvé entre Ville 4 (01004) et Ville 1 (01001) : ce trajet est écarté."]
    assert not alertes[0].bloquante
    assert demandes.count(("01004", "01001")) == 1 and demandes.count(("01004", "01002")) == 2
    trouvees = {p[:2] for p in paires}
    assert ("01004", "01001") not in trouvees and {("01001", "01004"), ("01004", "01002")} <= trouvees


@pytest.mark.parametrize("statut, message", [("http_error", "IGN en échec"), ("no_route", "IGN en échec"),
                                             ("no_path", "vérifier la position de")])
def test_panne_ign_ou_trop_de_trajets_ecartes_arretent(tmp_path: Path, monkeypatch, statut, message):
    _depot_trajets(tmp_path)
    monkeypatch.setattr(module, "SANS_ITINERAIRE_MAX", 2)
    _faux_ign(monkeypatch, lambda o, d: statut)
    paires, _, anomalies = module.trajets_depuis_cache(_communes_voisines(4), tmp_path, 60, hors_ligne=False)
    assert paires == [] and anomalies[0].bloquante and message in str(anomalies[0])


@pytest.mark.parametrize("remarque", ["C:\\Documents", 'dit "oui" : #1', "- a\nb: [c", "été 😀", "", "123", "null"])
def test_remarque_relisible(tmp_path: Path, remarque):
    chemin = tmp_path / "parametres.yaml"
    module.ecrire_parametres(chemin, 2028, Parametres(remarque=remarque), "communes_ear2028.csv")
    relu = yaml.safe_load(chemin.read_text(encoding="utf-8"))
    assert relu["remarque"] == remarque and relu["T"] == 60


def test_plafond_et_budget(tmp_path: Path):
    reference = module.lire_config_reference(RACINE)
    assert module.plafond_trajets(60, reference["relaxation"]) == 78
    assert module.plafond_trajets(60, {"enabled": False, "T_increase_factors": [1.3]}) == 60
    # Budget de toutes les tentatives : loin des 220 min de l'action, trajets IGN compris.
    assert reference["relaxation"]["total_time_limit_seconds"] <= 100 * 60
    for temps, budget in ((None, 5400), (60, 5400), (7200, 7200)):
        chemin = module.ecrire_config(RACINE, tmp_path, Parametres(), tmp_path / "c", tmp_path / "t", temps)
        config = yaml.safe_load(chemin.read_text(encoding="utf-8"))
        assert config["relaxation"]["total_time_limit_seconds"] == budget


def _campagne_reelle(tmp_path: Path, monkeypatch, minutes_isolee: int) -> Path:
    """Six communes, dont une à ``minutes_isolee`` de toutes les autres ; le minimum L empêche de l'isoler."""

    racine = tmp_path / "depot"
    (racine / "code").mkdir(parents=True)
    (racine / "code" / "optimiseur").symlink_to(RACINE / "code" / "optimiseur")
    ref = racine / "campagnes" / "referentiel" / "communes_geo.csv"
    ref.parent.mkdir(parents=True)
    codes = [f"0100{i}" for i in range(1, 7)]
    ref.write_text("code_commune,nom_commune,latitude,longitude,source_coordonnees,population,departement,date_maj\n"
                   + "".join(f"{c},Commune {c},46.1,4.9,mairie,2000,01,j\n" for c in codes), encoding="utf-8")
    monkeypatch.setattr(module, "trajets_depuis_cache", lambda *a, plafond, **k: (
        [(a_, b, m) for a_ in codes for b in codes
         if (m := 0 if a_ == b else minutes_isolee if "01006" in (a_, b) else 20) <= plafond], {"cached": 0}, []))
    return racine


def _fichier_six(tmp_path: Path) -> Path:
    return _fichier(tmp_path, "Code commune;Catégorie;Territoire EAR\n" + "".join(f"0100{i};PC;Nord\n" for i in range(1, 7)))


def test_commune_a_63_minutes_debloquee_par_l_assouplissement(tmp_path: Path, monkeypatch):
    """MATH-2 : les trajets de 61 à 78 min arrivent jusqu'à l'optimiseur, qui assouplit T à 66."""

    racine = _campagne_reelle(tmp_path, monkeypatch, 63)
    messages = []
    code = lancer_campagne(_fichier_six(tmp_path), 2028, Parametres(L=2, f=2, k=1), racine,
                           hors_ligne=True, temps_limite=5, afficher=messages.append)
    assert code == 0, messages
    assert "  - Trajet maximal vers le lieu de formation (minutes) : 66 au lieu de 60" in messages
    assert "2/3 Temps de trajet prêts (0 nouveau trajet demandé à l'IGN)" in messages
    assert "3/3 Recherche de la meilleure répartition (environ 1 minute)…" in messages
    assert messages[-1].startswith("Terminé. Commencez par la feuille « Résumé » de l'Excel.")


def test_regles_prouvees_impossibles(tmp_path: Path, monkeypatch):
    racine = _campagne_reelle(tmp_path, monkeypatch, 200)
    messages = []
    parametres = Parametres(L=6, Q=8, f=1, k=1)
    assert lancer_campagne(_fichier_six(tmp_path), 2028, parametres, racine,
                           hors_ligne=True, temps_limite=5, afficher=messages.append) == 1
    assert "\n" + module.IMPOSSIBLE in messages


@pytest.mark.parametrize("statuts, attendu", [
    (["UNKNOWN"], module.TEMPS_INSUFFISANT),
    (["INFEASIBLE", "UNKNOWN"], module.TEMPS_INSUFFISANT_ASSOUPLI),
    (["INFEASIBLE", "NOT_RUN"], module.TEMPS_INSUFFISANT_ASSOUPLI),
    (["INFEASIBLE", "INFEASIBLE"], module.IMPOSSIBLE),
    (["MODEL_INVALID"], module.ARRET_ANORMAL),
])
def test_message_selon_la_cause(tmp_path: Path, monkeypatch, statuts, attendu):
    """MATH-1 : un temps écoulé n'est jamais présenté comme une impossibilité."""

    racine = _campagne_reelle(tmp_path, monkeypatch, 20)

    def optimiser(racine, config, calcul):
        journal = calcul / "optimiseur" / "reports" / "journal_assouplissements.json"
        journal.parent.mkdir(parents=True)
        journal.write_text(json.dumps([{"solver_status": s, "is_solution_accepted": False, "parameter_changes": []}
                                       for s in statuts]))
        return 0

    monkeypatch.setattr(module, "optimiser", optimiser)
    messages = []
    assert lancer_campagne(_fichier_six(tmp_path), 2028, Parametres(), racine, hors_ligne=True,
                           afficher=messages.append) == 1
    assert "\n" + attendu in messages
    assert attendu in (racine / "campagnes" / "ear2028" / "journal.md").read_text(encoding="utf-8")
