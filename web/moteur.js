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

  /**
   * Ligne des en-têtes parmi les premières lignes d'une feuille (un titre peut
   * les précéder), ou -1 si aucune ne contient les trois colonnes obligatoires.
   */
  function trouverEntetes(lignes, profondeur = 10) {
    return lignes.slice(0, profondeur).findIndex((l) => !detecterColonnes(l.map((v) => String(v == null ? "" : v))).anomalies.length);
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

  /** `premiere` : numéro, dans le tableur, de la première ligne de données. */
  function controlerTableau(entetes, lignes, premiere = 2) {
    entetes = entetes.map((e) => String(e == null ? "" : e));
    const { indices, anomalies } = detecterColonnes(entetes);
    const resultat = { communes: [], anomalies: [...anomalies] };
    if (anomalies.length) return resultat;
    const vus = new Map();
    lignes.forEach((brute, position) => {
      const ligne = position + premiere;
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

  // Entre 50 et 60 min estimées, 3 trajets sur 10 dépassent 60 min en réalité (mesuré le 23/12/2026
  // sur les temps IGN de la page) : on les évite quand un autre lieu convient, sans les interdire.
  const MARGE_ESTIMATION = 10;
  const PENALITE_ESTIMATION = 15;

  function distanceKm(a, b) {
    const r = Math.PI / 180;
    const dLat = (b.lat - a.lat) * r;
    const dLon = (b.lon - a.lon) * r;
    const h = Math.sin(dLat / 2) ** 2 + Math.cos(a.lat * r) * Math.cos(b.lat * r) * Math.sin(dLon / 2) ** 2;
    return 2 * 6371 * Math.asin(Math.sqrt(h));
  }

  /**
   * Temps estimé (minutes) pour une distance à vol d'oiseau (km) : droite
   * calée sur les temps IGN du cache (regles.estimation, construire_donnees.py).
   */
  function estimerMinutes(km, regles) {
    const e = regles.estimation;
    if (e) return e.minutes_fixes + e.minutes_par_km * km;
    return (km * regles.facteur_detour_estimation / regles.vitesse_estimation_kmh) * 60;
  }

  /** Index des trajets IGN : "o|d" -> minutes. `paires` : triplets plats (indice o, indice d, minutes). */
  function indexerTrajets(codes, paires) {
    return ajouterTrajets({ minutes: new Map() }, codes, paires);
  }

  /** Ajoute à l'index les trajets d'un fichier par département (web/donnees/trajets/DD.json). */
  function ajouterTrajets(index, codes, paires) {
    for (let i = 0; i < paires.length; i += 3) {
      index.minutes.set(codes[paires[i]] + "|" + codes[paires[i + 1]], paires[i + 2]);
    }
    return index;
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
   * Temps : cache IGN (y compris le précalcul régional) ; pour une paire
   * absente du cache, estimation à partir de la distance à vol d'oiseau
   * (droite calée sur le cache), signalée comme telle (modele.estimes).
   */
  function construireModele(communes, trajets, regles, params) {
    const parCode = new Map(communes.map((c) => [c.code, c]));
    const regle = regles.cc_count;
    const tau = new Map();
    const estimes = new Set();
    let estimees = 0;
    for (const o of communes) {
      for (const d of communes) {
        const cle = o.code + "|" + d.code;
        let m;
        let estime = false;
        if (o.code === d.code) m = 0;
        else if (trajets.minutes.has(cle)) m = trajets.minutes.get(cle);
        else {
          m = Math.ceil(estimerMinutes(distanceKm(o, d), regles));
          estime = true;
        }
        if (m <= params.T) {
          tau.set(cle, m);
          if (estime) {
            estimees++;
            estimes.add(cle);
          }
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
    return { communes, parCode, tau, q, ePC, eTPC, slots, estimees, estimes, params, regles };
  }

  /** Trajet estimé si près du maximum que le vrai trajet peut le dépasser. */
  function estimationRisquee(modele, cle) {
    return modele.estimes.has(cle) && modele.tau.get(cle) > modele.params.T - MARGE_ESTIMATION;
  }

  /**
   * Coût d'un rattachement pour le choix (flot), ou null s'il est interdit. Une
   * estimation risquée est pénalisée ici seulement : trajet et score affichés n'en tiennent pas compte.
   */
  function coutArc(modele, code, session) {
    const t = modele.tau.get(code + "|" + session.pivot);
    if (t === undefined) return null;
    const categorie = modele.parCode.get(code).categorie;
    if (session.type === "TPC" && categorie === "PC") return null;
    const w = modele.regles.objective_weights;
    const prudence = estimationRisquee(modele, code + "|" + session.pivot) ? PENALITE_ESTIMATION : 0;
    return w.w_t * (t + prudence) + (session.type === "PC" && categorie === "TPC" ? w.w_m : 0);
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
        const fixe = new Uint8Array(N);
        while (tas.taille) {
          const [d, v] = tas.extraire();
          if (d > dist[v] || fixe[v]) continue;
          fixe[v] = 1;
          // Arrêt dès que le puits est atteint : les potentiels restent valides
          // (nœuds non fixés relevés de dist[t]).
          if (v === t) break;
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
        for (let v = 0; v < N; v++) potentiel[v] += fixe[v] ? dist[v] : dist[t];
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


  // ------------------------------------------------------ lieux imposés

  /** Types de session permis dans un lieu imposé : une commune trop petite n'accueille que du TPC. */
  function typesImposes(modele, lieu) {
    const petite = modele.ePC.get(lieu.code) >= modele.regles.eligibility_costs.infinity;
    if (petite) return lieu.type === "PC" ? [] : ["TPC"];
    return lieu.type ? [lieu.type] : ["PC", "TPC"];
  }

  /** Lieux imposés (params.imposes : [{ code, type }]) sans session du bon type. */
  function imposesManquants(modele, sessions) {
    return (modele.params.imposes || []).filter((lieu) => {
      const types = typesImposes(modele, lieu);
      return !sessions.some((s) => s.pivot === lieu.code && types.includes(s.type));
    });
  }

  /** Vrai si retirer cette session laisserait un lieu imposé sans session. */
  function estImposee(modele, sessions, session) {
    if (!(modele.params.imposes || []).some((lieu) => lieu.code === session.pivot)) return false;
    return imposesManquants(modele, sessions.filter((s) => s.id !== session.id)).length > imposesManquants(modele, sessions).length;
  }

  // ------------------------------------------------ contrôle de la solution

  /**
   * Contrôle indépendant d'une répartition, règle par règle (mêmes règles que
   * le CP-SAT, voir 02-modele/contraintes.md), et indicateur de qualité.
   *
   * Renvoie la liste des contrôles ({libelle, ok, detail, grave}), quelques
   * indicateurs et un niveau : "bonne" (tout respecté, trajets fiables),
   * "a-verifier" (session sous le minimum, trajets souvent estimés) ou
   * "a-corriger" (règle stricte non respectée).
   */
  function controlerSolution(modele, resultat) {
    const { T, Q, L, f, k } = modele.params;
    const infini = modele.regles.eligibility_costs.infinity;
    const parId = new Map(resultat.sessions.map((s) => [s.id, s]));
    const charge = new Map();
    const sansSession = [];
    const tropLoin = [];
    const pcEnTPC = [];
    let cc = 0;
    let ccEstimes = 0;
    const risques = [];
    let cc30 = 0;
    let minutes = 0;
    for (const c of modele.communes) {
      const sid = resultat.affectation.get(c.code);
      const q = modele.q.get(c.code);
      const s = sid == null ? null : parId.get(sid);
      if (!s) {
        sansSession.push(c.nom);
        continue;
      }
      const cle = c.code + "|" + s.pivot;
      const t = modele.tau.get(cle);
      if (t === undefined || t > T) tropLoin.push(c.nom);
      if (s.type === "TPC" && c.categorie === "PC") pcEnTPC.push(c.nom);
      charge.set(s.id, (charge.get(s.id) || 0) + q);
      cc += q;
      minutes += q * (t || 0);
      if (t !== undefined && t <= 30) cc30 += q;
      if (modele.estimes.has(cle)) ccEstimes += q;
      if (estimationRisquee(modele, cle)) risques.push(c.nom);
    }
    const sessionsPleines = resultat.sessions.filter((s) => charge.get(s.id) > Q);
    const sessionsMaigres = resultat.sessions.filter((s) => (charge.get(s.id) || 0) < L);
    const nTPC = resultat.sessions.filter((s) => s.type === "TPC").length;
    const nPC = resultat.sessions.length - nTPC;
    const parPivot = new Map();
    for (const s of resultat.sessions) parPivot.set(s.pivot, (parPivot.get(s.pivot) || 0) + 1);
    const lieuxSatures = [...parPivot].filter(([p, n]) => n > modele.slots.get(p)).map(([p]) => modele.parCode.get(p).nom);
    const lieuxInterdits = resultat.sessions
      .filter((s) => (s.type === "TPC" ? modele.eTPC : modele.ePC).get(s.pivot) >= infini)
      .map((s) => modele.parCode.get(s.pivot).nom);
    const objectif = calculerObjectif(modele, resultat.sessions, resultat.affectation);
    const extrait = (liste) => (liste.length ? ` : ${liste.slice(0, 5).join(", ")}${liste.length > 5 ? "…" : ""}` : "");
    const controles = [
      { libelle: "Chaque commune a une session", ok: !sansSession.length, grave: true, detail: `${sansSession.length} sans session${extrait(sansSession)}` },
      { libelle: `Trajet de ${T} min au plus`, ok: !tropLoin.length, grave: true, detail: `${tropLoin.length} au-delà${extrait(tropLoin)}` },
      { libelle: "Communes PC jamais en session TPC", ok: !pcEnTPC.length, grave: true, detail: `${pcEnTPC.length} cas${extrait(pcEnTPC)}` },
      { libelle: `${Q} coordonnateurs au plus par session`, ok: !sessionsPleines.length, grave: true, detail: `${sessionsPleines.length} session(s) trop pleine(s)` },
      { libelle: `${L} coordonnateurs au moins par session`, ok: !sessionsMaigres.length, grave: false, detail: `${sessionsMaigres.length} session(s) sous le minimum` },
      { libelle: `${f} sessions PC et ${k} sessions TPC au plus`, ok: nPC <= f && nTPC <= k, grave: true, detail: `${nPC} PC, ${nTPC} TPC` },
      { libelle: "Nombre de sessions par lieu respecté", ok: !lieuxSatures.length, grave: true, detail: `${lieuxSatures.length} lieu(x)${extrait(lieuxSatures)}` },
      { libelle: "Lieux assez peuplés pour leur session", ok: !lieuxInterdits.length, grave: true, detail: `${lieuxInterdits.length} lieu(x)${extrait(lieuxInterdits)}` },
      {
        libelle: "Vérification interne du calcul", ok: !resultat.objectif || Math.abs(objectif.total - resultat.objectif.total) < 1e-6,
        grave: true, detail: `${Math.round(objectif.total)}`,
      },
    ];
    if ((modele.params.imposes || []).length) {
      const manquants = imposesManquants(modele, resultat.sessions).map((lieu) => modele.parCode.get(lieu.code).nom);
      controles.push({ libelle: "Une session dans chaque lieu imposé", ok: !manquants.length, grave: true, detail: `${manquants.length} sans session${extrait(manquants)}` });
    }
    if (modele.estimes.size) {
      controles.push({ libelle: "Aucun trajet estimé près du maximum", ok: !risques.length, grave: false, detail: `${risques.length} commune(s)${extrait(risques)}` });
    }
    const partEstimee = cc ? ccEstimes / cc : 0;
    const graves = controles.filter((c) => !c.ok && c.grave).length;
    const legers = controles.filter((c) => !c.ok && !c.grave).length;
    let niveau = "bonne";
    if (graves) niveau = "a-corriger";
    else if (legers || partEstimee > 0.1) niveau = "a-verifier";
    return {
      niveau,
      controles,
      objectif,
      indicateurs: {
        cc, partEstimee, risques: risques.length, part30: cc ? cc30 / cc : 0, moyen: cc ? minutes / cc : 0,
        remplissage: resultat.sessions.length ? cc / (resultat.sessions.length * Q) : 0,
      },
    };
  }

  // ------------------------------------------------- proposition de départ

  /** Score d'une répartition : objectif du CP-SAT plus les pénalités du flot. */
  function scoreRepartition(modele, r) {
    let deficit = 0;
    for (const v of r.deficits.values()) deficit += v;
    let sans = 0;
    for (const [code, sid] of r.affectation) if (sid === null) sans += modele.q.get(code);
    const { f, k } = modele.params;
    const nTPC = r.sessions.filter((s) => s.type === "TPC").length;
    const exces = Math.max(0, r.sessions.length - nTPC - f) + Math.max(0, nTPC - k);
    return r.objectif.total + PENALITE_DEFICIT * (deficit + exces) + PENALITE_NON_AFFECTE * sans;
  }

  /** Évaluation rapide (un seul flot, sans réparation des communes coupées). */
  function evaluerRapide(modele, sessions) {
    const codes = modele.communes.map((c) => c.code);
    const r = resoudreFlot(modele, sessions, codes, new Map());
    const w = modele.regles.objective_weights;
    let score = r.coutTotal;
    for (const s of sessions) score += w.w_e * (s.type === "TPC" ? modele.eTPC : modele.ePC).get(s.pivot);
    const affectation = new Map();
    const charge = new Map();
    for (const code of codes) {
      const parSession = r.flux.get(code);
      let sid = null;
      if (parSession) {
        for (const [id, u] of parSession) {
          charge.set(id, (charge.get(id) || 0) + u);
          if (sid === null || u > parSession.get(sid)) sid = id;
        }
      }
      affectation.set(code, sid);
    }
    return { score, affectation, charge, sessions: sessions.filter((s) => charge.get(s.id) > 0) };
  }

  /**
   * Propose des sessions pour une liste nouvelle, sans répartition antérieure.
   * Heuristique rapide (quelques secondes) : couverture gloutonne, recentrage
   * de chaque session sur son meilleur lieu, ajout là où des communes restent
   * seules, fermeture des sessions de trop. Le CP-SAT reste le calcul définitif.
   */
  function proposerSessions(modele, options) {
    const { Q, f, k } = modele.params;
    const w = modele.regles.objective_weights;
    const infini = modele.regles.eligibility_costs.infinity;
    const codes = modele.communes.map((c) => c.code);
    const estTPC = (c) => modele.parCode.get(c).categorie === "TPC";
    const eligibilite = (p, type) => (type === "TPC" ? modele.eTPC : modele.ePC).get(p);
    // Communes à portée de chaque lieu, triées par trajet.
    const voisins = new Map();
    for (const p of codes) {
      if (modele.eTPC.get(p) >= infini && modele.ePC.get(p) >= infini) continue;
      const liste = [];
      for (const c of codes) {
        const t = modele.tau.get(c + "|" + p);
        if (t !== undefined) liste.push([t, c]);
      }
      voisins.set(p, liste.sort((x, y) => x[0] - y[0]));
    }
    let compteur = 0;
    const nouvelle = (pivot, type) => ({ id: `A${++compteur}_${pivot}`, pivot, type });
    const nombre = (liste, type) => liste.filter((s) => s.type === type).length;
    const compterPivots = (liste) => {
      const n = new Map();
      for (const s of liste) n.set(s.pivot, (n.get(s.pivot) || 0) + 1);
      return n;
    };
    const types = (liste) => [["PC", nombre(liste, "PC") < f], ["TPC", nombre(liste, "TPC") < k]].filter(([, ok]) => ok).map(([t]) => t);

    // Meilleure session à ouvrir pour rattacher des coordonnateurs encore seuls.
    const meilleureOuverture = (seuls, liste) => {
      const n = compterPivots(liste);
      let meilleur = null;
      for (const type of types(liste)) {
        for (const [p, proches] of voisins) {
          if ((n.get(p) || 0) >= modele.slots.get(p) || eligibilite(p, type) >= infini) continue;
          let cc = 0;
          let cout = 0;
          for (const [t, c] of proches) {
            const q = seuls.get(c);
            if (!q || cc + q > Q || (type === "TPC" && !estTPC(c))) continue;
            cc += q;
            cout += q * t;
            if (cc === Q) break;
          }
          if (!cc) continue;
          const valeur = cc * 1e7 - (w.w_t * cout + w.w_e * eligibilite(p, type));
          if (!meilleur || valeur > meilleur[0]) meilleur = [valeur, p, type];
        }
      }
      return meilleur && nouvelle(meilleur[1], meilleur[2]);
    };

    // 1. Couverture gloutonne.
    let sessions = [];
    const seuls = new Map(codes.map((c) => [c, modele.q.get(c)]));
    const imposees = [];
    for (const lieu of modele.params.imposes || []) {
      if (!imposesManquants(modele, imposees).includes(lieu)) continue;
      const permis = typesImposes(modele, lieu);
      const type = permis.find((t) => types(imposees).includes(t)) || permis[0];
      if (type) imposees.push(nouvelle(lieu.code, type));
    }
    while (seuls.size || imposees.length) {
      const s = imposees.shift() || meilleureOuverture(seuls, sessions);
      if (!s) break;
      sessions.push(s);
      let cc = 0;
      for (const [, c] of voisins.get(s.pivot)) {
        const q = seuls.get(c);
        if (!q || cc + q > Q || (s.type === "TPC" && !estTPC(c))) continue;
        cc += q;
        seuls.delete(c);
        if (cc === Q) break;
      }
    }
    if (!sessions.length) throw new Error("Aucune commune ne peut accueillir de session.");
    let r = evaluerRapide(modele, sessions);
    const essayer = (candidates) => {
      if (!candidates.length) return false;
      const r2 = evaluerRapide(modele, candidates);
      if (r2.score < r.score && imposesManquants(modele, r2.sessions).length <= imposesManquants(modele, r.sessions).length) {
        r = r2;
        return true;
      }
      return false;
    };

    // 2. Recentrage : chaque session va au lieu qui minimise le trajet de ses membres.
    const recentrer = () => {
      for (let tour = 0; tour < 5; tour++) {
        const n = compterPivots(r.sessions);
        let change = false;
        const deplacees = r.sessions.map((s) => {
          if (estImposee(modele, r.sessions, s)) return s;
          const membres = codes.filter((c) => r.affectation.get(c) === s.id);
          const cout = (p) => {
            const e = eligibilite(p, s.type);
            if (e >= infini) return Infinity;
            let total = w.w_e * e;
            for (const c of membres) {
              const t = modele.tau.get(c + "|" + p);
              if (t === undefined) return Infinity;
              total += w.w_t * modele.q.get(c) * t;
            }
            return total;
          };
          let choix = s.pivot;
          let meilleur = cout(s.pivot);
          for (const [, p] of voisins.get(s.pivot) || []) {
            if (p === choix || (n.get(p) || 0) >= modele.slots.get(p)) continue;
            const v = cout(p);
            if (v < meilleur) { meilleur = v; choix = p; }
          }
          if (choix === s.pivot) return s;
          change = true;
          n.set(s.pivot, n.get(s.pivot) - 1);
          n.set(choix, (n.get(choix) || 0) + 1);
          return nouvelle(choix, s.type);
        });
        if (!change || !essayer(deplacees)) break;
      }
    };
    recentrer();

    // 3. Ajout de sessions là où des coordonnateurs restent seuls.
    for (let garde = 0; garde < 15; garde++) {
      const restants = new Map(codes.filter((c) => r.affectation.get(c) === null).map((c) => [c, modele.q.get(c)]));
      if (!restants.size) break;
      const s = meilleureOuverture(restants, r.sessions);
      if (!s || !essayer(r.sessions.concat([s]))) break;
    }

    // 4. Fermeture des sessions de trop, en commençant par les moins remplies.
    const parCharge = r.sessions.filter((s) => r.charge.get(s.id) < Q).sort((a, b) => r.charge.get(a.id) - r.charge.get(b.id));
    for (const s of parCharge) {
      if (r.sessions.some((x) => x.id === s.id)) essayer(r.sessions.filter((x) => x.id !== s.id));
    }
    recentrer();

    // 5. Sessions sans commune PC : en TPC (pas de surcoût de mixité), dans la limite de k.
    const gains = r.sessions
      .filter((s) => s.type === "PC" && codes.every((c) => r.affectation.get(c) !== s.id || estTPC(c)))
      .map((s) => [r.charge.get(s.id) * w.w_m + w.w_e * (modele.ePC.get(s.pivot) - modele.eTPC.get(s.pivot)), s])
      .sort((x, y) => y[0] - x[0]);
    for (const [, s] of gains) {
      if (nombre(r.sessions, "TPC") >= k) break;
      essayer(r.sessions.map((x) => (x.id === s.id ? nouvelle(x.pivot, "TPC") : x)));
    }
    // 6. Recherche locale : ouvrir, fermer, déplacer, échanger ou changer de type une session.
    const recherche = rechercheLocale(modele, () => r, essayer, voisins, nouvelle, options || {});

    // 7. Réaffectation complète ; une session restée sous le minimum est fermée si c'est mieux.
    let resultat = reaffecter(modele, r.sessions);
    for (let garde = 0; garde < 3 && resultat.deficits.size; garde++) {
      const id = [...resultat.deficits.keys()].find((x) => !estImposee(modele, resultat.sessions, resultat.sessions.find((s) => s.id === x)));
      if (id === undefined) break;
      const autre = reaffecter(modele, resultat.sessions.filter((x) => x.id !== id));
      if (scoreRepartition(modele, autre) >= scoreRepartition(modele, resultat)) break;
      resultat = autre;
    }
    return { sessions: resultat.sessions, resultat, recherche };
  }

  /**
   * Recherche locale sur les lieux de formation (D-039).
   *
   * À chaque tour, tous les mouvements simples sont notés par un gain estimé
   * (affectations des autres communes figées, capacités ignorées) ; les plus
   * prometteurs sont évalués par le flot exact, et le premier qui baisse le
   * score est retenu. Arrêt quand aucun des meilleurs candidats n'améliore,
   * ou au bout du budget d'évaluations (déterministe) ou de temps (garde-fou).
   */
  function rechercheLocale(modele, etat, essayer, voisins, nouvelle, options) {
    const maxEvaluations = options.maxEvaluations == null ? 150 : options.maxEvaluations;
    const maxMs = options.maxMs == null ? 20000 : options.maxMs;
    const parTour = options.candidatsParTour || 10;
    const { Q, L, f, k } = modele.params;
    const w = modele.regles.objective_weights;
    const infini = modele.regles.eligibility_costs.infinity;
    const codes = modele.communes.map((c) => c.code);
    const eligibilite = (p, type) => (type === "TPC" ? modele.eTPC : modele.ePC).get(p);
    const debut = Date.now();
    const scoreDepart = etat().score;
    const objectif = () => calculerObjectif(modele, etat().sessions, etat().affectation).total;
    const objectifDepart = objectif();
    let evaluations = 0;
    let acceptes = 0;
    const compte = { ouvrir: 0, fermer: 0, deplacer: 0, echanger: 0, type: 0 };

    while (evaluations < maxEvaluations && Date.now() - debut < maxMs) {
      const r = etat();
      const parId = new Map(r.sessions.map((s) => [s.id, s]));
      const membres = new Map(r.sessions.map((s) => [s.id, []]));
      const actuel = new Map();
      for (const c of codes) {
        const sid = r.affectation.get(c);
        const q = modele.q.get(c);
        if (sid === null) actuel.set(c, PENALITE_NON_AFFECTE * q);
        else {
          actuel.set(c, q * coutArc(modele, c, parId.get(sid)));
          membres.get(sid).push(c);
        }
      }
      const n = new Map();
      for (const s of r.sessions) n.set(s.pivot, (n.get(s.pivot) || 0) + 1);
      const nTPC = r.sessions.filter((s) => s.type === "TPC").length;
      const nPC = r.sessions.length - nTPC;
      const libre = (p, quitte) => (n.get(p) || 0) - (quitte === p ? 1 : 0) < modele.slots.get(p);
      const mouvements = [];

      // Ouvertures : gain des communes qui iraient au nouveau lieu (au plus Q CC).
      const ouvertures = [];
      for (const [p, proches] of voisins) {
        for (const type of ["PC", "TPC"]) {
          if (eligibilite(p, type) >= infini) continue;
          let cc = 0;
          let gain = -w.w_e * eligibilite(p, type);
          for (const [, c] of proches) {
            const cout = coutArc(modele, c, { pivot: p, type });
            if (cout === null) continue;
            const q = modele.q.get(c);
            const g = actuel.get(c) - q * cout;
            if (g <= 0 || cc + q > Q) continue;
            cc += q;
            gain += g;
          }
          if (cc >= L && gain > 0) ouvertures.push([gain, p, type]);
        }
      }
      ouvertures.sort((a, b) => b[0] - a[0]);
      for (const [gain, p, type] of ouvertures) {
        if (!libre(p) || (type === "PC" ? nPC >= f : nTPC >= k)) continue;
        mouvements.push([gain, "ouvrir", () => r.sessions.concat([nouvelle(p, type)])]);
      }

      // Fermetures : perte des membres renvoyés vers leur meilleure autre session.
      const fermetures = [];
      for (const s of r.sessions) {
        // Une session sous le minimum coûte PENALITE_DEFICIT par coordonnateur manquant : la fermer le rend.
        const manque = Math.max(0, L - (r.charge.get(s.id) || 0));
        let perte = -w.w_e * eligibilite(s.pivot, s.type) - PENALITE_DEFICIT * manque;
        for (const c of membres.get(s.id)) {
          let meilleur = null;
          for (const autre of r.sessions) {
            if (autre.id === s.id) continue;
            const cout = coutArc(modele, c, autre);
            if (cout !== null && (meilleur === null || cout < meilleur)) meilleur = cout;
          }
          const q = modele.q.get(c);
          perte += (meilleur === null ? PENALITE_NON_AFFECTE * q : q * meilleur) - actuel.get(c);
        }
        fermetures.push([perte, s]);
        if (perte < 0) mouvements.push([-perte, "fermer", () => r.sessions.filter((x) => x.id !== s.id)]);
      }
      fermetures.sort((a, b) => a[0] - b[0]);

      // Échanges : fermer une session peu utile et en ouvrir une ailleurs.
      for (const [perte, s] of fermetures.slice(0, 8)) {
        if (perte >= PENALITE_DEFICIT) break;
        let pris = 0;
        for (const [gain, p, type] of ouvertures) {
          if (pris >= 6) break;
          if (p === s.pivot || !libre(p, s.pivot)) continue;
          const nPC2 = nPC - (s.type === "PC" ? 1 : 0);
          const nTPC2 = nTPC - (s.type === "TPC" ? 1 : 0);
          if (type === "PC" ? nPC2 >= f : nTPC2 >= k) continue;
          pris++;
          // Gain parfois sous-estimé (le flot réaffecte aussi les voisins) : gardé même négatif.
          mouvements.push([gain - perte, "echanger", () => r.sessions.filter((x) => x.id !== s.id).concat([nouvelle(p, type)])]);
        }
      }

      // Déplacements : même session, autre lieu, membres inchangés.
      for (const s of r.sessions) {
        const coutEn = (p) => {
          const e = eligibilite(p, s.type);
          if (e >= infini) return Infinity;
          let total = w.w_e * e;
          for (const c of membres.get(s.id)) {
            const cout = coutArc(modele, c, { pivot: p, type: s.type });
            if (cout === null) return Infinity;
            total += modele.q.get(c) * cout;
          }
          return total;
        };
        const ici = coutEn(s.pivot);
        const lieux = [];
        for (const [, p] of voisins.get(s.pivot) || []) {
          if (p === s.pivot || !libre(p)) continue;
          const g = ici - coutEn(p);
          if (g > -Infinity) lieux.push([g, p]);
        }
        // Les trois meilleurs lieux, même à gain estimé négatif (le flot réaffecte aussi les voisins).
        for (const [g, p] of lieux.sort((a, b) => b[0] - a[0]).slice(0, 3)) {
          mouvements.push([g, "deplacer", () => r.sessions.map((x) => (x.id === s.id ? nouvelle(p, s.type) : x))]);
        }
      }

      // Changement de type : session PC sans commune PC passée en TPC (et l'inverse).
      for (const s of r.sessions) {
        const versTPC = s.type === "PC";
        if (versTPC ? nTPC >= k : nPC >= f) continue;
        const type = versTPC ? "TPC" : "PC";
        if (eligibilite(s.pivot, type) >= infini) continue;
        if (versTPC && membres.get(s.id).some((c) => modele.parCode.get(c).categorie === "PC")) continue;
        let gain = w.w_e * (eligibilite(s.pivot, s.type) - eligibilite(s.pivot, type));
        for (const c of membres.get(s.id)) {
          gain += actuel.get(c) - modele.q.get(c) * coutArc(modele, c, { pivot: s.pivot, type });
        }
        // En PC, la session peut aussi accueillir des communes PC voisines : le flot tranchera.
        if (gain > 0 || !versTPC) {
          mouvements.push([Math.max(gain, 1), "type", () => r.sessions.map((x) => (x.id === s.id ? nouvelle(x.pivot, type) : x))]);
        }
      }

      // Session sous le minimum : changer son type pour qu'elle accueille d'autres communes,
      // quitte à échanger le type d'une autre session ou à en fermer une si le budget est plein.
      for (const s of r.sessions) {
        const manque = Math.max(0, L - (r.charge.get(s.id) || 0));
        const type = s.type === "PC" ? "TPC" : "PC";
        if (!manque || eligibilite(s.pivot, type) >= infini) continue;
        if (type === "TPC" && membres.get(s.id).some((c) => modele.parCode.get(c).categorie === "PC")) continue;
        const bascule = (x) => (x.id === s.id ? nouvelle(x.pivot, type) : x);
        const gain = PENALITE_DEFICIT * manque;
        if (type === "PC" ? nPC < f : nTPC < k) {
          mouvements.push([gain, "type", () => r.sessions.map(bascule)]);
          continue;
        }
        for (const autre of r.sessions) {
          if (autre.type !== type || eligibilite(autre.pivot, s.type) >= infini) continue;
          if (s.type === "TPC" && membres.get(autre.id).some((c) => modele.parCode.get(c).categorie === "PC")) continue;
          mouvements.push([gain / 2, "type", () => r.sessions.map((x) => (x.id === autre.id ? nouvelle(x.pivot, s.type) : bascule(x)))]);
        }
        const fermable = fermetures.find(([, x]) => x.type === type && x.id !== s.id);
        if (fermable) {
          mouvements.push([gain - fermable[0], "type", () => r.sessions.filter((x) => x.id !== fermable[1].id).map(bascule)]);
        }
      }

      // Un mouvement qui ferme ou déplace la session d'un lieu imposé ne prend pas une évaluation.
      const manquants = imposesManquants(modele, r.sessions).length;
      const permis = (modele.params.imposes || []).length
        ? mouvements.filter(([, , construire]) => imposesManquants(modele, construire()).length <= manquants) : mouvements;
      permis.sort((a, b) => b[0] - a[0]);
      let ameliore = false;
      for (const [, nature, construire] of permis.slice(0, parTour)) {
        if (evaluations >= maxEvaluations || Date.now() - debut >= maxMs) break;
        evaluations++;
        if (essayer(construire())) {
          acceptes++;
          compte[nature]++;
          ameliore = true;
          break;
        }
      }
      if (!ameliore) break;
    }
    return {
      evaluations, acceptes, mouvements: compte, scoreDepart, scoreFinal: etat().score,
      objectifDepart, objectifFinal: objectif(), ms: Date.now() - debut,
    };
  }

  return {
    LIBELLES, ESSAI, PENALITE_NON_AFFECTE, normaliserEntete, controlerTableau, verifierNomFichier, texteAnomalie,
    departementDuCode, infoGeoApi, enrichir, indexerTrajets, ajouterTrajets, controlerSolution, construireModele, coutArc, estimationRisquee, trouverEntetes,
    resoudreFlot, reaffecter,
    calculerObjectif, distanceKm, estimerMinutes, proposerSessions, scoreRepartition, evaluerRapide,
    typesImposes, imposesManquants, estImposee,
  };
});
