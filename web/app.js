/* Interface de la page : lecture du fichier, proposition des sessions, carte, calcul définitif. Règles dans moteur.js. */
(function () {
  "use strict";
  const M = window.Moteur;
  const $ = (id) => document.getElementById(id);

  // Aucune couleur de session proche du marron des massifs (MASSIF) : on les confondrait sur la carte.
  const COULEURS = ["#1f77b4", "#d62728", "#2ca02c", "#9467bd", "#ff7f0e", "#17becf", "#14285f", "#e377c2", "#7f7f7f", "#bcbd22"];

  const MASSIF = "#6b3410";
  // Carte en image : couleur et police de titre de la charte (déjà chargées par la page).
  const NUIT = "#0b2b52";
  const TITRES = '"Barlow Semi Condensed", "Arial Narrow", sans-serif';

  const etat = {
    referentiel: new Map(), trajets: null, regles: null, codesTrajets: [], infoTrajets: null, departementsCharges: new Set(),
    auto: null, // proposition automatique : { objectif, moyen, imposes }
    reference: null, // la même sans lieu imposé, pour les mêmes règles : { regles, objectif, moyen }
    retouches: 0, historique: [], // sessions retirées ou ajoutées à la main ; états précédents (bouton « Annuler »)
    fichier: null, conflitAnnee: null, derniereDemande: null,
    nomFichier: "", annee: null, communes: [], params: {}, imposes: [], sessions: [], modele: null, resultat: null, compteur: 0,
  };
  let carte = null;
  let calqueLiens = null;
  let calqueCommunes = null;
  let massifs = null; // quelques points par grand massif (donnees/massifs.json, écrit à la main) ; null si le fichier n'a pas pu être lu
  let selecteur = null; // cases à cocher de la carte (liens, massifs)
  let recadrer = true; // recadrer la carte au prochain affichage (nouveau fichier seulement)
  const BOUTONS_RESULTAT = ["telecharger-repartition", "telecharger-carte", "lancer-en-ligne"];

  /** Téléchargements et calcul définitif possibles seulement quand une répartition à jour est affichée. */
  function boutonsResultat(actifs) {
    for (const id of BOUTONS_RESULTAT) $(id).disabled = !actifs;
    afficherRecapitulatif();
  }

  /** Pendant un calcul, l'ancienne répartition reste visible, mais on ne peut plus agir dessus. */
  function actionsPossibles(oui) {
    for (const id of ["ajouter", "ajouter-impose"]) $(id).disabled = !oui;
    $("reproposer").setAttribute("aria-disabled", String(!oui));
    $("sessions").inert = !oui;
  }

  function echapper(texte) {
    return String(texte).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  }

  const PREFIXES = { erreur: "Erreur : ", alerte: "À noter : " };

  /** Liste de messages [classe, texte, détails] ; les détails sont repliés. */
  function messages(liste) {
    if (!liste.length) return "";
    return `<ul class="messages">${liste.map(([classe, texte, details]) => {
      const phrase = `${PREFIXES[classe] ? `<b>${PREFIXES[classe]}</b>` : ""}${echapper(texte)}`;
      if (!details) return `<li class="${classe}">${phrase}</li>`;
      return `<li class="${classe}"><details><summary>${phrase}</summary><ul>${details.map((d) => `<li>${echapper(d)}</li>`).join("")}</ul></details></li>`;
    }).join("")}</ul>`;
  }

  function pluriel(n, mot) {
    return `${n} ${n > 1 ? mot.split(" ").map((m) => `${m}s`).join(" ") : mot}`;
  }

  /**
   * Ligne d'état, en bas de l'étape 2 : ce que la dernière action a changé, avec « Annuler ».
   * `discrete` : annonce aux lecteurs d'écran seulement (rien à annuler, le bilan est à l'écran).
   */
  function dire(texte, discrete) {
    $("annonce").textContent = texte;
    $("ligne-etat").classList.toggle("discrete", Boolean(discrete));
    $("annuler").hidden = Boolean(discrete) || !etat.historique.length;
  }

  async function chargerDonnees() {
    const lire = (nom) => fetch(`donnees/${nom}`).then((r) => {
      if (!r.ok) throw new Error(`donnees/${nom} : ${r.status}`);
      return r.json();
    });
    const [communes, info, regles] = await Promise.all(["communes.json", "trajets/index.json", "regles.json"].map(lire));
    for (const c of communes) etat.referentiel.set(c.code, c);
    // Les trajets d'un département ne sont chargés qu'au dépôt d'un fichier qui en a besoin.
    etat.codesTrajets = communes.map((c) => c.code);
    etat.trajets = M.indexerTrajets(etat.codesTrajets, []);
    etat.infoTrajets = info;
    etat.regles = regles;
    etat.params = { ...regles.defauts };
    afficherInfoTrajets();
    // Repère visuel seulement : sans ce fichier, la page marche et la carte s'affiche sans les massifs.
    lire("massifs.json").then((donnees) => {
      massifs = donnees;
      if (carte) ajouterMassifs();
    }).catch((erreur) => console.warn(erreur));
  }

  function dateFr(iso) {
    return iso ? new Date(iso + "T12:00:00").toLocaleDateString("fr-FR", { day: "numeric", month: "long", year: "numeric" }) : "?";
  }

  /** Date de mise à jour des temps de trajet IGN, affichée dès l'ouverture de la page. */
  function afficherInfoTrajets() {
    const info = etat.infoTrajets;
    const deps = Object.keys(info.departements).sort();
    const regionaux = deps.filter((d) => info.departements[d].precalcul_regional);
    const periode = info.date_min === info.date_max ? `le ${dateFr(info.date_max)}` : `entre le ${dateFr(info.date_min)} et le ${dateFr(info.date_max)}`;
    $("info-trajets").textContent =
      `Temps de trajet : ${info.paires.toLocaleString("fr-FR")} trajets calculés par l'IGN ${periode}` +
      ` (départements ${deps.join(", ")}${regionaux.length ? ` ; précalcul complet pour ${regionaux.join(", ")}` : ""}).` +
      ` Un trajet absent est estimé à partir de la distance (à 20 min près dans 9 cas sur 10).`;
  }

  /** Charge les trajets IGN des départements du fichier ; sinon, repli sur l'estimation. */
  async function chargerTrajets(communes) {
    const info = etat.infoTrajets;
    const departements = [...new Set(communes.map((c) => M.departementDuCode(c.code)))].sort();
    const anomalies = [];
    const sans = departements.filter((d) => !info.departements[d]);
    if (sans.length) {
      anomalies.push({ message: `pas de temps de trajet IGN pour le département ${sans.join(", ")} : trajets estimés à partir de la distance`, ligne: null, bloquante: false });
    }
    await Promise.all(departements.filter((d) => info.departements[d] && !etat.departementsCharges.has(d)).map(async (d) => {
      try {
        const r = await fetch(`donnees/trajets/${d}.json`);
        if (!r.ok) throw new Error(`réponse ${r.status}`);
        M.ajouterTrajets(etat.trajets, etat.codesTrajets, (await r.json()).paires);
        etat.departementsCharges.add(d);
      } catch (e) {
        anomalies.push({ message: `temps de trajet du département ${d} illisibles (${e.message}) : trajets estimés à partir de la distance`, ligne: null, bloquante: false });
      }
    }));
    const vieux = departements.filter((d) => info.departements[d]).map((d) => info.departements[d].date_max).sort()[0];
    return { anomalies, vieux };
  }

  // ------------------------------------------------------------ étape 1

  function initialiserAnnee() {
    const actuelle = new Date().getFullYear();
    for (let a = 2025; a <= Math.max(2035, actuelle + 3); a++) {
      const option = new Option(String(a), String(a), false, a === actuelle + 1);
      $("annee").add(option);
    }
    $("annee").add(new Option("Essai (sans historique)", M.ESSAI));
  }

  function lireCsv(texte) {
    texte = texte.replace(/^﻿/, "");
    // Séparateur : le plus fréquent des premières lignes (un titre peut précéder les en-têtes).
    const debut = texte.split(/\r?\n/, 10).join("\n");
    const compte = (s) => debut.split(s).length;
    const sep = [";", "\t", ","].reduce((a, b) => (compte(b) > compte(a) ? b : a));
    const lignes = [];
    let ligne = [];
    let champ = "";
    let guillemets = false;
    for (let i = 0; i < texte.length; i++) {
      const c = texte[i];
      if (guillemets) {
        if (c === '"' && texte[i + 1] === '"') { champ += '"'; i++; }
        else if (c === '"') guillemets = false;
        else champ += c;
      } else if (c === '"') guillemets = true;
      else if (c === sep) { ligne.push(champ); champ = ""; }
      else if (c === "\n" || c === "\r") {
        if (c === "\r" && texte[i + 1] === "\n") i++;
        ligne.push(champ); lignes.push(ligne); ligne = []; champ = "";
      } else champ += c;
    }
    if (champ || ligne.length) { ligne.push(champ); lignes.push(ligne); }
    return lignes;
  }

  async function lireFichier(fichier) {
    const extension = fichier.name.slice(fichier.name.lastIndexOf(".")).toLowerCase();
    if (![".ods", ".xlsx", ".csv"].includes(extension)) throw new Error(`format « ${extension} » non accepté : .ods, .xlsx ou .csv attendu`);
    const contenu = await fichier.arrayBuffer();
    const octets = new Uint8Array(contenu);
    if (!octets.length) throw new Error("ce fichier est vide");
    if (String.fromCharCode(...octets.subarray(0, 4)) === "%PDF") throw new Error("ce fichier n'est pas un tableur ; déposez un .ods, .xlsx ou .csv");
    let feuilles;
    if (extension === ".csv") {
      feuilles = [lireCsv(decoder(octets))];
    } else {
      const classeur = XLSX.read(contenu, { type: "array" });
      const noms = classeur.SheetNames;
      if (noms.includes("Communes") && (noms.includes("Sessions") || noms.includes("Lieux de formation"))) {
        throw new Error("ce classeur est déjà une répartition ; déposez la liste des communes de départ");
      }
      feuilles = noms.map((nom) => XLSX.utils.sheet_to_json(classeur.Sheets[nom], { header: 1, raw: true, defval: "", blankrows: true }));
    }
    feuilles = feuilles.map((f) => f.map((l) => l.map((v) => (v == null ? "" : String(v)))));
    if (!feuilles.some((f) => f.some((l) => l.some((v) => v.trim())))) throw new Error("ce fichier est vide");
    // Les en-têtes peuvent suivre un titre, ou être sur une autre feuille que la première.
    for (const f of feuilles) {
      const i = M.trouverEntetes(f);
      if (i >= 0) return { entetes: f[i], lignes: f.slice(i + 1), premiere: i + 2 };
    }
    const premiereFeuille = feuilles[0].length ? feuilles[0] : [[]];
    return { entetes: premiereFeuille[0], lignes: premiereFeuille.slice(1), premiere: 2 };
  }

  /** Texte d'un CSV : UTF-8, UTF-16 (« Texte Unicode » d'Excel) ou Windows-1252. */
  function decoder(octets) {
    if (octets[0] === 0xff && octets[1] === 0xfe) return new TextDecoder("utf-16le").decode(octets);
    if (octets[0] === 0xfe && octets[1] === 0xff) return new TextDecoder("utf-16be").decode(octets);
    try { return new TextDecoder("utf-8", { fatal: true }).decode(octets); }
    catch (e) { return new TextDecoder("windows-1252").decode(octets); }
  }

  async function completerGeoApi(codes) {
    const manquants = codes.filter((c) => !etat.referentiel.has(c));
    const departements = [...new Set(manquants.map(M.departementDuCode))];
    const anomalies = [];
    await Promise.all(departements.map(async (dep) => {
      const url = `https://geo.api.gouv.fr/departements/${dep}/communes?fields=nom,code,centre,mairie,population,codeDepartement&format=json`;
      try {
        const r = await fetch(url);
        if (!r.ok) throw new Error(`réponse ${r.status}`);
        for (const e of await r.json()) {
          const info = M.infoGeoApi(e);
          if (!etat.referentiel.has(info.code)) etat.referentiel.set(info.code, info);
        }
      } catch (e) {
        anomalies.push({ message: `geo.api.gouv.fr injoignable pour le département ${dep} (${e.message}) : réessayer plus tard`, ligne: null, bloquante: true });
      }
    }));
    return anomalies;
  }

  function anneeChoisie() {
    return $("annee").value === M.ESSAI ? M.ESSAI : Number($("annee").value);
  }

  let numeroDepot = 0;

  async function traiterFichier(fichier) {
    const numero = ++numeroDepot;
    const depasse = () => numero !== numeroDepot; // un autre fichier a été déposé depuis
    numeroCalcul += 1; // une proposition encore en calcul porte sur l'ancienne liste
    etat.fichier = { fichier, accepte: false };
    const zone = $("resultat-controle");
    zone.innerHTML = messages([["ok", `Lecture de ${fichier.name}…`]]);
    ["etape-sessions", "etape-calcul"].forEach((id) => ($(id).hidden = true));
    etape(1);
    let anomalies = [];
    let communes = [];
    try {
      const { entetes, lignes, premiere } = await lireFichier(fichier);
      if (depasse()) return;
      const controle = M.controlerTableau(entetes, lignes, premiere);
      anomalies = anomalies.concat(controle.anomalies);
      if (!controle.anomalies.some((a) => a.bloquante)) {
        anomalies = anomalies.concat(await completerGeoApi(controle.communes.map((c) => c.code)));
        const enrichi = M.enrichir(controle.communes, etat.referentiel);
        anomalies = anomalies.concat(enrichi.anomalies);
        communes = enrichi.communes;
        if (!anomalies.some((a) => a.bloquante)) anomalies = anomalies.concat((await chargerTrajets(communes)).anomalies);
      }
    } catch (e) {
      anomalies.push({ message: `fichier illisible : ${e.message}`, ligne: null, bloquante: true });
    }
    if (depasse()) return;
    // Année lue à la fin : elle a pu changer pendant la lecture. Le renommage du fichier, sans suite pour la personne, n'est pas signalé.
    const annee = anneeChoisie();
    const nom = M.verifierNomFichier(fichier.name, annee);
    if (nom.anomalie && nom.anomalie.bloquante) anomalies.unshift(nom.anomalie);
    const erreurs = anomalies.filter((a) => a.bloquante);
    const alertes = anomalies.filter((a) => !a.bloquante);
    const liste = erreurs.map((a) => ["erreur", M.texteAnomalie(a)]).concat(alertes.map((a) => ["alerte", M.texteAnomalie(a)]));
    if (erreurs.length) {
      zone.innerHTML = `<p><b>Fichier refusé : ${pluriel(erreurs.length, "point")} à corriger.</b> Corrigez le fichier dans votre tableur, puis déposez-le à nouveau.</p>` + messages(liste);
      zone.scrollIntoView({ behavior: "smooth", block: "start" });
      return;
    }
    const pc = communes.filter((c) => c.categorie === "PC").length;
    const api = communes.filter((c) => c.sourcePopulation === "geo.api.gouv.fr").length;
    zone.innerHTML = messages([["ok", `Fichier accepté : ${communes.length} communes (${pc} PC, ${communes.length - pc} TPC).` +
      (api ? ` Population prise sur geo.api.gouv.fr pour ${api} commune(s).` : "")]].concat(liste));
    etat.fichier.accepte = true;
    Object.assign(etat, {
      communes, annee, nomFichier: nom.attendu, conflitAnnee: null,
      modele: null, resultat: null, sessions: [], auto: null, reference: null, retouches: 0, historique: [],
    });
    $("sessions").innerHTML = "";
    recadrer = true;
    etat.imposes = etat.imposes.filter((l) => communes.some((c) => c.code === l.code));
    afficherImposes();
    remplirListeCommunes();
    ["etape-sessions", "etape-calcul"].forEach((id) => ($(id).hidden = false));
    etape(2);
    $("etape-sessions").scrollIntoView({ behavior: "smooth", block: "start" });
    proposer();
  }

  /** Année changée après le dépôt : la répartition ne dépend pas d'elle, seuls les noms et la demande changent. */
  function changerAnnee() {
    const depose = etat.fichier;
    if (!depose) return;
    if (!depose.accepte) { traiterFichier(depose.fichier); return; }
    etat.annee = anneeChoisie();
    const nom = M.verifierNomFichier(depose.fichier.name, etat.annee);
    etat.nomFichier = nom.attendu;
    etat.conflitAnnee = nom.anomalie && nom.anomalie.bloquante ? nom.anomalie.message : null;
    afficherRecapitulatif();
  }

  // ------------------------------------------------------------ règles

  // Bornes du calcul en ligne (executer.py) : au-delà, la demande serait refusée.
  const NOMS_REGLES = { T: "Trajet maximal", Q: "Maximum par session", L: "Minimum par session", f: "Sessions PC au plus", k: "Sessions TPC au plus" };
  const BORNES = { T: [5, 240], Q: [1, 200], L: [1, 200], f: [1, 500], k: [1, 500] };

  function initialiserParametres() {
    $("params").innerHTML = Object.entries(M.LIBELLES).map(([cle, libelle]) =>
      `<label>${echapper(libelle)}<input type="number" min="${BORNES[cle][0]}" max="${BORNES[cle][1]}" step="1" id="param-${cle}" value="${etat.params[cle]}" aria-describedby="erreur-${cle}">` +
      `<span class="erreur-champ" id="erreur-${cle}" role="alert" hidden></span></label>`).join("");
    for (const cle of Object.keys(M.LIBELLES)) {
      $(`param-${cle}`).addEventListener("change", (e) => {
        const valeur = Number(e.target.value);
        const essai = { ...etat.params, [cle]: valeur };
        const [mini, maxi] = BORNES[cle];
        let refus = "";
        if (!e.target.value || !Number.isInteger(valeur) || valeur < mini || valeur > maxi) refus = `Entrez un nombre entre ${mini} et ${maxi}.`;
        else if (essai.L > essai.Q) refus = "Le minimum de coordonnateurs par session dépasse le maximum.";
        $(`erreur-${cle}`).hidden = !refus;
        $(`erreur-${cle}`).textContent = refus && `${refus} Valeur gardée : ${etat.params[cle]}.`;
        if (refus) { e.target.value = etat.params[cle]; return; }
        if (valeur === etat.params[cle]) return;
        memoriserEtat();
        etat.params = essai;
        proposer(`${NOMS_REGLES[cle]} ${valeur}`);
      });
    }
  }

  function afficherParametres() {
    for (const cle of Object.keys(M.LIBELLES)) {
      $(`param-${cle}`).value = etat.params[cle];
      $(`erreur-${cle}`).hidden = true;
    }
  }

  /** « Trajet maximal… : 20 (habituel : 60) » pour chaque règle modifiée. */
  function reglesModifiees() {
    const habituel = etat.regles.defauts;
    return Object.entries(M.LIBELLES).filter(([cle]) => etat.params[cle] !== habituel[cle])
      .map(([cle]) => `${NOMS_REGLES[cle]} ${etat.params[cle]} (habituel : ${habituel[cle]})`);
  }

  function reglesHabituelles() {
    memoriserEtat();
    etat.params = { ...etat.regles.defauts };
    afficherParametres();
    proposer("Règles habituelles remises");
  }

  // ------------------------------------------------------------ annuler

  /** Garde l'état avant une action de l'étape 2, pour le bouton « Annuler ». */
  function memoriserEtat() {
    const { params, imposes, sessions, auto, reference, retouches } = etat;
    // Pendant un calcul, les sessions affichées sont celles d'avant : l'état déjà gardé suffit.
    if (calculEnCours && etat.historique.length) return;
    etat.historique.push({ params, imposes, sessions, auto, reference, retouches });
    if (etat.historique.length > 30) etat.historique.shift();
  }

  function annuler() {
    const avant = etat.historique.pop();
    if (!avant) return;
    numeroCalcul += 1; // abandonne un calcul en cours
    Object.assign(etat, avant);
    afficherParametres();
    afficherImposes();
    if (!etat.auto) { proposer("Action annulée"); return; }
    actionsPossibles(true);
    etat.modele = null;
    recalculer("Action annulée");
    $("sessions").focus({ preventScroll: true });
  }

  // ------------------------------------------------------------ étape 2

  /** Étape en cours dans la barre du haut. */
  function etape(n) {
    for (let i = 1; i <= 3; i++) {
      const li = $(`nav-${i}`);
      li.classList.toggle("active", i === n);
      li.classList.toggle("faite", i < n);
      if (i === n) li.setAttribute("aria-current", "step");
      else li.removeAttribute("aria-current");
    }
  }

  let fil = null;
  let numeroCalcul = 0;
  let filOccupe = false;
  let calculEnCours = false; // proposition en préparation : la répartition affichée est périmée

  /** Proposition dans un fil à part (calcul.js) ; dans la page elle-même si le navigateur le refuse. */
  function calculerProposition(numero) {
    const donnees = { communes: etat.communes, minutes: etat.trajets.minutes, regles: etat.regles, params: paramsCalcul() };
    const dansLaPage = () => new Promise((ok) => setTimeout(() => {
      const p = M.proposerSessions(M.construireModele(donnees.communes, etat.trajets, donnees.regles, donnees.params));
      ok({ sessions: p.sessions, recherche: p.recherche });
    }, 30));
    // Un calcul encore en cours est devenu inutile (règles changées) : on l'arrête au lieu d'attendre sa fin.
    if (fil && filOccupe) { fil.terminate(); fil = null; }
    try {
      if (!fil) fil = new Worker("calcul.js?v=68fba82dd3");
    } catch (e) {
      return dansLaPage();
    }
    filOccupe = true;
    return new Promise((ok, echec) => {
      fil.onmessage = (e) => {
        filOccupe = false;
        if (numero !== numeroCalcul) return;
        if (e.data.erreur) echec(new Error(e.data.erreur));
        else ok(e.data);
      };
      fil.onerror = (e) => {
        e.preventDefault();
        filOccupe = false;
        fil.terminate();
        fil = null;
        dansLaPage().then(ok, echec);
      };
      fil.postMessage(donnees);
    });
  }

  /** Choix automatique des lieux de formation (liste nouvelle, sans répartition antérieure). `action` : ce qui l'a demandé. */
  function proposer(action) {
    const numero = ++numeroCalcul;
    const perdues = etat.retouches;
    calculEnCours = true;
    // Hauteur gardée pendant le calcul : les boutons ne sautent pas sous le pointeur.
    $("bilan").style.minHeight = `${$("bilan").offsetHeight}px`;
    $("bilan").innerHTML = `<p class="attente" role="status">Recherche des meilleurs lieux de formation… (quelques secondes)</p>`;
    dire(action ? `${action}. Recherche des meilleurs lieux…` : "Recherche des meilleurs lieux de formation…", !action);
    boutonsResultat(false);
    actionsPossibles(false);
    viderCarte();
    calculerProposition(numero)
      .then((proposition) => {
        if (numero !== numeroCalcul) return; // un calcul plus récent a été lancé
        etat.modele = M.construireModele(etat.communes, etat.trajets, etat.regles, paramsCalcul());
        etat.sessions = proposition.sessions.map((s) => ({ ...s }));
        etat.resultat = M.reaffecter(etat.modele, etat.sessions);
        etat.retouches = 0;
        noterProposition();
        calculEnCours = false;
        const remplacees = perdues ? ` (${pluriel(perdues, "changement manuel")} ${perdues > 1 ? "remplacés" : "remplacé"})` : "";
        afficherResultat(action && action + remplacees);
      })
      .catch((e) => {
        if (numero !== numeroCalcul) return;
        calculEnCours = false;
        etat.modele = etat.resultat = null;
        $("sessions").innerHTML = "";
        dire(`Répartition impossible : ${e.message}`, !action);
        $("bilan").innerHTML = messages([["erreur", `Répartition impossible : ${e.message}`]]);
        $("bilan").style.minHeight = "";
      })
      .finally(() => { if (numero === numeroCalcul) actionsPossibles(true); });
  }

  /** Repères de comparaison : la proposition automatique, et la même sans lieu imposé (mêmes règles). */
  function noterProposition() {
    const regles = JSON.stringify(etat.params);
    const repere = { objectif: etat.resultat.objectif.total, moyen: statistiques().moyen, complete: repartitionComplete() };
    etat.auto = repere;
    if (!etat.imposes.length) etat.reference = { ...repere, regles };
    else if (etat.reference && etat.reference.regles !== regles) etat.reference = null;
  }

  /** Vrai si tout le monde est placé et chaque session au complet : sinon, comparer les scores tromperait. */
  function repartitionComplete() {
    const { affectation, deficits } = etat.resultat;
    return !deficits.size && etat.communes.every((c) => affectation.get(c.code) != null);
  }

  function remplirListeCommunes() {
    $("liste-communes").innerHTML = etat.communes
      .map((c) => `<option value="${echapper(`${c.nom} (${c.code})`)}"></option>`).join("");
  }

  /** Règles et lieux imposés, tels que le moteur les attend. */
  function paramsCalcul() {
    return { ...etat.params, imposes: etat.imposes.map((l) => ({ ...l })) };
  }

  function refuserSaisie(champ, message) {
    champ.setCustomValidity(message);
    champ.reportValidity();
    champ.addEventListener("input", () => champ.setCustomValidity(""), { once: true });
  }

  /** Commune du fichier écrite dans un champ (« Nom (code) », code ou nom), ou null après un message. */
  function communeSaisie(champ) {
    const saisie = champ.value.trim();
    const code = ((saisie.match(/\(([0-9AB]{5})\)$/) || [])[1] || saisie).toUpperCase();
    const complet = /^\d{4}$/.test(code) ? `0${code}` : code; // zéro initial oublié
    let trouvees = etat.communes.filter((c) => c.code === complet);
    if (!trouvees.length) trouvees = etat.communes.filter((c) => M.normaliserEntete(c.nom) === M.normaliserEntete(saisie));
    if (trouvees.length === 1) return trouvees[0];
    refuserSaisie(champ, trouvees.length ? "Plusieurs communes portent ce nom : choisissez-la dans la liste" : "Commune absente du fichier");
    return null;
  }

  function nomCommune(code) {
    const c = etat.communes.find((x) => x.code === code);
    return c ? `${c.nom} (${c.code})` : code;
  }

  function imposerLieu() {
    const champ = $("lieu-impose");
    const commune = communeSaisie(champ);
    if (!commune) return;
    const lieu = { code: commune.code, type: $("type-impose").value || null };
    if (!M.typesImposes(modeleCourant(), lieu).length) {
      refuserSaisie(champ, `Commune trop petite (${commune.population} habitants) pour une session PC : choisissez TPC`);
      return;
    }
    memoriserEtat();
    etat.imposes = etat.imposes.filter((l) => l.code !== lieu.code).concat([lieu]);
    champ.value = "";
    afficherImposes();
    proposer(`${commune.nom} imposée`);
  }

  function afficherImposes() {
    const zone = $("lieux-imposes");
    zone.replaceChildren(...etat.imposes.map((lieu) => {
      const li = document.createElement("li");
      li.className = "ok";
      li.append(`${nomCommune(lieu.code)}${lieu.type ? `, session ${lieu.type}` : ""} `);
      const bouton = Object.assign(document.createElement("button"), { className: "second", textContent: "Ne plus imposer" });
      bouton.setAttribute("aria-label", `Ne plus imposer ${nomCommune(lieu.code)}`);
      bouton.addEventListener("click", () => {
        memoriserEtat();
        etat.imposes = etat.imposes.filter((l) => l.code !== lieu.code);
        afficherImposes();
        proposer(`${nomCommune(lieu.code)} n'est plus imposée`);
        $("lieu-impose").focus();
      });
      li.append(bouton);
      return li;
    }));
    if (etat.imposes.length) $("imposer").open = true;
  }

  function ajouterSession() {
    const commune = communeSaisie($("nouveau-pivot"));
    if (!commune) return;
    memoriserEtat();
    etat.compteur += 1;
    etat.retouches += 1;
    etat.sessions = etat.sessions.concat([{ id: `N${etat.compteur}_${commune.code}`, pivot: commune.code, type: $("nouveau-type").value }]);
    $("nouveau-pivot").value = "";
    recalculer(`Session ajoutée à ${commune.nom}`);
  }

  function retirerSession(id) {
    const boutons = () => [...$("sessions").querySelectorAll("[data-retirer]")];
    const rang = boutons().findIndex((b) => b.dataset.retirer === id);
    const nom = nomPivot(id);
    memoriserEtat();
    etat.retouches += 1;
    etat.sessions = etat.sessions.filter((s) => s.id !== id);
    recalculer(`Session de ${nom} retirée`);
    // Le tableau est refait : le focus reste au même endroit, pour enchaîner au clavier.
    (boutons()[Math.min(rang, boutons().length - 1)] || $("annuler")).focus({ preventScroll: true });
  }

  function modeleCourant() {
    if (!etat.modele) etat.modele = M.construireModele(etat.communes, etat.trajets, etat.regles, paramsCalcul());
    return etat.modele;
  }

  function recalculer(action) {
    calculEnCours = false;
    modeleCourant().params = paramsCalcul();
    if (!etat.sessions.length) {
      $("bilan").innerHTML = messages([["erreur", "Aucune session : ajoutez au moins une session."]]);
      $("bilan").style.minHeight = "";
      $("sessions").innerHTML = "";
      viderCarte();
      etat.resultat = null;
      boutonsResultat(false);
      dire(`${action} : aucune session.`);
      return;
    }
    const avant = etat.resultat && statistiques().moyen;
    etat.resultat = M.reaffecter(etat.modele, etat.sessions);
    afficherResultat(action, avant);
  }

  function statistiques() {
    const { modele, resultat } = etat;
    const parId = new Map(resultat.sessions.map((s) => [s.id, s]));
    let cc = 0, minutes = 0, max = 0, estimes = 0;
    const nonAffectees = [];
    for (const c of etat.communes) {
      const sid = resultat.affectation.get(c.code);
      if (sid == null) { nonAffectees.push(c); continue; }
      const q = modele.q.get(c.code);
      const t = modele.tau.get(`${c.code}|${parId.get(sid).pivot}`);
      cc += q; minutes += q * t; max = Math.max(max, t);
      if (modele.estimes.has(`${c.code}|${parId.get(sid).pivot}`)) estimes += 1;
    }
    return { cc, moyen: cc ? minutes / cc : 0, max, nonAffectees, estimes };
  }

  /** `action` : ce qui vient d'être fait (ligne d'état) ; `avant` : trajet moyen précédent. */
  function afficherResultat(action, avant) {
    const { resultat, params } = etat;
    const s = statistiques();
    const nTPC = resultat.sessions.filter((x) => x.type === "TPC").length;
    const nPC = resultat.sessions.length - nTPC;
    const tuile = (valeur, libelle) => `<div><b>${valeur}</b><span>${libelle}</span></div>`;
    let html = `<div class="bilan">${[
      tuile(`${nPC} / ${params.f}`, "sessions PC (maximum)"),
      tuile(`${nTPC} / ${params.k}`, "sessions TPC (maximum)"),
      tuile(s.cc, "coordonnateurs affectés"),
      tuile(`${virgule(s.moyen)}<small> min</small>`, "trajet moyen"),
      tuile(`${s.max}<small> min</small>`, "trajet le plus long"),
      tuile(s.nonAffectees.length, "communes sans session"),
    ].join("")}</div>`;
    const liste = [];
    if (s.nonAffectees.length) {
      liste.push(["erreur", `${pluriel(s.nonAffectees.length, "commune")} sans session : aucun lieu à ${params.T} min ou moins, ou sessions pleines.`,
        s.nonAffectees.map((c) => `${c.nom} (${c.code})`)]);
    }
    if (resultat.deficits.size) {
      liste.push(["alerte", `${pluriel(resultat.deficits.size, "session")} sous le minimum de ${params.L} coordonnateurs.`,
        [...resultat.deficits].map(([id, manque]) => `${nomPivot(id)} : ${params.L - manque} sur ${params.L}`)]);
    }
    if (resultat.sessionsVides.length) {
      liste.push(["alerte", `${pluriel(resultat.sessionsVides.length, "session")} sans commune, retirée${resultat.sessionsVides.length > 1 ? "s" : ""} du tableau.`, resultat.sessionsVides.map(nomPivot)]);
    }
    for (const a of resultat.alertes) liste.push(["alerte", a]);
    if (s.estimes) {
      liste.push(["alerte", `${pluriel(s.estimes, "trajet estimé")} à partir de la distance, en tirets sur la carte : à 20 min près dans 9 cas sur 10. Le calcul définitif utilise les temps de l'IGN.`]);
    }
    const modifiees = reglesModifiees();
    if (modifiees.length) html += `<div class="ligne"><p><b>Règles modifiées.</b> ${echapper(modifiees.join(" ; "))}.</p><button class="second" id="habituelles">Valeurs habituelles</button></div>`;
    html += messages(liste);
    html += blocQualite();
    $("bilan").innerHTML = html;
    $("bilan").style.minHeight = "";
    if (modifiees.length) $("habituelles").addEventListener("click", () => { reglesHabituelles(); $("sessions").focus({ preventScroll: true }); });
    etat.couleurs = attribuerCouleurs(resultat.sessions);
    const ecart = avant == null ? 0 : s.moyen - avant;
    const chiffres = `${pluriel(resultat.sessions.length, "session")}, trajet moyen ${virgule(s.moyen)} min` +
      (Math.abs(ecart) >= 0.05 ? ` (${ecart > 0 ? "+" : "−"}${virgule(Math.abs(ecart))})` : "") +
      (s.nonAffectees.length ? `, ${pluriel(s.nonAffectees.length, "commune")} sans session` : "");
    if (action) dire(`${action} : ${chiffres}.`);
    else dire(`Répartition prête : ${chiffres}. Contrôle : ${NIVEAUX[etat.qualite.niveau][1]}.`, true);
    boutonsResultat(true);
    afficherSessions();
    afficherCarte();
  }

  const NIVEAUX = {
    bonne: ["ok", "Règles respectées", "Toutes les règles sont respectées et les trajets viennent surtout de l'IGN."],
    "a-verifier": ["alerte", "À vérifier", "Les règles strictes sont respectées, mais un point mérite un coup d'œil."],
    "a-corriger": ["erreur", "À corriger", "Au moins une règle stricte n'est pas respectée : ajoutez ou déplacez des sessions."],
  };

  function virgule(x) {
    return x.toFixed(1).replace(".", ",");
  }

  function pourcent(x) {
    return `${Math.round(x * 100)} %`;
  }

  /** Indicateur de qualité : contrôle indépendant de la répartition affichée (moteur.controlerSolution). */
  function blocQualite() {
    const q = M.controlerSolution(etat.modele, etat.resultat);
    etat.qualite = q;
    const comparaison = comparer(q);
    const [classe, titre, phrase] = NIVEAUX[q.niveau];
    const i = q.indicateurs;
    const reperes = [
      `${pourcent(i.part30)} des coordonnateurs à 30 min ou moins`,
      `sessions remplies à ${pourcent(i.remplissage)} en moyenne`,
      `${pourcent(1 - i.partEstimee)} des trajets utilisés calculés par l'IGN`,
    ];
    const lignes = q.controles.map((c) => `<li class="${c.ok ? "ok" : c.grave ? "erreur" : "alerte"}">${c.ok ? "✓" : "✗"} ${echapper(c.libelle)}` +
      `${c.ok ? "" : ` (${echapper(c.detail)})`}</li>`).join("");
    return `<div class="qualite ${classe}"><p><b>Contrôle :</b><span class="badge">${titre}</span></p><p>${phrase}</p>
      <p>${reperes.join(" ; ")}.</p>${comparaison && `<p>${comparaison}</p>`}
      <details><summary>Contrôle règle par règle</summary><ul class="messages">${lignes}</ul></details></div>`;
  }

  // Au-delà de cette hausse du score, la répartition passe « à vérifier » même si les règles sont respectées.
  const HAUSSE_A_VERIFIER = 0.1;

  /** Écart à la proposition automatique (sans lieu imposé si on la connaît), en une phrase. */
  function comparer(q) {
    const repere = etat.reference || etat.auto;
    // Une commune sans session baisse le score : la comparaison n'aurait pas de sens.
    if (!repere || !repere.complete || !repartitionComplete()) return "";
    const hausse = q.objectif.total / repere.objectif - 1;
    if (Math.abs(hausse) < 0.0005 || hausse > 10) return "";
    if (hausse > HAUSSE_A_VERIFIER && q.niveau === "bonne") q.niveau = "a-verifier";
    const moyen = q.indicateurs.moyen;
    return `Avec vos modifications, le score (trajets et taille des lieux) est ${hausse > 0 ? "moins bon" : "meilleur"} de ${virgule(Math.abs(hausse) * 100)} % que celui de la proposition automatique` +
      `${etat.reference && etat.imposes.length ? " sans lieu imposé" : ""} ; trajet moyen ${virgule(moyen)} min au lieu de ${virgule(repere.moyen)}.`;
  }

  function nomPivot(idSession) {
    const session = etat.sessions.find((x) => x.id === idSession);
    const commune = session && etat.modele.parCode.get(session.pivot);
    return commune ? commune.nom : idSession;
  }

  /** Couleur d'une session (par son rang dans resultat.sessions). */
  function couleur(index) {
    const session = etat.resultat && etat.resultat.sessions[index];
    return (session && etat.couleurs && etat.couleurs.get(session.id)) || COULEURS[index % COULEURS.length];
  }

  /**
   * Couleurs des sessions : deux lieux proches n'ont pas la même couleur (10 couleurs pour souvent
   * plus de 40 sessions). Coloration gloutonne : chaque session prend la couleur la moins employée
   * parmi ses voisines les plus proches déjà colorées.
   */
  function attribuerCouleurs(sessions) {
    const pos = sessions.map((s) => etat.modele.parCode.get(s.pivot));
    const d2 = (a, b) => (a.lat - b.lat) ** 2 + ((a.lon - b.lon) * 0.7) ** 2;
    const voisins = 8;
    const attribuees = new Map();
    const ordre = sessions.map((_, i) => i).sort((a, b) => pos[b].lat - pos[a].lat || pos[a].lon - pos[b].lon);
    const couleurDe = new Array(sessions.length);
    for (const i of ordre) {
      const proches = ordre.filter((j) => j !== i && couleurDe[j] != null)
        .sort((a, b) => d2(pos[i], pos[a]) - d2(pos[i], pos[b])).slice(0, voisins);
      const penalite = new Array(COULEURS.length).fill(0);
      proches.forEach((j, rang) => { penalite[couleurDe[j]] += voisins - rang; });
      let meilleure = 0;
      for (let c = 1; c < COULEURS.length; c++) if (penalite[c] < penalite[meilleure]) meilleure = c;
      couleurDe[i] = meilleure;
      attribuees.set(sessions[i].id, COULEURS[meilleure]);
    }
    return attribuees;
  }

  const TRIS = {
    nom: (a, b) => a.pivot.nom.localeCompare(b.pivot.nom, "fr"),
    trajet: (a, b) => b.maxT - a.maxT,
    charge: (a, b) => a.charge - b.charge,
  };

  function afficherSessions() {
    const { resultat, modele } = etat;
    // Trier l'affichage seulement : la couleur suit le rang dans resultat.sessions.
    const vues = resultat.sessions.map((session, i) => {
      const membres = etat.communes.filter((c) => resultat.affectation.get(c.code) === session.id);
      return { session, i, membres, pivot: modele.parCode.get(session.pivot), charge: resultat.charge.get(session.id),
        maxT: Math.max(...membres.map((c) => modele.tau.get(`${c.code}|${session.pivot}`))) };
    }).sort((a, b) => TRIS[$("tri").value](a, b) || TRIS.nom(a, b));
    const lignes = vues.map(({ session, i, membres, pivot, charge, maxT }) => {
      return `<tr><th scope="row"><span class="pastille" style="background:${couleur(i)}"></span>${echapper(pivot.nom)} <small>(${pivot.code})</small></th>
        <td>${session.type}</td><td class="n">${charge}</td><td class="n">${membres.length}</td>
        <td class="n">${maxT} min</td><td>${echapper(pivot.territoire)}</td>
        <td>${M.estImposee(modele, resultat.sessions, session) ? "Lieu imposé"
    : `<button class="second" data-retirer="${echapper(session.id)}" aria-label="Retirer la session ${session.type} de ${echapper(pivot.nom)}, ${charge} coordonnateurs">Retirer</button>`}</td></tr>`;
    });
    $("sessions").innerHTML = `<table><caption class="invisible">Sessions proposées, une ligne par session</caption><thead><tr>${["Lieu de formation", "Pour les communes", "Coordonnateurs", "Communes rattachées", "Trajet max", "Territoire"].map((t) => `<th scope="col">${t}</th>`).join("")}<th scope="col"><span class="invisible">Action</span></th></tr></thead><tbody>${lignes.join("")}</tbody></table>`;
    $("sessions").querySelectorAll("[data-retirer]").forEach((b) => b.addEventListener("click", () => retirerSession(b.dataset.retirer)));
  }

  /** Tracé d'un massif : ses quelques points reliés par une courbe douce (angles coupés trois fois). */
  function courbe(points) {
    for (let tour = 0; tour < 3; tour++) {
      const lisse = [points[0]];
      for (let i = 1; i < points.length; i++) {
        const [a, b] = [points[i - 1], points[i]];
        for (const t of [0.25, 0.75]) lisse.push([a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])]);
      }
      lisse.push(points[points.length - 1]);
      points = lisse;
    }
    return points;
  }

  /** Grands massifs, entre le fond de carte et les liens ; ils ne captent pas la souris. */
  function ajouterMassifs() {
    carte.createPane("massifs").style.zIndex = 350;
    carte.getPane("massifs").style.pointerEvents = "none";
    const traits = L.layerGroup(Object.values(massifs).map((points) => L.polyline(courbe(points),
      { pane: "massifs", interactive: false, color: MASSIF, weight: 8, opacity: 0.85, smoothFactor: 0 })));
    selecteur.addOverlay(traits.addTo(carte), legende("massif", "Grands massifs"));
  }

  function legende(classe, texte) {
    return `<span class="legende ${classe}" aria-hidden="true"></span>${texte}`;
  }

  /** Efface la répartition de la carte ; le fond, les massifs et le zoom restent. */
  function viderCarte() {
    if (!carte) return;
    calqueLiens.clearLayers();
    calqueCommunes.clearLayers();
  }

  /** Trajet d'une commune vers son lieu : long à partir de 90 % du maximum (même seuil que l'Excel définitif). */
  function styleTrajet(commune, lieu) {
    const cle = `${commune}|${lieu}`;
    const minutes = etat.modele.tau.get(cle);
    return { minutes, long: minutes >= 0.9 * etat.params.T, estime: etat.modele.estimes.has(cle) };
  }

  /** Un millier de points et de traits : ils se survolent à la souris, sans arrêter la touche Tab. */
  function horsClavier(trace) {
    return trace.on("add", (e) => e.target.getElement().setAttribute("tabindex", "-1"));
  }

  function afficherCarte() {
    if (typeof L === "undefined") return;
    if (!carte) {
      carte = L.map("carte", { zoomControl: false });
      L.control.zoom({ zoomInTitle: "Zoomer", zoomOutTitle: "Dézoomer" }).addTo(carte);
      carte.attributionControl.setPrefix('<a href="https://leafletjs.com">Leaflet</a>');
      L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 13, attribution: '© <a href="https://www.openstreetmap.org/copyright">les contributeurs d\'OpenStreetMap</a>',
      }).addTo(carte);
      carte.createPane("liens").style.zIndex = 390; // sous les points des communes
      calqueLiens = L.layerGroup().addTo(carte);
      calqueCommunes = L.layerGroup().addTo(carte);
      selecteur = L.control.layers(null, null, { position: "bottomleft", collapsed: window.innerWidth < 700 }).addTo(carte);
      selecteur.addOverlay(calqueLiens, legende("lien", "Liens vers le lieu de formation"));
      const bascule = selecteur.getContainer().querySelector(".leaflet-control-layers-toggle");
      if (bascule) { bascule.title = "Choisir ce que montre la carte"; bascule.setAttribute("aria-label", bascule.title); }
      if (massifs) ajouterMassifs();
    }
    viderCarte();
    const { resultat, modele } = etat;
    const indice = new Map(resultat.sessions.map((s, i) => [s.id, i]));
    const pivots = new Set(resultat.sessions.map((s) => s.pivot));
    for (const c of etat.communes) {
      const sid = resultat.affectation.get(c.code);
      const session = resultat.sessions[indice.get(sid)];
      const teinte = sid == null ? "#000000" : couleur(indice.get(sid));
      const pivot = session ? modele.parCode.get(session.pivot) : null;
      const trajet = pivot && styleTrajet(c.code, pivot.code);
      const accueillies = resultat.sessions.filter((s) => s.pivot === c.code);
      const bulle = `${echapper(c.nom)} (${c.categorie})<br>${pivot ? `Formation à ${echapper(pivot.nom)} : ${trajet.minutes} min${trajet.estime ? " (estimé)" : ""}` : "Sans session"}` +
        accueillies.map((s) => `<br>Accueille une session ${s.type} de ${resultat.charge.get(s.id)} coordonnateurs`).join("");
      if (pivot && pivot.code !== c.code) {
        horsClavier(L.polyline([[c.lat, c.lon], [pivot.lat, pivot.lon]],
          { pane: "liens", color: teinte, weight: trajet.long ? 5 : 2, opacity: trajet.long ? 1 : 0.8, dashArray: trajet.estime ? "2 6" : null }))
          .bindTooltip(bulle, { sticky: true }).addTo(calqueLiens);
      }
      horsClavier(L.circleMarker([c.lat, c.lon], { radius: pivots.has(c.code) ? 9 : 4, color: pivots.has(c.code) ? "#ffffff" : teinte, fillColor: teinte, fillOpacity: pivots.has(c.code) ? 1 : 0.6, weight: pivots.has(c.code) ? 2 : 1 }))
        .bindTooltip(bulle).addTo(calqueCommunes);
      // Plusieurs sessions au même lieu : un petit disque de la couleur d'une autre session.
      const autre = accueillies.find((s) => s.id !== sid);
      if (accueillies.length > 1 && autre) {
        L.circleMarker([c.lat, c.lon], { radius: 4, interactive: false, color: "#ffffff", weight: 1.5, fillColor: couleur(indice.get(autre.id)), fillOpacity: 1 }).addTo(calqueCommunes);
      }
    }
    // Recadrage au premier affichage d'un fichier seulement : un ajout ou un retrait de session garde le zoom choisi.
    if (recadrer) carte.fitBounds(L.latLngBounds(etat.communes.map((c) => [c.lat, c.lon])), { padding: [20, 20] });
    recadrer = false;
  }

  // ------------------------------------------------------- téléchargements

  function telecharger(nom, contenu, type) {
    const lien = document.createElement("a");
    lien.href = URL.createObjectURL(contenu instanceof Blob ? contenu : new Blob([contenu], { type }));
    lien.download = nom;
    document.body.appendChild(lien);
    lien.click();
    lien.remove();
    setTimeout(() => URL.revokeObjectURL(lien.href), 1000);
  }

  function etiquette() {
    return etat.annee === M.ESSAI ? "essai" : `ear${etat.annee}`;
  }

  function nomCommunesCsv() {
    return etat.nomFichier.replace(/\.[^.]+$/, ".csv");
  }

  function nomRepartition() {
    return `repartition_provisoire_${etiquette()}.xlsx`;
  }

  function communesCsv() {
    const cellule = (v) => (/[;"\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : String(v));
    const lignes = [["Code commune", "Commune", "Catégorie", "Territoire EAR", "Population"]]
      .concat(etat.communes.map((c) => [c.code, c.nom, c.categorie, c.territoire, c.population]));
    return "﻿" + lignes.map((l) => l.map(cellule).join(";")).join("\n") + "\n";
  }

  function telechargerRepartition() {
    const { resultat, modele } = etat;
    const parId = new Map(resultat.sessions.map((s) => [s.id, s]));
    const communes = etat.communes.map((c) => {
      const s = parId.get(resultat.affectation.get(c.code));
      const pivot = s ? modele.parCode.get(s.pivot) : null;
      return { "Code commune": c.code, Commune: c.nom, "Catégorie": c.categorie, "Territoire EAR": c.territoire, Population: c.population,
        Coordonnateurs: modele.q.get(c.code), "Lieu de formation": pivot ? pivot.nom : "", "Code du lieu": pivot ? pivot.code : "",
        "Session pour": s ? s.type : "", "Trajet (min)": s ? modele.tau.get(`${c.code}|${s.pivot}`) : "",
        "Source du trajet": !s || s.pivot === c.code ? "" : modele.estimes.has(`${c.code}|${s.pivot}`) ? "estimé" : "IGN" };
    });
    const sessions = resultat.sessions.map((s) => {
      const pivot = modele.parCode.get(s.pivot);
      const membres = etat.communes.filter((c) => resultat.affectation.get(c.code) === s.id);
      return { "Lieu de formation": pivot.nom, "Code du lieu": s.pivot, "Territoire": pivot.territoire, "Session pour": s.type,
        Coordonnateurs: resultat.charge.get(s.id), "Communes rattachées": membres.length,
        "Trajet max (min)": Math.max(...membres.map((c) => modele.tau.get(`${c.code}|${s.pivot}`))) };
    });
    const classeur = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(classeur, XLSX.utils.json_to_sheet(sessions), "Lieux de formation");
    XLSX.utils.book_append_sheet(classeur, XLSX.utils.json_to_sheet(communes), "Communes");
    const q = etat.qualite;
    const controles = q.controles.map((c) => ({ "Règle": c.libelle, "Respectée": c.ok ? "oui" : "non", "Détail": c.ok ? "" : c.detail }));
    controles.push({ "Règle": "Bilan", "Respectée": NIVEAUX[q.niveau][1], "Détail": `score (trajets et taille des lieux) : ${Math.round(q.objectif.total)}` });
    XLSX.utils.book_append_sheet(classeur, XLSX.utils.json_to_sheet(controles), "Contrôles");
    XLSX.writeFile(classeur, nomRepartition());
  }

  /** Grands massifs de la carte en image, sans déborder sur le titre ni la source. */
  function dessinerMassifs(g, point, cadre) {
    g.save();
    g.beginPath(); g.rect(...cadre); g.clip();
    g.lineWidth = 11; g.lineJoin = g.lineCap = "round"; g.strokeStyle = MASSIF;
    for (const points of Object.values(massifs)) {
      g.beginPath();
      courbe(points).forEach(([lat, lon], i) => {
        const [x, y] = point({ lat, lon });
        if (i) g.lineTo(x, y); else g.moveTo(x, y);
      });
      g.stroke();
    }
    g.restore();
  }

  /** Carte en image : dessinée ici (les fonds de carte en ligne ne peuvent pas être exportés). */
  function dessinerCarte() {
    const { resultat, modele } = etat;
    const largeur = 1800, hauteur = 1400, marge = 70, legende = 120;
    const toile = document.createElement("canvas");
    toile.width = largeur;
    toile.height = hauteur;
    const g = toile.getContext("2d");
    g.fillStyle = "#ffffff";
    g.fillRect(0, 0, largeur, hauteur);
    const lats = etat.communes.map((c) => c.lat), lons = etat.communes.map((c) => c.lon);
    const latMin = Math.min(...lats), latMax = Math.max(...lats), lonMin = Math.min(...lons), lonMax = Math.max(...lons);
    const kx = Math.cos(((latMin + latMax) / 2) * Math.PI / 180);
    const echelle = Math.min((largeur - 2 * marge) / ((lonMax - lonMin) * kx || 1), (hauteur - 2 * marge - legende) / ((latMax - latMin) || 1));
    const x0 = (largeur - (lonMax - lonMin) * kx * echelle) / 2;
    const y0 = legende + (hauteur - legende - (latMax - latMin) * echelle) / 2;
    const point = (c) => [x0 + (c.lon - lonMin) * kx * echelle, y0 + (latMax - c.lat) * echelle];
    const indice = new Map(resultat.sessions.map((s, i) => [s.id, i]));
    // Grands massifs, traits commune → lieu de formation, communes, puis lieux.
    if (massifs) dessinerMassifs(g, point, [0, legende, largeur, hauteur - legende - 50]);
    for (const c of etat.communes) {
      const sid = resultat.affectation.get(c.code);
      if (sid == null) continue;
      const lieu = modele.parCode.get(resultat.sessions[indice.get(sid)].pivot);
      const [x, y] = point(c);
      const [px, py] = point(lieu);
      const trajet = styleTrajet(c.code, lieu.code);
      g.lineWidth = trajet.long ? 5 : 2;
      g.setLineDash(trajet.estime ? [3, 8] : []);
      g.strokeStyle = couleur(indice.get(sid)) + (trajet.long ? "" : "cc");
      g.beginPath(); g.moveTo(x, y); g.lineTo(px, py); g.stroke();
    }
    g.setLineDash([]);
    for (const c of etat.communes) {
      const sid = resultat.affectation.get(c.code);
      const [x, y] = point(c);
      g.fillStyle = sid == null ? "#000000" : couleur(indice.get(sid));
      g.beginPath(); g.arc(x, y, 5, 0, 2 * Math.PI); g.fill();
    }
    const vus = new Set();
    g.font = `700 21px ${TITRES}`;
    g.textBaseline = "middle";
    g.lineJoin = "round";
    resultat.sessions.forEach((s, i) => {
      const [x, y] = point(modele.parCode.get(s.pivot));
      g.fillStyle = couleur(i);
      g.strokeStyle = "#111111";
      g.lineWidth = 3;
      g.beginPath(); g.arc(x, y, 11, 0, 2 * Math.PI); g.fill(); g.stroke();
      if (vus.has(s.pivot)) return;
      vus.add(s.pivot);
      const n = resultat.sessions.filter((t) => t.pivot === s.pivot).length;
      const texte = modele.parCode.get(s.pivot).nom + (n > 1 ? ` (${n} sessions)` : "");
      g.lineWidth = 5; g.strokeStyle = "#ffffff"; g.strokeText(texte, x + 15, y);
      g.fillStyle = "#111111"; g.fillText(texte, x + 15, y);
    });
    const st = statistiques();
    g.fillStyle = NUIT;
    g.fillRect(0, 0, largeur, legende);
    g.fillStyle = "#ffffff";
    g.textBaseline = "alphabetic";
    g.font = `700 42px ${TITRES}`;
    g.fillText(`Formations des coordonnateurs EAR ${etat.annee === M.ESSAI ? "(essai)" : etat.annee} : répartition provisoire`, marge, 56);
    g.font = '22px "Inter", sans-serif';
    g.fillStyle = "#d5e4f6";
    g.fillText(`${resultat.sessions.length} sessions, ${st.cc} coordonnateurs, trajet moyen ${virgule(st.moyen)} min, le plus long ${st.max} min.` +
      " Gros points : lieux de formation ; petits points : communes, de la couleur de leur lieu" +
      (st.nonAffectees.length ? " ; noirs : sans session." : "."), marge, 94, largeur - 2 * marge);
    g.font = '16px "Inter", sans-serif';
    g.fillStyle = "#51606f";
    g.fillText(`Calcul rapide du ${new Date().toLocaleDateString("fr-FR")}, avant le calcul définitif. Trait épais : trajet proche du maximum${st.estimes ? " ; tirets : temps estimé" : ""}. Coordonnées : geo.api.gouv.fr.` +
      (massifs ? " Traits marron : grands massifs (tracé schématique)." : ""), marge, hauteur - 24);
    return toile;
  }

  function telechargerCarte() {
    dessinerCarte().toBlob((image) => telecharger(`carte_repartition_provisoire_${etiquette()}.png`, image), "image/png");
  }

  // ------------------------------------------------------------ étape 3

  function lireMemoire(cle) {
    try { return localStorage.getItem(cle) || ""; } catch (e) { return ""; }
  }

  function ecrireMemoire(cle, valeur) {
    try { localStorage.setItem(cle, valeur); } catch (e) { /* navigateur sans stockage : sans effet */ }
  }

  // ------------------------------------------------------------ calcul en ligne (D-043)

  const CEL = window.CalculEnLigne;
  const CLE_DEMANDES = "ear-demandes-en-ligne";
  const enLigne = { acces: null, depot: null, minuterie: null, etats: {}, affiche: "" };

  /** La demande telle qu'elle partirait maintenant (sans sa date). */
  function demandeCourante() {
    const p = etat.params;
    return {
      annee: etat.annee === M.ESSAI ? "essai" : etat.annee,
      regles: { T: p.T, Q: p.Q, L: p.L, f: p.f, k: p.k },
      lieux_imposes: etat.imposes,
      communes: etat.communes.length,
    };
  }

  /** Même liste, même année, mêmes règles et mêmes lieux que la dernière demande de cette page, si elle n'a pas échoué. */
  function dejaEnvoyee(empreinte) {
    const d = etat.derniereDemande;
    if (!d || !d.confirmee || d.empreinte !== empreinte) return false;
    return !["echec", "refuse"].includes((enLigne.etats[d.id] || {}).etat);
  }

  function empreinteDemande() {
    return JSON.stringify(demandeCourante()) + communesCsv();
  }

  /** Avant le lancement : ce qui part, et ce qui mérite d'être su. */
  function afficherRecapitulatif() {
    if (!etat.communes.length) return;
    const d = demandeCourante();
    $("recap").textContent = `${d.annee === "essai" ? "Essai" : `EAR ${d.annee}`}, ${pluriel(d.communes, "commune")}, trajet de ${d.regles.T} min au plus, ` +
      `${d.lieux_imposes.length ? pluriel(d.lieux_imposes.length, "lieu").replace("lieus", "lieux") : "aucun lieu"} ${d.lieux_imposes.length > 1 ? "imposés" : "imposé"}.`;
    const liste = [];
    const bouton = $("lancer-en-ligne");
    let insister = false;
    if (etat.conflitAnnee) liste.push(["erreur", `${etat.conflitAnnee}. Choisissez la bonne année à l'étape 1, ou renommez le fichier.`]);
    if (reglesModifiees().length) liste.push(["alerte", `règles modifiées. ${reglesModifiees().join(" ; ")}.`]);
    if (etat.resultat) {
      const seules = statistiques().nonAffectees.length;
      if (seules) {
        liste.push(["alerte", `${pluriel(seules, "commune")} sans session dans la répartition rapide : le calcul définitif risque d'échouer avec ces règles.`]);
        insister = true;
      }
      if (etat.retouches) {
        liste.push(["alerte", "le calcul définitif choisit lui-même les lieux et ne reprend pas les sessions ajoutées ou retirées à la main. Pour garder un lieu, imposez-le à l'étape 2."]);
      }
      if (dejaEnvoyee(empreinteDemande())) {
        liste.push(["alerte", "cette demande vient d'être envoyée : la relancer donnerait un deuxième calcul identique."]);
        insister = true;
      }
    }
    const html = messages(liste);
    if ($("avertissements").innerHTML !== html) $("avertissements").innerHTML = html;
    bouton.textContent = insister ? "Lancer quand même" : "Lancer le calcul";
    bouton.disabled = !etat.resultat || calculEnCours || Boolean(etat.conflitAnnee) || Boolean(enLigne.envoi);
  }

  function demandesMemorisees() {
    try {
      const liste = JSON.parse(lireMemoire(CLE_DEMANDES) || "[]");
      return Array.isArray(liste) ? liste.filter((d) => d && CEL.RE_ID.test(d.id)) : [];
    } catch (e) { return []; }
  }

  function memoriserDemandes(liste) {
    ecrireMemoire(CLE_DEMANDES, JSON.stringify(liste.slice(0, 20)));
  }

  async function chargerAcces() {
    try {
      const r = await fetch("donnees/acces.json", { cache: "no-store" });
      if (!r.ok) return;
      const acces = await r.json();
      if (!acces || acces.version !== 1) return;
      enLigne.acces = acces;
      $("calcul-en-ligne").hidden = false;
      $("calcul-indisponible").hidden = true;
      if (demandesMemorisees().length) {
        $("etape-resultats").hidden = false;
        $("deverrouiller").hidden = false;
        afficherDemandes({});
      }
    } catch (e) { /* pas d'accès : le message « indisponible » reste affiché */ }
  }

  async function ouvrir(motDePasse) {
    if (!enLigne.depot) enLigne.depot = new CEL.Depot(await CEL.dechiffrer(enLigne.acces, motDePasse));
    return enLigne.depot;
  }

  async function lancerEnLigne() {
    const bouton = $("lancer-en-ligne");
    const retour = $("retour-en-ligne");
    if (!etat.communes.length || !etat.resultat) { retour.textContent = "Déposez d'abord le fichier des communes."; return; }
    enLigne.envoi = true;
    bouton.disabled = true;
    retour.className = "aide";
    retour.textContent = "Vérification du mot de passe…";
    $("mot-de-passe").removeAttribute("aria-invalid");
    let id = null;
    try {
      const depot = await ouvrir($("mot-de-passe").value);
      const empreinte = empreinteDemande();
      const derniere = etat.derniereDemande;
      // Envoi précédent sans réponse : le même identifiant évite un deuxième calcul s'il était arrivé.
      const reprise = derniere && !derniere.confirmee && derniere.empreinte === empreinte;
      id = reprise ? derniere.id : crypto.randomUUID();
      const demande = { ...demandeCourante(), remarque: $("remarque").value.trim().slice(0, 1000), cree: new Date().toISOString() };
      const nom = nomCommunesCsv();
      const octets = new TextEncoder().encode(communesCsv());
      retour.textContent = "Envoi du fichier…";
      // Mémorisée avant l'envoi : si la réponse se perd ou si la page se ferme, la demande reste visible dans le suivi.
      etat.derniereDemande = { id, empreinte, confirmee: false };
      memoriserDemandes([{ id, cree: demande.cree, annee: demande.annee, communes: demande.communes, incertaine: true }, ...demandesMemorisees().filter((d) => d.id !== id)]);
      await depot.deposer(id, nom, octets, demande);
      etat.derniereDemande.confirmee = true;
      memoriserDemandes(demandesMemorisees().map((d) => (d.id === id ? { ...d, incertaine: false } : d)));
      retour.textContent = "Demande envoyée : suivez-la dans « Calculs en ligne », en bas de la page.";
      $("etape-resultats").hidden = false;
      $("deverrouiller").hidden = true;
      await suivre();
      $("etape-resultats").scrollIntoView({ behavior: "smooth" });
    } catch (e) {
      // Refus certain : rien n'est parti, la demande est oubliée.
      if (id && !e.incertaine) {
        memoriserDemandes(demandesMemorisees().filter((d) => d.id !== id));
        etat.derniereDemande = null;
      }
      retour.className = "erreur";
      retour.textContent = e.message;
      if (/^Mot de passe/.test(e.message)) { $("mot-de-passe").setAttribute("aria-invalid", "true"); $("mot-de-passe").focus(); }
    } finally {
      enLigne.envoi = false;
      afficherRecapitulatif();
    }
  }

  async function afficherEnLigne() {
    const bouton = $("afficher-en-ligne");
    bouton.disabled = true;
    erreurSuivi("");
    try {
      await ouvrir($("mot-de-passe-suivi").value);
      $("deverrouiller").hidden = true;
      await suivre();
      $("titre-suivi").focus();
    } catch (e) {
      erreurSuivi(e.message);
    } finally {
      bouton.disabled = false;
    }
  }

  function erreurSuivi(texte) {
    $("erreur-suivi").className = texte ? "erreur" : "";
    $("erreur-suivi").textContent = texte;
  }

  // L'action GitHub s'arrête d'elle-même bien avant : au-delà, plus personne ne travaille sur la demande.
  const DELAI_MAX_MS = 6 * 3600 * 1000;

  async function lireEtat(d) {
    const connu = enLigne.etats[d.id];
    if (connu && CEL.FINAUX.has(connu.etat)) return connu; // un état final ne change plus
    try {
      const e = (await enLigne.depot.etat(d.id)) || { etat: "attente", messages: [] };
      if (e.etat === "termine" || e.etat === "echec") e.resultats = await enLigne.depot.resultats(d.id);
      if (e.etat === "attente" && d.incertaine && !(await enLigne.depot.recue(d.id))) return { etat: "non_envoyee", messages: [] };
      if (!CEL.FINAUX.has(e.etat) && Date.now() - new Date(e.debut || d.cree) > DELAI_MAX_MS) return { etat: "perdue", messages: [] };
      return e;
    } catch (err) {
      return { etat: "inconnu", messages: [err.message] };
    }
  }

  async function suivre() {
    clearTimeout(enLigne.minuterie);
    const liste = demandesMemorisees();
    const lus = await Promise.all(liste.map(lireEtat));
    const etats = Object.fromEntries(liste.map((d, i) => [d.id, lus[i]]));
    const changees = liste.filter((d) => enLigne.etats[d.id] && enLigne.etats[d.id].etat !== etats[d.id].etat);
    enLigne.etats = etats;
    if (changees.length) {
      $("annonce-suivi").textContent = changees.map((d) => `Calcul ${d.annee === "essai" ? "d'essai" : `EAR ${d.annee}`} : ${ETATS_SUIVI[etats[d.id].etat] || "état inconnu"}.`).join(" ");
    }
    afficherDemandes(etats);
    afficherRecapitulatif();
    if (lus.some((e) => !CEL.FINAUX.has(e.etat) && e.etat !== "perdue" && e.etat !== "non_envoyee")) enLigne.minuterie = setTimeout(suivre, 30000);
  }

  const ETATS_SUIVI = { ...CEL.ETATS, non_envoyee: "demande non envoyée", perdue: "arrêté sans résultat" };
  const CONSEILS = {
    non_envoyee: "La connexion a été coupée pendant l'envoi : déposez à nouveau la liste et relancez le calcul.",
    perdue: "Le calcul n'a pas démarré ou s'est arrêté. Prévenez la personne qui vous a donné l'accès.",
  };

  function heure(date) {
    return new Date(date).toLocaleString("fr-FR", { dateStyle: "short", timeStyle: "short" });
  }

  /** Résultats utiles à la personne, le tableau d'abord ; le journal technique seulement après un échec. */
  function resultatsAffiches(e) {
    const noms = { xlsx: "Télécharger le tableau Excel", html: "Télécharger la carte interactive", ...(e.etat === "echec" ? { "journal.md": "Télécharger le journal technique" } : {}) };
    return Object.entries(noms).flatMap(([fin, libelle]) => (e.resultats || []).filter((nom) => nom.endsWith(fin)).map((nom) => [nom, libelle]));
  }

  function afficherDemandes(etats) {
    const zone = $("liste-en-ligne");
    // Rien de neuf : la liste n'est pas refaite, un bouton choisi au clavier garde le focus.
    const vue = JSON.stringify([demandesMemorisees(), etats]);
    if (vue === enLigne.affiche) return;
    enLigne.affiche = vue;
    zone.replaceChildren();
    for (const d of demandesMemorisees()) {
      const e = etats[d.id];
      const bloc = document.createElement("div");
      bloc.className = "demande-en-ligne";
      const titre = document.createElement("div");
      const libelle = e ? (ETATS_SUIVI[e.etat] || "état inconnu") : "état masqué (mot de passe demandé)";
      titre.innerHTML = `<b>${echapper(libelle[0].toUpperCase() + libelle.slice(1))}</b> <span class="aide">· ${d.annee === "essai" ? "essai" : `EAR ${echapper(d.annee)}`} · ${echapper(d.communes || "?")} communes · envoyée le ${echapper(heure(d.cree))}${e && e.etat === "en_cours" && e.debut ? `, calcul commencé le ${echapper(heure(e.debut))}` : ""}</span>`;
      bloc.append(titre);
      if (e && CONSEILS[e.etat]) bloc.append(Object.assign(document.createElement("p"), { className: "aide", textContent: CONSEILS[e.etat] }));
      const fichiers = e ? resultatsAffiches(e) : [];
      if (fichiers.length) {
        const echec = Object.assign(document.createElement("p"), { role: "alert" });
        const boutons = document.createElement("div");
        boutons.className = "gros";
        for (const [nom, libelle] of fichiers) {
          const b = document.createElement("button");
          b.className = nom.endsWith(".xlsx") ? "" : "second";
          b.textContent = libelle;
          b.addEventListener("click", async () => {
            echec.className = echec.textContent = "";
            try { telecharger(nom, await enLigne.depot.telecharger(d.id, nom)); }
            catch (err) { echec.className = "erreur"; echec.textContent = err.message; }
          });
          boutons.append(b);
        }
        bloc.append(boutons, echec);
      }
      if (e && e.messages && e.messages.length && e.etat !== "attente") {
        const journal = document.createElement("div");
        journal.className = "journal-en-ligne";
        journal.textContent = e.messages.join("\n");
        bloc.append(journal);
      }
      zone.append(bloc);
    }
  }

  // ------------------------------------------------------------ démarrage

  function brancher() {
    const depot = $("depot");
    const entree = $("fichier");
    depot.addEventListener("click", () => entree.click());
    depot.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); entree.click(); } });
    depot.addEventListener("dragover", (e) => { e.preventDefault(); depot.classList.add("survol"); });
    depot.addEventListener("dragleave", () => depot.classList.remove("survol"));
    depot.addEventListener("drop", (e) => {
      e.preventDefault();
      depot.classList.remove("survol");
      if (e.dataTransfer.files[0]) traiterFichier(e.dataTransfer.files[0]);
    });
    entree.addEventListener("change", () => { if (entree.files[0]) traiterFichier(entree.files[0]); entree.value = ""; });
    $("ajouter").addEventListener("click", ajouterSession);
    $("ajouter-impose").addEventListener("click", imposerLieu);
    $("reproposer").addEventListener("click", () => {
      if ($("reproposer").getAttribute("aria-disabled") === "true") return;
      memoriserEtat();
      proposer("Proposition automatique remise");
    });
    $("annuler").addEventListener("click", annuler);
    $("annee").addEventListener("change", changerAnnee);
    $("tri").addEventListener("change", () => { if (etat.resultat) afficherSessions(); });
    $("telecharger-repartition").addEventListener("click", telechargerRepartition);
    $("telecharger-carte").addEventListener("click", telechargerCarte);
    $("etape-calcul").addEventListener("focusin", () => etape(3));
    $("lancer-en-ligne").addEventListener("click", lancerEnLigne);
    $("afficher-en-ligne").addEventListener("click", afficherEnLigne);
  }

  initialiserAnnee();
  brancher();
  boutonsResultat(false);
  chargerAcces();
  chargerDonnees()
    .then(initialiserParametres)
    .catch((e) => {
      $("resultat-controle").innerHTML = messages([["erreur", `Données de la page introuvables (${e.message}).`]]);
    });
})();
