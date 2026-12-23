// Tests du moteur de la page : `node --test web/tests/`
const test = require("node:test");
const assert = require("node:assert/strict");
const M = require("../moteur.js");

const ENTETES = ["Code commune", "Commune", "Catégorie", "Territoire EAR 2027", "Population 2023", "Logements 2023"];

test("fichier valide avec les en-têtes du stage", () => {
  const r = M.controlerTableau(ENTETES, [["01001", "A", "PC", "Nord", "860", "381"], ["2A004", "B", "tpc", "Sud", "", ""]]);
  assert.equal(r.anomalies.length, 0);
  assert.deepEqual(r.communes.map((c) => [c.code, c.categorie, c.population]), [["01001", "PC", 860], ["2A004", "TPC", null]]);
});

test("erreurs par ligne, mêmes messages que Python", () => {
  const r = M.controlerTableau(ENTETES, [
    ["01001", "A", "PC", "Nord", "860", ""],
    ["1002", "B", "TPC", "Nord", "", ""],
    ["01001", "C", "PC", "Nord", "", ""],
    ["0100X", "D", "PC", "Nord", "", ""],
    ["01004", "E", "XX", "", "1 2a", ""],
  ]);
  const erreurs = r.anomalies.filter((a) => a.bloquante).map(M.texteAnomalie);
  assert.ok(erreurs.includes("Ligne 4 : code 01001 en double (déjà présent ligne 2)"));
  assert.ok(erreurs.some((m) => m.startsWith("Ligne 5 : code commune « 0100X » invalide")));
  assert.equal(erreurs.filter((m) => m.startsWith("Ligne 6 :")).length, 3);
  assert.deepEqual(r.anomalies.filter((a) => !a.bloquante).map(M.texteAnomalie), [
    "Ligne 3 : code 1002 complété en 01002 (zéro initial perdu par le tableur)",
  ]);
});

test("colonne obligatoire absente et nom de fichier", () => {
  assert.ok(M.controlerTableau(["Code commune", "Catégorie"], [["01001", "PC"]]).anomalies[0].message.includes("Territoire EAR"));
  assert.equal(M.verifierNomFichier("communes_ear2028.ods", 2028).anomalie, null);
  assert.equal(M.verifierNomFichier("liste.xlsx", 2028).anomalie.bloquante, false);
  assert.equal(M.verifierNomFichier("communes_ear2027.ods", 2028).anomalie.bloquante, true);
});

test("enrichissement : population du fichier, sinon geo.api ; code inconnu bloquant", () => {
  const ref = new Map([["01001", { nom: "A", lat: 46, lon: 5, pop: 859 }], ["01004", { nom: "B", lat: 46, lon: 5.1, pop: 14514 }]]);
  const lus = M.controlerTableau(["Code commune", "Catégorie", "Territoire EAR", "Population"], [
    ["01001", "PC", "N", "860"], ["01004", "TPC", "N", ""], ["01999", "PC", "N", ""],
  ]);
  const r = M.enrichir(lus.communes, ref);
  assert.deepEqual(r.communes.map((c) => [c.code, c.population, c.sourcePopulation]), [["01001", 860, "fichier"], ["01004", 14514, "geo.api.gouv.fr"]]);
  assert.equal(M.texteAnomalie(r.anomalies[0]), "Ligne 4 : code 01999 inconnu : commune fusionnée ou code erroné ?");
  assert.deepEqual(M.infoGeoApi({ code: "01001", nom: "A", centre: { coordinates: [4.9, 46.1] } }), { code: "01001", nom: "A", lat: 46.1, lon: 4.9, pop: null });
});

const REGLES = {
  cc_count: { threshold_population: 5000, below_or_equal: 1, above: 2 },
  pivot_slots: { M_PC: 3, M_TPC: 1 },
  objective_weights: { w_t: 100, w_e: 1000, w_m: 20 },
  eligibility_costs: { infinity: 1e9, population_bands: [{ min: 1501, max: null, e_PC: 0, e_TPC: 0 }, { min: 0, max: 1500, e_PC: 100, e_TPC: 50 }] },
  estimation: { minutes_fixes: 20, minutes_par_km: 1 },
};

function petitModele(paires, params) {
  const communes = [
    { code: "A", categorie: "PC", population: 6000, lat: 45, lon: 5, nom: "A" },
    { code: "B", categorie: "PC", population: 800, lat: 45, lon: 5.1, nom: "B" },
    { code: "C", categorie: "TPC", population: 300, lat: 45.1, lon: 5, nom: "C" },
    { code: "D", categorie: "TPC", population: 200, lat: 45.1, lon: 5.1, nom: "D" },
  ];
  const codes = communes.map((c) => c.code);
  return M.construireModele(communes, M.indexerTrajets(codes, paires), REGLES, params);
}

test("réaffectation : flot optimal, PC jamais en session TPC, commune à 2 CC entière", () => {
  // A->B 10, B->A 10, C->A 20, C->B 5, D->B 15, D->C 5 ; diagonales à 0.
  const paires = [0, 1, 10, 1, 0, 10, 2, 0, 20, 2, 1, 5, 3, 1, 15, 3, 2, 5];
  const modele = petitModele(paires, { T: 60, Q: 3, L: 1, f: 5, k: 5 });
  const r = M.reaffecter(modele, [{ id: "s1", pivot: "A", type: "PC" }, { id: "s2", pivot: "C", type: "TPC" }]);
  // A (2 CC) et B restent PC (s1, 3 CC) ; C et D en session TPC à C.
  assert.deepEqual([...r.affectation].sort(), [["A", "s1"], ["B", "s1"], ["C", "s2"], ["D", "s2"]]);
  assert.deepEqual(r.objectif, { trajet: 15, eligibilite: 50, mixite: 0, total: 51500 });
  assert.equal(r.deficits.size, 0);
});

test("proposition automatique : toutes les communes rattachées, règles respectées", () => {
  const paires = [0, 1, 10, 1, 0, 10, 2, 0, 20, 2, 1, 5, 3, 1, 15, 3, 2, 5];
  const modele = petitModele(paires, { T: 60, Q: 3, L: 1, f: 5, k: 5 });
  const { sessions, resultat } = M.proposerSessions(modele);
  assert.ok([...resultat.affectation.values()].every((s) => s !== null));
  assert.ok([...resultat.charge.values()].every((cc) => cc <= 3));
  const parId = new Map(sessions.map((s) => [s.id, s]));
  for (const [code, sid] of resultat.affectation) {
    if (modele.parCode.get(code).categorie === "PC") assert.equal(parId.get(sid).type, "PC");
  }
  // Au moins aussi bien que les sessions A (PC) et C (TPC) du test précédent.
  assert.ok(resultat.objectif.total <= 51500);
  assert.equal(resultat.alertes.length, 0);
});

test("commune nouvelle hors du cache : temps estimé à vol d'oiseau", () => {
  const modele = petitModele([0, 1, 10], { T: 60, Q: 14, L: 1, f: 5, k: 5 });
  // C et D ne sont pas dans le cache : estimation ; A et B sont connues : A->B réel.
  assert.equal(modele.tau.get("A|B"), 10);
  assert.ok(modele.tau.get("C|A") > 0 && modele.estimees > 0);
  // Estimation calée : 20 min + 1 min par km.
  assert.equal(M.estimerMinutes(30, REGLES), 50);
  assert.equal(modele.tau.get("C|A"), Math.ceil(20 + M.distanceKm({ lat: 45.1, lon: 5 }, { lat: 45, lon: 5 })));
});

test("sessions trop nombreuses et pivot interdit signalés", () => {
  const regles = { ...REGLES, eligibility_costs: { infinity: 1e9, population_bands: [{ min: 0, max: null, e_PC: 1e9, e_TPC: 0 }] } };
  const communes = [{ code: "A", categorie: "PC", population: 100, lat: 45, lon: 5, nom: "Alpha" }];
  const modele = M.construireModele(communes, M.indexerTrajets(["A"], []), regles, { T: 60, Q: 14, L: 1, f: 0, k: 0 });
  const r = M.reaffecter(modele, [{ id: "s1", pivot: "A", type: "PC" }]);
  assert.ok(r.alertes.some((a) => a.startsWith("Trop de sessions PC")));
  assert.ok(r.alertes.some((a) => a.includes("trop petite")));
});

test("année Essai : aucun contrôle du nom de fichier", () => {
  assert.deepEqual(M.verifierNomFichier("mes communes 2019.xlsx", M.ESSAI), { attendu: "communes_essai.xlsx", anomalie: null });
});

test("trajets par département : ajoutés à l'index ; paire trop longue connue, pas estimée", () => {
  const index = M.indexerTrajets(["A", "B", "C", "D"], [0, 1, 10]);
  M.ajouterTrajets(index, ["A", "B", "C", "D"], [2, 3, 121]);
  assert.equal(index.minutes.get("A|B"), 10);
  assert.equal(index.minutes.get("C|D"), 121);
  const communes = [
    { code: "C", categorie: "TPC", population: 300, lat: 45.1, lon: 5, nom: "C" },
    { code: "D", categorie: "TPC", population: 200, lat: 45.1, lon: 5.1, nom: "D" },
  ];
  const modele = M.construireModele(communes, index, REGLES, { T: 60, Q: 14, L: 1, f: 5, k: 5 });
  // C et D sont à 8 km : l'estimation dirait 28 min, mais l'IGN a calculé 121 min.
  assert.equal(modele.tau.has("C|D"), false);
  assert.equal(modele.estimes.has("C|D"), false);
});

test("contrôle de la solution : règles vérifiées une à une, niveau de qualité", () => {
  const paires = [0, 1, 10, 1, 0, 10, 2, 0, 20, 2, 1, 5, 3, 1, 15, 3, 2, 5];
  const modele = petitModele(paires, { T: 60, Q: 3, L: 1, f: 5, k: 5 });
  const bonne = M.reaffecter(modele, [{ id: "s1", pivot: "A", type: "PC" }, { id: "s2", pivot: "C", type: "TPC" }]);
  const q = M.controlerSolution(modele, bonne);
  assert.equal(q.niveau, "bonne");
  assert.ok(q.controles.every((c) => c.ok));
  assert.equal(q.objectif.total, bonne.objectif.total);
  // Répartition fabriquée à la main : B (PC) en session TPC, session trop pleine.
  const sessions = [{ id: "s2", pivot: "C", type: "TPC" }];
  const mauvaise = {
    sessions,
    affectation: new Map([["A", null], ["B", "s2"], ["C", "s2"], ["D", "s2"]]),
    objectif: null,
  };
  modele.params = { ...modele.params, Q: 2 };
  const q2 = M.controlerSolution(modele, mauvaise);
  assert.equal(q2.niveau, "a-corriger");
  const echecs = q2.controles.filter((c) => !c.ok).map((c) => c.libelle);
  assert.deepEqual(echecs, ["Chaque commune a une session", "Communes PC jamais en session TPC", "2 coordonnateurs au plus par session"]);
});

test("recherche locale : le score ne remonte jamais et le budget est respecté", () => {
  const paires = [0, 1, 10, 1, 0, 10, 2, 0, 20, 2, 1, 5, 3, 1, 15, 3, 2, 5];
  const modele = petitModele(paires, { T: 60, Q: 3, L: 1, f: 5, k: 5 });
  const { recherche } = M.proposerSessions(modele, { maxEvaluations: 5 });
  assert.ok(recherche.evaluations <= 5);
  assert.ok(recherche.scoreFinal <= recherche.scoreDepart);
  const sans = M.proposerSessions(modele, { maxEvaluations: 0 });
  assert.equal(sans.recherche.evaluations, 0);
});

test("lieu imposé : ouvert par la proposition, protégé, contrôlé ; petite commune en TPC seulement", () => {
  const regles = { ...REGLES, eligibility_costs: { infinity: 1e9, population_bands: [{ min: 500, max: null, e_PC: 0, e_TPC: 0 }, { min: 0, max: 499, e_PC: 1e9, e_TPC: 500 }] } };
  const communes = [];
  for (let i = 0; i < 24; i++) {
    communes.push({ code: `C${i}`, nom: `C${i}`, categorie: i % 3 ? "TPC" : "PC", population: i % 3 ? 300 : 2000, lat: 45 + (i % 6) * 0.05, lon: 5 + Math.floor(i / 6) * 0.05 });
  }
  const resoudre = (imposes) => {
    const modele = M.construireModele(communes, M.indexerTrajets([], []), regles, { T: 60, Q: 8, L: 3, f: 4, k: 2, imposes });
    return { modele, ...M.proposerSessions(modele) };
  };
  const libre = resoudre([]);
  assert.ok(!libre.sessions.some((s) => s.pivot === "C23"));
  const r = resoudre([{ code: "C23", type: null }, { code: "C3", type: "PC" }]);
  assert.ok(r.sessions.some((s) => s.pivot === "C23" && s.type === "TPC"));
  assert.ok(r.sessions.some((s) => s.pivot === "C3" && s.type === "PC"));
  assert.ok([...r.resultat.affectation.values()].every((s) => s !== null));
  assert.equal(r.resultat.deficits.size, 0);
  const controle = (resultat) => M.controlerSolution(r.modele, resultat).controles.find((c) => c.libelle.includes("lieu imposé"));
  assert.ok(controle(r.resultat).ok);
  const imposee = r.sessions.find((s) => s.pivot === "C23");
  assert.ok(M.estImposee(r.modele, r.sessions, imposee));
  assert.ok(!controle(M.reaffecter(r.modele, r.sessions.filter((s) => s !== imposee))).ok);
  assert.deepEqual(M.typesImposes(r.modele, { code: "C23", type: "PC" }), []);
});

test("en-têtes trouvés sous un titre, numéros de ligne du tableur gardés", () => {
  const feuille = [["Liste EAR", "", ""], ["", "", ""], ["Code commune", "Catégorie", "Territoire EAR"], ["01001", "PC", "Nord"], ["01002", "XX", "Nord"]];
  const i = M.trouverEntetes(feuille);
  assert.equal(i, 2);
  const { communes, anomalies } = M.controlerTableau(feuille[i], feuille.slice(i + 1), i + 2);
  assert.equal(communes[0].ligne, 4);
  assert.equal(anomalies[0].ligne, 5);
  assert.equal(M.trouverEntetes([["a", "b"]]), -1);
});

test("trajet estimé près du maximum : évité dans le choix, signalé, score affiché inchangé", () => {
  // C et D sont à 28 min estimées de A au plus : risqué si le maximum est 32, pas s'il est 60.
  const large = petitModele([0, 1, 10], { T: 60, Q: 14, L: 1, f: 5, k: 5 });
  const juste = petitModele([0, 1, 10], { T: 32, Q: 14, L: 1, f: 5, k: 5 });
  const session = { id: "s1", pivot: "A", type: "PC" };
  assert.equal(M.estimationRisquee(large, "C|A"), false);
  assert.ok(M.estimationRisquee(juste, "C|A"));
  assert.equal(M.coutArc(juste, "C", session) - M.coutArc(large, "C", session), 15 * REGLES.objective_weights.w_t);
  assert.equal(M.estimationRisquee(M.construireModele(juste.communes, M.indexerTrajets(["A", "B"], [0, 1, 30]), REGLES, juste.params), "A|B"), false); // temps IGN connu
  const r = M.reaffecter(juste, [session]);
  const q = M.controlerSolution(juste, r);
  assert.ok(q.indicateurs.risques > 0);
  assert.ok(q.controles.some((c) => c.libelle === "Aucun trajet estimé près du maximum" && !c.ok && !c.grave));
  assert.equal(q.objectif.total, r.objectif.total);
});

test("versions des scripts à jour (sinon : node outils/web/versions.js)", () => {
  assert.deepEqual(require("../../outils/web/versions.js").versions(false), []);
});
