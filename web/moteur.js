/*
 * Moteur de la page web : contrôle du fichier des communes, modèle et
 * réaffectation rapide à sessions fixées (flot de coût minimal).
 *
 * Reprend à l'identique les règles de Python :
 * - contrôle : code/campagne/src/ear_campagne/communes.py et referentiel.py ;
 * - réaffectation : code/optimiseur/src/cc_formation_optimizer/heuristique_transport/
 *   (reseau.py, reaffectation.py).
 * Aucune dépendance : fonctionne dans le navigateur et sous Node (tests).
 */
(function (racine, fabrique) {
  if (typeof module === "object" && module.exports) module.exports = fabrique();
  else racine.Moteur = fabrique();
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  const PENALITE_DEFICIT = 1e8;
  const PENALITE_NON_AFFECTE = 1e10;
  const RE_CODE = /^(\d{5}|2[AB]\d{3})$/;
  /** Année « Essai » : contrôle et calcul sans historique. */
  const ESSAI = "essai";

  const LIBELLES = {
    T: "Trajet maximal vers le lieu de formation (minutes)",
    Q: "Nombre maximal de coordonnateurs par session",
    L: "Nombre minimal de coordonnateurs par session",
    f: "Nombre maximal de sessions pour les communes PC",
    k: "Nombre maximal de sessions pour les communes TPC",
  };

  const COLONNES = {
    code_commune: ["code_commune", "code_insee", "insee", "code"],
    categorie: ["categorie", "categ", "type_commune", "type"],
    territoire_EAR: ["territoire_ear", "territoire"],
    nom_commune: ["nom_commune", "commune", "nom"],
    population: ["population", "pop"],
    logements: ["logements", "logement"],
  };

  // ---------------------------------------------------------------- contrôle

  function normaliserEntete(valeur) {
    return String(valeur == null ? "" : valeur)
      .normalize("NFKD")
      .replace(/[̀-ͯ]/g, "")
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_+|_+$/g, "");
  }

  function anomalie(message, ligne, bloquante) {
    return { message, ligne: ligne == null ? null : ligne, bloquante: bloquante !== false };
  }

  function texteAnomalie(a) {
    return (a.ligne != null ? `Ligne ${a.ligne} : ` : "") + a.message;
  }

  function detecterColonnes(entetes) {
    const normalises = entetes.map(normaliserEntete);
    const trouves = {};
    const pris = new Set();
    const chercher = (prefixes) => {
      for (const exact of [true, false]) {
        for (const p of prefixes) {
          for (let i = 0; i < normalises.length; i++) {
            const nom = normalises[i];
            if (pris.has(i) || !nom) continue;
            if (exact ? nom === p : nom.startsWith(p + "_")) return i;
          }
        }
      }
      return null;
    };
    for (const [cle, prefixes] of Object.entries(COLONNES)) {
      const i = chercher(prefixes);
      if (i !== null) {
        trouves[cle] = i;
        pris.add(i);
      }
    }
    const anomalies = [];
    for (const [cle, libelle] of [["code_commune", "Code commune"], ["categorie", "Catégorie"], ["territoire_EAR", "Territoire EAR"]]) {
      if (!(cle in trouves)) {
        anomalies.push(anomalie(`colonne « ${libelle} » introuvable (en-têtes lus : ${entetes.join(", ")})`));
      }
    }
    return { indices: trouves, anomalies };
  }

  function normaliserCode(valeur) {
    let texte = String(valeur == null ? "" : valeur).trim().toUpperCase();
    if (/^\d+\.0$/.test(texte)) texte = texte.slice(0, -2);
    texte = texte.replace(/\s+/g, "");
    if (/^\d{4}$/.test(texte)) {
      return { code: "0" + texte, alerte: `code ${texte} complété en 0${texte} (zéro initial perdu par le tableur)` };
    }
    return { code: texte, alerte: null };
  }

  function entier(valeur) {
    let texte = String(valeur).replace(/[\s  ]/g, "");
    if (texte.endsWith(".0")) texte = texte.slice(0, -2);
    if (!texte) return null;
    if (!/^\d+$/.test(texte)) throw new Error(texte);
    return parseInt(texte, 10);
  }

  function controlerTableau(entetes, lignes) {
    entetes = entetes.map((e) => String(e == null ? "" : e));
    const { indices, anomalies } = detecterColonnes(entetes);
    const resultat = { communes: [], anomalies: [...anomalies] };
    if (anomalies.length) return resultat;
    const vus = new Map();
    lignes.forEach((brute, position) => {
      const ligne = position + 2;
      const cellules = brute.map((v) => String(v == null ? "" : v).trim());
      if (!cellules.some(Boolean)) return;
      const cellule = (cle) => (indices[cle] != null && indices[cle] < cellules.length ? cellules[indices[cle]] : "");
      let erreur = false;
      const { code, alerte } = normaliserCode(cellule("code_commune"));
      if (alerte) resultat.anomalies.push(anomalie(alerte, ligne, false));
      if (!code) {
        resultat.anomalies.push(anomalie("code commune vide", ligne));
        erreur = true;
      } else if (!RE_CODE.test(code)) {
        resultat.anomalies.push(anomalie(`code commune « ${code} » invalide (5 caractères attendus, ex. 01001 ou 2A004)`, ligne));
        erreur = true;
      } else if (vus.has(code)) {
        resultat.anomalies.push(anomalie(`code ${code} en double (déjà présent ligne ${vus.get(code)})`, ligne));
        erreur = true;
      } else {
        vus.set(code, ligne);
      }
      const categorie = cellule("categorie").toUpperCase().replace(/ /g, "");
      if (categorie !== "PC" && categorie !== "TPC") {
        resultat.anomalies.push(anomalie(`catégorie « ${cellule("categorie") || "vide"} » non reconnue (PC ou TPC attendu)`, ligne));
        erreur = true;
      }
      const territoire = cellule("territoire_EAR");
      if (!territoire) {
        resultat.anomalies.push(anomalie("territoire EAR vide", ligne));
        erreur = true;
      }
      const valeurs = {};
      for (const [cle, libelle] of [["population", "population"], ["logements", "nombre de logements"]]) {
        try {
          valeurs[cle] = entier(cellule(cle));
        } catch (e) {
          resultat.anomalies.push(anomalie(`${libelle} « ${cellule(cle)} » n'est pas un nombre entier`, ligne));
          erreur = true;
        }
      }
      if (erreur) return;
      resultat.communes.push({
        ligne, code, categorie, territoire,
        nom: cellule("nom_commune") || null,
        population: valeurs.population, logements: valeurs.logements,
      });
    });
    if (!resultat.communes.length && !resultat.anomalies.some((a) => a.bloquante)) {
      resultat.anomalies.push(anomalie("aucune commune dans le fichier"));
    }
    return resultat;
  }

  function verifierNomFichier(nom, annee) {
    const point = nom.lastIndexOf(".");
    const suffixe = point >= 0 ? nom.slice(point).toLowerCase() : "";
    if (annee === ESSAI) return { attendu: `communes_essai${suffixe}`, anomalie: null };
    const attendu = `communes_ear${annee}${suffixe}`;
    if (nom === attendu) return { attendu, anomalie: null };
    const base = point >= 0 ? nom.slice(0, point) : nom;
    const annees = (base.match(/(?<!\d)20\d{2}(?!\d)/g) || []).map(Number);
    if (annees.length && !annees.includes(annee)) {
      return { attendu, anomalie: anomalie(`le fichier « ${nom} » porte l'année ${annees.join(", ")}, mais la campagne demandée est ${annee}`) };
    }
    return { attendu, anomalie: anomalie(`fichier « ${nom} » renommé en « ${attendu} »`, null, false) };
  }

  function departementDuCode(code) {
    return code.startsWith("97") ? code.slice(0, 3) : code.slice(0, 2);
  }

  /** Commune geo.api.gouv.fr -> référentiel (mairie d'abord, sinon centre). */
  function infoGeoApi(e) {
    const point = (v) => (v && Array.isArray(v.coordinates) && v.coordinates.length >= 2 ? v.coordinates : null);
    const p = point(e.mairie) || point(e.centre);
    return { code: String(e.code), nom: e.nom || "", lat: p ? p[1] : null, lon: p ? p[0] : null, pop: e.population == null ? null : e.population };
  }

  function enrichir(communes, referentiel) {
    const enrichies = [];
    const anomalies = [];
    for (const c of communes) {
      const info = referentiel.get(c.code);
      if (!info) {
        anomalies.push(anomalie(`code ${c.code} inconnu : commune fusionnée ou code erroné ?`, c.ligne));
        continue;
      }
      if (info.lat == null || info.lon == null) {
        anomalies.push(anomalie(`pas de coordonnées pour la commune ${c.code}`, c.ligne));
        continue;
      }
      let population = c.population;
      let source = "fichier";
      if (population == null) {
        population = info.pop;
        source = "geo.api.gouv.fr";
      }
      if (population == null) {
        anomalies.push(anomalie(`population inconnue pour ${c.code} : à renseigner dans le fichier`, c.ligne));
        continue;
      }
      if (c.nom && c.nom !== info.nom) {
        anomalies.push(anomalie(`nom « ${c.nom} » différent du nom officiel « ${info.nom} » pour le code ${c.code} : vérifier le code`, c.ligne, false));
      }
      enrichies.push({ ...c, nom: info.nom, population, sourcePopulation: source, lat: info.lat, lon: info.lon });
    }
    return { communes: enrichies, anomalies };
  }

  // ------------------------------------------------------------------ modèle

  function distanceKm(a, b) {
    const r = Math.PI / 180;
    const dLat = (b.lat - a.lat) * r;
    const dLon = (b.lon - a.lon) * r;
    const h = Math.sin(dLat / 2) ** 2 + Math.cos(a.lat * r) * Math.cos(b.lat * r) * Math.sin(dLon / 2) ** 2;
    return 2 * 6371 * Math.asin(Math.sqrt(h));
  }

  /** Index des trajets du cache : "o|d" -> minutes, et communes présentes dans le cache. */
  function indexerTrajets(codes, paires) {
    const minutes = new Map();
    const connues = new Set();
    for (let i = 0; i < paires.length; i += 3) {
      const o = codes[paires[i]];
      const d = codes[paires[i + 1]];
      minutes.set(o + "|" + d, paires[i + 2]);
      connues.add(o);
      connues.add(d);
    }
    return { minutes, connues };
  }

  function coutEligibilite(population, type, regles) {
    for (const bande of regles.eligibility_costs.population_bands) {
      if (population >= bande.min && (bande.max == null || population <= bande.max)) {
        return type === "PC" ? bande.e_PC : bande.e_TPC;
      }
    }
    return regles.eligibility_costs.infinity;
  }

  /**
   * Paramètres du modèle pour les communes de la campagne.
   * Temps : cache IGN ; pour une paire qui touche une commune absente du cache,
   * estimation à vol d'oiseau (détour et vitesse moyenne), signalée comme telle.
   * Une paire de deux communes du cache mais absente de celui-ci est jugée
   * trop longue, comme dans le CP-SAT.
   */
  function construireModele(communes, trajets, regles, params) {
    const parCode = new Map(communes.map((c) => [c.code, c]));
    const regle = regles.cc_count;
    const tau = new Map();
    let estimees = 0;
    for (const o of communes) {
      for (const d of communes) {
        const cle = o.code + "|" + d.code;
        let m;
        let estime = false;
        if (o.code === d.code) m = 0;
        else if (trajets.minutes.has(cle)) m = trajets.minutes.get(cle);
        else if (!trajets.connues.has(o.code) || !trajets.connues.has(d.code)) {
          m = Math.ceil((distanceKm(o, d) * regles.facteur_detour_estimation / regles.vitesse_estimation_kmh) * 60);
          estime = true;
        } else continue;
        if (m <= params.T) {
          tau.set(cle, m);
          if (estime) estimees++;
        }
      }
    }
    const q = new Map();
    const ePC = new Map();
    const eTPC = new Map();
    const slots = new Map();
    for (const c of communes) {
      q.set(c.code, c.population <= regle.threshold_population ? regle.below_or_equal : regle.above);
      ePC.set(c.code, coutEligibilite(c.population, "PC", regles));
      eTPC.set(c.code, coutEligibilite(c.population, "TPC", regles));
      slots.set(c.code, c.categorie === "PC" ? regles.pivot_slots.M_PC : regles.pivot_slots.M_TPC);
    }
    return { communes, parCode, tau, q, ePC, eTPC, slots, estimees, params, regles };
  }

  function coutArc(modele, code, session) {
    const t = modele.tau.get(code + "|" + session.pivot);
    if (t === undefined) return null;
    const categorie = modele.parCode.get(code).categorie;
    if (session.type === "TPC" && categorie === "PC") return null;
    const w = modele.regles.objective_weights;
    return w.w_t * t + (session.type === "PC" && categorie === "TPC" ? w.w_m : 0);
  }

  // -------------------------------------------------------------- flot

  /** Flot de coût minimal par plus courts chemins successifs (Dijkstra + potentiels). */
  class Flot {
    constructor(n) {
      this.n = n;
      this.tete = new Array(n).fill(-1);
      this.vers = [];
      this.cap = [];
      this.cout = [];
      this.suivant = [];
      this.offre = new Array(n).fill(0);
    }
    arc(de, a, capacite, cout) {
      const id = this.vers.length;
      this.vers.push(a, de);
      this.cap.push(capacite, 0);
      this.cout.push(cout, -cout);
      this.suivant.push(this.tete[de], this.tete[a]);
      this.tete[de] = id;
      this.tete[a] = id + 1;
      return id;
    }
    flux(id) {
      return this.cap[id + 1];
    }
    resoudre() {
      // Super-source et super-puits pour les offres et demandes.
      const s = this.n;
      const t = this.n + 1;
      this.tete.push(-1, -1);
      let besoin = 0;
      for (let v = 0; v < this.n; v++) {
        if (this.offre[v] > 0) {
          this.arc(s, v, this.offre[v], 0);
          besoin += this.offre[v];
        } else if (this.offre[v] < 0) this.arc(v, t, -this.offre[v], 0);
      }
      const N = this.n + 2;
      const potentiel = new Array(N).fill(0);
      let total = 0;
      let envoye = 0;
      while (envoye < besoin) {
        const dist = new Array(N).fill(Infinity);
        const arcPrecedent = new Array(N).fill(-1);
        dist[s] = 0;
        const tas = new Tas();
        tas.ajouter(0, s);
        while (tas.taille) {
          const [d, v] = tas.extraire();
          if (d > dist[v]) continue;
          for (let e = this.tete[v]; e !== -1; e = this.suivant[e]) {
            if (this.cap[e] <= 0) continue;
            const w = this.vers[e];
            const nd = d + this.cout[e] + potentiel[v] - potentiel[w];
            if (nd < dist[w]) {
              dist[w] = nd;
              arcPrecedent[w] = e;
              tas.ajouter(nd, w);
            }
          }
        }
        if (dist[t] === Infinity) throw new Error("Flot non résolu : demande impossible à satisfaire.");
        for (let v = 0; v < N; v++) if (dist[v] < Infinity) potentiel[v] += dist[v];
        let delta = besoin - envoye;
        for (let v = t; v !== s; v = this.vers[arcPrecedent[v] ^ 1]) delta = Math.min(delta, this.cap[arcPrecedent[v]]);
        for (let v = t; v !== s; v = this.vers[arcPrecedent[v] ^ 1]) {
          const e = arcPrecedent[v];
          this.cap[e] -= delta;
          this.cap[e ^ 1] += delta;
          total += delta * this.cout[e];
        }
        envoye += delta;
      }
      return total;
    }
  }

  class Tas {
    constructor() {
      this.d = [];
    }
    get taille() {
      return this.d.length;
    }
    ajouter(cle, valeur) {
      const d = this.d;
      d.push([cle, valeur]);
      let i = d.length - 1;
      while (i > 0) {
        const p = (i - 1) >> 1;
        if (d[p][0] <= d[i][0]) break;
        [d[p], d[i]] = [d[i], d[p]];
        i = p;
      }
    }
    extraire() {
      const d = this.d;
      const haut = d[0];
      const bas = d.pop();
      if (d.length) {
        d[0] = bas;
        let i = 0;
        for (;;) {
          const g = 2 * i + 1;
          const r = g + 1;
          let m = i;
          if (g < d.length && d[g][0] < d[m][0]) m = g;
          if (r < d.length && d[r][0] < d[m][0]) m = r;
          if (m === i) break;
          [d[m], d[i]] = [d[i], d[m]];
          i = m;
        }
      }
      return haut;
    }
  }

  /** Même réseau que reseau.py : bornes basses L par demande, arcs de secours. */
  function resoudreFlot(modele, sessions, libres, charges) {
    const { L, Q } = modele.params;
    const nC = libres.length;
    const nS = sessions.length;
    const nonAffecte = nC + nS;
    const secours = nonAffecte + 1;
    const puits = secours + 1;
    const flot = new Flot(puits + 1);
    let totalCC = 0;
    const arcs = [];
    const demandes = sessions.map((session, s) => {
      const charge = charges.get(session.id) || 0;
      const demande = Math.max(0, L - charge);
      const capacite = Math.max(0, Q - charge);
      flot.arc(nC + s, puits, Math.max(0, capacite - demande), 0);
      flot.arc(secours, nC + s, demande, PENALITE_DEFICIT);
      flot.offre[nC + s] = -demande;
      return demande;
    });
    libres.forEach((code, c) => {
      const q = modele.q.get(code);
      totalCC += q;
      flot.offre[c] = q;
      sessions.forEach((session, s) => {
        const cout = coutArc(modele, code, session);
        if (cout !== null) arcs.push([flot.arc(c, nC + s, q, cout), code, session.id]);
      });
      arcs.push([flot.arc(c, nonAffecte, q, PENALITE_NON_AFFECTE), code, ""]);
    });
    const sommeDemandes = demandes.reduce((a, b) => a + b, 0);
    flot.arc(nonAffecte, puits, totalCC, 0);
    flot.arc(secours, puits, sommeDemandes, 0);
    flot.offre[secours] = sommeDemandes;
    flot.offre[puits] = -totalCC;
    const coutTotal = flot.resoudre();
    const flux = new Map();
    const nonAffectees = new Map();
    for (const [id, code, session] of arcs) {
      const u = flot.flux(id);
      if (!u) continue;
      if (session) {
        if (!flux.has(code)) flux.set(code, new Map());
        flux.get(code).set(session, u);
      } else nonAffectees.set(code, u);
    }
    return { flux, nonAffectees, coutTotal };
  }

  function communesCoupees(r) {
    const coupees = [];
    for (const [code, parSession] of r.flux) {
      if (parSession.size + (r.nonAffectees.get(code) ? 1 : 0) > 1) coupees.push(code);
    }
    return coupees.sort();
  }

  /** Réaffecte toutes les communes aux sessions (reaffectation.py, réparation des communes à 2 CC comprise). */
  function reaffecter(modele, sessions) {
    if (!sessions.length) throw new Error("Aucune session ouverte.");
    const parId = new Map(sessions.map((s) => [s.id, s]));
    const codes = modele.communes.map((c) => c.code);
    const fixees = new Map();
    const charges = new Map();
    const reparees = [];
    const flot = (f, ch) => resoudreFlot(modele, sessions, codes.filter((c) => !f.has(c)), ch);
    let r = flot(fixees, charges);
    let coupees;
    while ((coupees = communesCoupees(r)).length) {
      const code = coupees[0];
      reparees.push(code);
      const q = modele.q.get(code);
      const touchees = [...r.flux.get(code).keys()].sort((a, b) => r.flux.get(code).get(b) - r.flux.get(code).get(a));
      let meilleur = null;
      for (const sid of touchees) {
        if ((charges.get(sid) || 0) + q > modele.params.Q) continue;
        const cout = coutArc(modele, code, parId.get(sid));
        if (cout === null) continue;
        const f2 = new Map(fixees).set(code, sid);
        const c2 = new Map(charges).set(sid, (charges.get(sid) || 0) + q);
        const total = flot(f2, c2).coutTotal + q * cout;
        if (!meilleur || total < meilleur[0]) meilleur = [total, sid];
      }
      let choix = null;
      if (meilleur) {
        const sans = flot(new Map(fixees).set(code, null), charges).coutTotal;
        choix = sans + q * PENALITE_NON_AFFECTE < meilleur[0] ? null : meilleur[1];
      }
      fixees.set(code, choix);
      if (choix !== null) charges.set(choix, (charges.get(choix) || 0) + q);
      r = flot(fixees, charges);
    }
    const affectation = new Map(fixees);
    for (const code of codes) {
      if (affectation.has(code)) continue;
      const dest = r.flux.get(code);
      affectation.set(code, dest ? dest.keys().next().value : null);
    }
    const charge = new Map();
    for (const [code, sid] of affectation) if (sid !== null) charge.set(sid, (charge.get(sid) || 0) + modele.q.get(code));
    const retenues = sessions.filter((s) => charge.get(s.id) > 0);
    const deficits = new Map();
    for (const s of retenues) if (charge.get(s.id) < modele.params.L) deficits.set(s.id, modele.params.L - charge.get(s.id));
    return {
      sessions: retenues,
      sessionsVides: sessions.filter((s) => !charge.get(s.id)).map((s) => s.id),
      affectation,
      charge,
      deficits,
      communesReparees: reparees,
      objectif: calculerObjectif(modele, retenues, affectation),
      alertes: alertes(modele, retenues),
    };
  }

  function calculerObjectif(modele, sessions, affectation) {
    const parId = new Map(sessions.map((s) => [s.id, s]));
    let trajet = 0;
    let mixite = 0;
    for (const [code, sid] of affectation) {
      if (sid === null) continue;
      const s = parId.get(sid);
      const q = modele.q.get(code);
      trajet += q * modele.tau.get(code + "|" + s.pivot);
      if (s.type === "PC" && modele.parCode.get(code).categorie === "TPC") mixite += q;
    }
    const eligibilite = sessions.reduce((a, s) => a + (s.type === "TPC" ? modele.eTPC : modele.ePC).get(s.pivot), 0);
    const w = modele.regles.objective_weights;
    return { trajet, eligibilite, mixite, total: w.w_t * trajet + w.w_e * eligibilite + w.w_m * mixite };
  }

  function alertes(modele, sessions) {
    const liste = [];
    const { f, k } = modele.params;
    const nTPC = sessions.filter((s) => s.type === "TPC").length;
    const nPC = sessions.length - nTPC;
    if (nPC > f) liste.push(`Trop de sessions PC : ${nPC} pour ${f} au plus.`);
    if (nTPC > k) liste.push(`Trop de sessions TPC : ${nTPC} pour ${k} au plus.`);
    const parPivot = new Map();
    for (const s of sessions) parPivot.set(s.pivot, (parPivot.get(s.pivot) || 0) + 1);
    for (const [pivot, n] of parPivot) {
      if (n > modele.slots.get(pivot)) liste.push(`${modele.parCode.get(pivot).nom} : ${n} sessions pour ${modele.slots.get(pivot)} possible(s).`);
    }
    const infini = modele.regles.eligibility_costs.infinity;
    for (const s of sessions) {
      const cout = (s.type === "TPC" ? modele.eTPC : modele.ePC).get(s.pivot);
      if (cout >= infini) liste.push(`Session à ${modele.parCode.get(s.pivot).nom} : commune trop petite pour accueillir une session ${s.type}.`);
    }
    return liste;
  }

  return {
    LIBELLES, ESSAI, PENALITE_NON_AFFECTE, normaliserEntete, controlerTableau, verifierNomFichier, texteAnomalie,
    departementDuCode, infoGeoApi, enrichir, indexerTrajets, construireModele, coutArc, resoudreFlot, reaffecter,
    calculerObjectif, distanceKm,
  };
});
