"""Poids compatibles avec des préférences (conception : ``02-modele/menu-de-solutions.md``).

On n'a pas de solution « idéale » pour faire de l'apprentissage supervisé.
On a en revanche des **comparaisons** : « le SES préfère la solution A à la
solution B ». Chaque comparaison donne une inégalité linéaire sur les poids :

    somme_k w_k * f_k(A)  <  somme_k w_k * f_k(B)

(objectif à minimiser). Ce module cherche, par programmation linéaire (GLOP),
les poids qui respectent **toutes** les comparaisons avec la plus grande marge
possible ; s'il n'en existe pas, il dit lesquelles sont incompatibles.

Deux usages :

- **comparaisons par paires** du SES (fichier ``gagnant,perdant``) ;
- **optimisation inverse** : « la solution X a été retenue », donc X est
  préférée à toutes les autres solutions du menu (``--inverse X``). Appliqué à
  la solution manuelle de juin 2026, cela dit quels poids la rendent la
  meilleure, ou qu'aucun ne le fait (elle est alors dominée).

Les critères sont normalisés par leur étendue sur les solutions comparées,
pour que la marge ne dépende pas des unités.
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ortools.linear_solver import pywraplp

CRITERES = ("trajet_min_x_cc", "eligibilite", "mixite", "sessions", "temps_max_min")

LIBELLES = {
    "trajet_min_x_cc": "minute × CC de trajet",
    "eligibilite": "point de coût de pivot",
    "mixite": "CC TPC en session PC",
    "sessions": "session ouverte",
    "temps_max_min": "minute de pire trajet",
}

# Correspondance avec les poids du modèle actuel : w_t, w_e, w_m.
POIDS_MODELE = {"trajet_min_x_cc": "w_t", "eligibilite": "w_e", "mixite": "w_m"}


class ErreurPoids(ValueError):
    """Données de préférences inutilisables."""


@dataclass
class ResultatPoids:
    """Poids trouvés et diagnostic des comparaisons."""

    poids: dict[str, float]
    equivalents_trajet: dict[str, float | None]
    marge: float
    respectees: list[tuple[str, str]] = field(default_factory=list)
    violees: list[tuple[str, str]] = field(default_factory=list)
    criteres_constants: list[str] = field(default_factory=list)
    intervalles: dict[str, tuple[float, float | None]] = field(default_factory=dict)

    @property
    def coherent(self) -> bool:
        """Vrai si des poids positifs respectent strictement toutes les comparaisons."""

        return not self.violees and self.marge > 1e-9


def lire_menu(path: Path) -> dict[str, dict[str, float]]:
    """Lit ``menu.csv`` (commande ``menu``) : une solution par profil."""

    solutions: dict[str, dict[str, float]] = {}
    with path.open(encoding="utf-8", newline="") as handle:
        for ligne in csv.DictReader(handle):
            if ligne.get("sessions") in (None, ""):
                continue
            solutions[ligne["profil"]] = {c: float(ligne[c]) for c in CRITERES}
    return solutions


def lire_evaluation(path: Path) -> tuple[str, dict[str, float]]:
    """Lit un ``evaluation_*.json`` (commande ``evaluate``), par ex. la solution manuelle de juin."""

    data = json.loads(path.read_text(encoding="utf-8"))
    ind, obj = data["indicators"], data["objective"]
    valeurs = {
        "trajet_min_x_cc": obj["trajet_minutes_x_cc"],
        "eligibilite": obj["eligibilite"],
        "mixite": obj["mixite_cc_tpc_en_session_pc"],
        "sessions": ind["sessions"],
        "temps_max_min": ind["temps_max_min"],
    }
    return data["name"], {k: float(v) for k, v in valeurs.items()}


def lire_preferences(path: Path) -> list[tuple[str, str]]:
    """Lit un CSV ``gagnant,perdant`` (une comparaison par ligne, lignes ``#`` ignorées)."""

    paires = []
    with path.open(encoding="utf-8", newline="") as handle:
        for ligne in csv.reader(handle):
            if not ligne or ligne[0].strip().startswith("#") or ligne[0].strip() == "gagnant":
                continue
            if len(ligne) < 2:
                raise ErreurPoids(f"Ligne incomplète dans {path} : {ligne}")
            paires.append((ligne[0].strip(), ligne[1].strip()))
    return paires


def preferences_inverses(retenue: str, solutions: dict[str, dict[str, float]]) -> list[tuple[str, str]]:
    """Optimisation inverse : la solution retenue est préférée à toutes les autres."""

    if retenue not in solutions:
        raise ErreurPoids(f"Solution retenue inconnue : {retenue}. Connues : {', '.join(solutions)}.")
    return [(retenue, autre) for autre in solutions if autre != retenue]


def poids_compatibles(
    solutions: dict[str, dict[str, float]],
    preferences: list[tuple[str, str]],
    criteres: tuple[str, ...] = CRITERES,
    penalite: float = 10.0,
    part_min: float = 0.01,
) -> ResultatPoids:
    """Cherche des poids >= 0 qui respectent les comparaisons avec la plus grande marge.

    Programme linéaire : variables u_k >= 0 (poids sur critères normalisés),
    somme u_k = 1, marge m libre, écarts s_p >= 0 ;
    pour chaque comparaison A > B : somme_k u_k (f_k(B) - f_k(A)) / étendue_k + s_p >= m ;
    maximiser m - penalite * somme s_p. Chaque critère garde au moins
    ``part_min`` du poids total (tous les critères comptent un peu), sinon la
    marge maximale pousse vers des poids extrêmes.

    Si les comparaisons sont cohérentes, ``intervalles`` donne pour chaque
    critère la plage de valeurs (en minutes × CC) compatible avec toutes les
    comparaisons : c'est ce que les préférences disent vraiment des poids.
    """

    if not preferences:
        raise ErreurPoids("Aucune comparaison : rien à apprendre.")
    for a, b in preferences:
        for nom in (a, b):
            if nom not in solutions:
                raise ErreurPoids(f"Solution inconnue dans les comparaisons : {nom}.")
    noms = sorted({n for p in preferences for n in p})
    etendue = {}
    constants = []
    for c in criteres:
        valeurs = [solutions[n][c] for n in noms]
        e = max(valeurs) - min(valeurs)
        if e <= 0:
            constants.append(c)
        else:
            etendue[c] = e
    actifs = [c for c in criteres if c in etendue]
    if not actifs:
        raise ErreurPoids("Toutes les solutions comparées ont les mêmes valeurs : aucun poids ne les départage.")

    lp = pywraplp.Solver.CreateSolver("GLOP")
    plancher = min(part_min, 1.0 / len(actifs))
    u = {c: lp.NumVar(plancher, 1.0, f"u_{c}") for c in actifs}
    marge = lp.NumVar(-1.0, 1.0, "marge")
    ecarts = []
    lp.Add(sum(u.values()) == 1)
    for i, (a, b) in enumerate(preferences):
        s = lp.NumVar(0.0, lp.infinity(), f"s_{i}")
        ecarts.append(s)
        lp.Add(sum(u[c] * (solutions[b][c] - solutions[a][c]) / etendue[c] for c in actifs) + s >= marge)
    lp.Maximize(marge - penalite * sum(ecarts))
    if lp.Solve() != pywraplp.Solver.OPTIMAL:
        raise ErreurPoids("Le programme linéaire n'a pas de solution optimale.")

    poids = {c: (u[c].solution_value() / etendue[c] if c in u else 0.0) for c in criteres}
    respectees, violees = [], []
    for a, b in preferences:
        ecart = sum(poids[c] * (solutions[b][c] - solutions[a][c]) for c in criteres)
        (respectees if ecart > 1e-12 else violees).append((a, b))
    reference = poids.get("trajet_min_x_cc", 0.0)
    equivalents = {c: (round(poids[c] / reference, 4) if reference > 0 else None) for c in criteres}
    resultat = ResultatPoids(
        poids=poids,
        equivalents_trajet=equivalents,
        marge=round(marge.solution_value(), 6),
        respectees=respectees,
        violees=violees,
        criteres_constants=constants,
    )
    if resultat.coherent and "trajet_min_x_cc" in actifs:
        resultat.intervalles = _intervalles(solutions, preferences, actifs)
    return resultat


def _intervalles(
    solutions: dict[str, dict[str, float]], preferences: list[tuple[str, str]], actifs: list[str]
) -> dict[str, tuple[float, float | None]]:
    """Plage de chaque poids (w_trajet = 1) compatible avec toutes les comparaisons (non strictes)."""

    plages: dict[str, tuple[float, float | None]] = {}
    for cible in actifs:
        if cible == "trajet_min_x_cc":
            continue
        bornes: list[float | None] = []
        for sens in ("min", "max"):
            lp = pywraplp.Solver.CreateSolver("GLOP")
            w = {c: lp.NumVar(0.0, lp.infinity(), f"w_{c}") for c in actifs}
            lp.Add(w["trajet_min_x_cc"] == 1)
            for a, b in preferences:
                lp.Add(sum(w[c] * (solutions[b][c] - solutions[a][c]) for c in actifs) >= 0)
            (lp.Minimize if sens == "min" else lp.Maximize)(w[cible])
            statut = lp.Solve()
            if statut == pywraplp.Solver.OPTIMAL:
                bornes.append(round(w[cible].solution_value(), 4))
            else:
                bornes.append(None)  # non borné : les comparaisons ne limitent pas ce poids
        plages[cible] = (bornes[0] or 0.0, bornes[1])
    return plages


def ecrire_poids(
    resultat: ResultatPoids, solutions: dict[str, dict[str, float]], dossier: Path, poids_actuels: dict[str, float]
) -> Path:
    """Écrit ``poids.md`` : poids trouvés, équivalence en minutes × CC, comparaisons."""

    dossier.mkdir(parents=True, exist_ok=True)
    w_t = poids_actuels.get("w_t") or 1.0
    lignes = [
        "# Poids compatibles avec les préférences",
        "",
        "Méthode : `02-modele/menu-de-solutions.md` (programmation linéaire sur les comparaisons).",
        "",
        "Verdict : "
        + (
            f"**cohérent** (marge {resultat.marge})."
            if resultat.coherent
            else "**incohérent** : aucun jeu de poids positifs ne respecte toutes les comparaisons "
            "(voir les comparaisons non respectées)."
        ),
        "",
        "| Critère | Vaut (en minutes × CC) | Poids actuel du modèle (en minutes × CC) |",
        "|---|---|---|",
    ]
    for c in CRITERES:
        eq = resultat.equivalents_trajet.get(c)
        actuel = POIDS_MODELE.get(c)
        actuel_txt = f"{poids_actuels[actuel] / w_t:g}" if actuel and actuel in poids_actuels else "pas dans l'objectif"
        lignes.append(f"| 1 {LIBELLES[c]} | {eq if eq is not None else '–'} | {actuel_txt} |")
    if resultat.intervalles:
        lignes += [
            "",
            "Plage compatible avec **toutes** les comparaisons (1 minute × CC = 1) :",
            "",
        ]
        for c, (bas, haut) in resultat.intervalles.items():
            haut_txt = "l'infini" if haut is None else f"{haut:g}"
            lignes.append(f"- 1 {LIBELLES[c]} : entre {bas:g} et {haut_txt} minutes × CC")
    if resultat.criteres_constants:
        lignes += ["", f"Critères identiques sur toutes les solutions (non appris) : {', '.join(resultat.criteres_constants)}."]
    lignes += ["", "## Comparaisons", "", "| Préférée | à | Respectée |", "|---|---|---|"]
    for a, b in resultat.respectees:
        lignes.append(f"| {a} | {b} | oui |")
    for a, b in resultat.violees:
        lignes.append(f"| {a} | {b} | **non** |")
    lignes += [
        "",
        "Les poids ne sont déterminés qu'à un facteur près, et seulement dans la mesure où les comparaisons "
        "les contraignent : avec peu de comparaisons, beaucoup de poids conviennent ; la marge maximale en "
        "choisit un. Plus le SES compare de paires bien choisies, plus l'intervalle se resserre.",
        "",
        "## Solutions",
        "",
        "| Solution | " + " | ".join(CRITERES) + " |",
        "|---|" + "---|" * len(CRITERES),
    ]
    for nom, valeurs in solutions.items():
        lignes.append(f"| {nom} | " + " | ".join(f"{valeurs[c]:g}" for c in CRITERES) + " |")
    chemin = dossier / "poids.md"
    chemin.write_text("\n".join(lignes) + "\n", encoding="utf-8")
    return chemin


def resultat_en_dict(resultat: ResultatPoids) -> dict[str, Any]:
    """Version JSON du résultat."""

    return {
        "coherent": resultat.coherent,
        "marge": resultat.marge,
        "poids": resultat.poids,
        "equivalents_minutes_x_cc": resultat.equivalents_trajet,
        "respectees": resultat.respectees,
        "violees": resultat.violees,
        "criteres_constants": resultat.criteres_constants,
        "intervalles_minutes_x_cc": resultat.intervalles,
    }
