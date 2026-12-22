/* Interface de la page : lecture du fichier, proposition des sessions, carte, calcul définitif. Règles dans moteur.js. */
(function () {
  "use strict";
  const M = window.Moteur;
  const $ = (id) => document.getElementById(id);

  const COULEURS = ["#1f77b4", "#d62728", "#2ca02c", "#9467bd", "#ff7f0e", "#17becf", "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22"];

  const MASSIF = "#7a3e12", ROUTE = "#1d1d1f";

  const etat = {
    referentiel: new Map(), trajets: null, regles: null, codesTrajets: [], infoTrajets: null, departementsCharges: new Set(),
    objectifAuto: null, recherche: null,
    nomFichier: "", annee: null, communes: [], params: {}, imposes: [], sessions: [], modele: null, resultat: null, compteur: 0,
  };
  let carte = null;
  let calqueLiens = null;
  let calqueCommunes = null;
  let massifs = null; // relief et routes de l'IGN (donnees/massifs.json) ; null si le fichier n'a pas pu être lu
  let selecteur = null; // cases à cocher de la carte (liens, massifs, routes)
  let recadrer = true; // recadrer la carte au prochain affichage (nouveau fichier seulement)
  const BOUTONS_RESULTAT = ["telecharger-repartition", "telecharger-carte", "lancer-en-ligne"];

  /** Téléchargements et calcul définitif possibles seulement quand une répartition à jour est affichée. */
  function boutonsResultat(actifs) {
    for (const id of BOUTONS_RESULTAT) $(id).disabled = !actifs;
  }

  function echapper(texte) {
    return String(texte).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  }

  function messages(liste) {
    if (!liste.length) return "";
    return `<ul class="messages">${liste.map(([classe, texte]) => `<li class="${classe}">${echapper(texte)}</li>`).join("")}</ul>`;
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
      ` Un trajet absent est estimé à partir de la distance (écart moyen d'environ ${Math.round(etat.regles.estimation.erreur_moyenne_min)} min).`;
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
    const premiere = texte.split(/\r?\n/)[0] || "";
    const sep = (premiere.match(/;/g) || []).length >= (premiere.match(/,/g) || []).length ? ";" : ",";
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
    let lignes;
    if (extension === ".csv") {
      const octets = await fichier.arrayBuffer();
      let texte;
      try { texte = new TextDecoder("utf-8", { fatal: true }).decode(octets); }
      catch (e) { texte = new TextDecoder("windows-1252").decode(octets); }
      lignes = lireCsv(texte);
    } else {
      const classeur = XLSX.read(await fichier.arrayBuffer(), { type: "array" });
      const feuille = classeur.Sheets[classeur.SheetNames[0]];
      lignes = XLSX.utils.sheet_to_json(feuille, { header: 1, raw: true, defval: "", blankrows: true });
    }
    lignes = lignes.map((l) => l.map((v) => (v == null ? "" : String(v))));
    return { entetes: lignes[0] || [], lignes: lignes.slice(1) };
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

  async function traiterFichier(fichier) {
    const zone = $("resultat-controle");
    zone.innerHTML = messages([["ok", `Lecture de ${fichier.name}…`]]);
    ["etape-sessions", "etape-calcul"].forEach((id) => ($(id).hidden = true));
    etape(1);
    const annee = $("annee").value === M.ESSAI ? M.ESSAI : Number($("annee").value);
    let anomalies = [];
    let communes = [];
    let attendu = fichier.name;
    try {
      const nom = M.verifierNomFichier(fichier.name, annee);
      attendu = nom.attendu;
      if (nom.anomalie) anomalies.push(nom.anomalie);
      const { entetes, lignes } = await lireFichier(fichier);
      const controle = M.controlerTableau(entetes, lignes);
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
    const erreurs = anomalies.filter((a) => a.bloquante);
    const alertes = anomalies.filter((a) => !a.bloquante);
    const liste = erreurs.map((a) => ["erreur", M.texteAnomalie(a)]).concat(alertes.map((a) => ["alerte", M.texteAnomalie(a)]));
    if (erreurs.length) {
      zone.innerHTML = `<p><b>Fichier refusé.</b> Corrigez ${erreurs.length > 1 ? "ces lignes" : "ce point"} dans votre tableur, puis déposez-le à nouveau.</p>` + messages(liste);
      return;
    }
    const pc = communes.filter((c) => c.categorie === "PC").length;
    const api = communes.filter((c) => c.sourcePopulation === "geo.api.gouv.fr").length;
    zone.innerHTML = messages([["ok", `Fichier accepté : ${communes.length} communes (${pc} PC, ${communes.length - pc} TPC).` +
      (api ? ` Population prise sur geo.api.gouv.fr pour ${api} commune(s).` : "")]].concat(liste));
    Object.assign(etat, { communes, annee, nomFichier: attendu });
    recadrer = true;
    etat.imposes = etat.imposes.filter((l) => communes.some((c) => c.code === l.code));
    afficherImposes();
    remplirListeCommunes();
    ["etape-sessions", "etape-calcul"].forEach((id) => ($(id).hidden = false));
    etape(2);
    $("etape-sessions").scrollIntoView({ behavior: "smooth", block: "start" });
    proposer();
  }

  // ------------------------------------------------------------ règles

  function initialiserParametres() {
    $("params").innerHTML = Object.entries(M.LIBELLES).map(([cle, libelle]) =>
      `<label>${echapper(libelle)}<input type="number" min="1" step="1" id="param-${cle}" value="${etat.params[cle]}"></label>`).join("");
    for (const cle of Object.keys(M.LIBELLES)) {
      $(`param-${cle}`).addEventListener("change", (e) => {
        const valeur = parseInt(e.target.value, 10);
        if (!(valeur > 0)) { e.target.value = etat.params[cle]; return; }
        if (valeur === etat.params[cle]) return;
        const essai = { ...etat.params, [cle]: valeur };
        e.target.setCustomValidity(essai.L > essai.Q ? "Le minimum de coordonnateurs par session dépasse le maximum." : "");
        if (!e.target.reportValidity()) { e.target.value = etat.params[cle]; e.target.setCustomValidity(""); return; }
        etat.params[cle] = valeur;
        proposer();
      });
    }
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
  let calculEnCours = false;

  /** Proposition dans un fil à part (calcul.js) ; dans la page elle-même si le navigateur le refuse. */
  function calculerProposition(numero) {
    const donnees = { communes: etat.communes, minutes: etat.trajets.minutes, regles: etat.regles, params: paramsCalcul() };
    const dansLaPage = () => new Promise((ok) => setTimeout(() => {
      const p = M.proposerSessions(M.construireModele(donnees.communes, etat.trajets, donnees.regles, donnees.params));
      ok({ sessions: p.sessions, recherche: p.recherche });
    }, 30));
    // Un calcul encore en cours est devenu inutile (règles changées) : on l'arrête au lieu d'attendre sa fin.
    if (fil && calculEnCours) { fil.terminate(); fil = null; }
    try {
      if (!fil) fil = new Worker("calcul.js?v=20261221");
    } catch (e) {
      return dansLaPage();
    }
    calculEnCours = true;
    return new Promise((ok, echec) => {
      fil.onmessage = (e) => {
        if (numero !== numeroCalcul) return;
        calculEnCours = false;
        if (e.data.erreur) echec(new Error(e.data.erreur));
        else ok(e.data);
      };
      fil.onerror = (e) => {
        e.preventDefault();
        calculEnCours = false;
        fil.terminate();
        fil = null;
        dansLaPage().then(ok, echec);
      };
      fil.postMessage(donnees);
    });
  }

  /** Choix automatique des lieux de formation (liste nouvelle, sans répartition antérieure). */
  function proposer() {
    const numero = ++numeroCalcul;
    $("lieux-modifies").hidden = true;
    // Hauteur gardée pendant le calcul : les boutons ne sautent pas sous le pointeur.
    $("bilan").style.minHeight = `${$("bilan").offsetHeight}px`;
    $("bilan").innerHTML = `<p class="attente" role="status">Recherche des meilleurs lieux de formation… (quelques secondes)</p>`;
    $("annonce").textContent = "";
    boutonsResultat(false);
    $("sessions").innerHTML = "";
    viderCarte();
    $("reproposer").disabled = true;
    calculerProposition(numero)
      .then((proposition) => {
        if (numero !== numeroCalcul) return; // un calcul plus récent a été lancé
        etat.modele = M.construireModele(etat.communes, etat.trajets, etat.regles, paramsCalcul());
        etat.sessions = proposition.sessions.map((s) => ({ ...s }));
        etat.resultat = M.reaffecter(etat.modele, etat.sessions);
        etat.recherche = proposition.recherche;
        etat.objectifAuto = etat.resultat.objectif.total;
        afficherResultat();
      })
      .catch((e) => {
        if (numero !== numeroCalcul) return;
        etat.resultat = null;
        $("bilan").innerHTML = messages([["erreur", `Répartition impossible : ${e.message}`]]);
        $("bilan").style.minHeight = "";
      })
      .finally(() => { if (numero === numeroCalcul) $("reproposer").disabled = false; });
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
    const code = (saisie.match(/\(([0-9AB]{5})\)$/) || [])[1] || saisie;
    let trouvees = etat.communes.filter((c) => c.code === code);
    if (!trouvees.length) trouvees = etat.communes.filter((c) => c.nom.toLowerCase() === saisie.toLowerCase());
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
    if (etat.modele && !M.typesImposes(etat.modele, lieu).length) {
      refuserSaisie(champ, `Commune trop petite (${commune.population} habitants) pour une session PC : choisissez TPC`);
      return;
    }
    etat.imposes = etat.imposes.filter((l) => l.code !== lieu.code).concat([lieu]);
    champ.value = "";
    afficherImposes();
    proposer();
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
        etat.imposes = etat.imposes.filter((l) => l.code !== lieu.code);
        afficherImposes();
        proposer();
      });
      li.append(bouton);
      return li;
    }));
    if (etat.imposes.length) $("imposer").open = true;
  }

  function ajouterSession() {
    const commune = communeSaisie($("nouveau-pivot"));
    if (!commune) return;
    etat.compteur += 1;
    etat.sessions.push({ id: `N${etat.compteur}_${commune.code}`, pivot: commune.code, type: $("nouveau-type").value });
    $("nouveau-pivot").value = "";
    recalculer(false);
  }

  function retirerSession(id) {
    etat.sessions = etat.sessions.filter((s) => s.id !== id);
    recalculer(false);
  }

  function recalculer(reconstruire) {
    if (reconstruire || !etat.modele) etat.modele = M.construireModele(etat.communes, etat.trajets, etat.regles, paramsCalcul());
    etat.modele.params = paramsCalcul();
    $("lieux-modifies").hidden = false;
    if (!etat.sessions.length) {
      $("bilan").innerHTML = messages([["erreur", "Aucune session : ajoutez au moins une session."]]);
      $("sessions").innerHTML = "";
      viderCarte();
      etat.resultat = null;
      boutonsResultat(false);
      return;
    }
    etat.resultat = M.reaffecter(etat.modele, etat.sessions);
    afficherResultat();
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

  function afficherResultat() {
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
    for (const c of s.nonAffectees) liste.push(["erreur", `${c.nom} (${c.code}) : aucune session à ${params.T} min ou moins, ou sessions pleines.`]);
    for (const [id, manque] of resultat.deficits) liste.push(["alerte", `Session à ${nomPivot(id)} : ${manque} coordonnateur(s) de moins que le minimum (${params.L}).`]);
    for (const id of resultat.sessionsVides) liste.push(["alerte", `Session ${nomPivot(id)} restée vide : elle est retirée.`]);
    for (const a of resultat.alertes) liste.push(["alerte", a]);
    if (s.estimes) liste.push(["alerte", `${s.estimes} trajet(s) estimé(s) à partir de la distance (absents du cache) : le calcul définitif utilisera l'IGN.`]);
    html += messages(liste);
    html += blocQualite();
    $("bilan").innerHTML = html;
    $("bilan").style.minHeight = "";
    etat.couleurs = attribuerCouleurs(resultat.sessions);
    $("annonce").textContent = `Répartition prête : ${resultat.sessions.length} sessions, trajet moyen ${virgule(s.moyen)} min, ` +
      `${s.nonAffectees.length} commune(s) sans session. Qualité : ${NIVEAUX[etat.qualite.niveau][1]}.`;
    boutonsResultat(true);
    afficherSessions();
    afficherCarte();
  }

  const NIVEAUX = {
    bonne: ["ok", "Bonne base de travail", "Toutes les règles sont respectées et les trajets viennent surtout de l'IGN."],
    "a-verifier": ["alerte", "À vérifier", "Les règles strictes sont respectées, mais un point mérite un coup d'œil (voir ci-dessous)."],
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
    const [classe, titre, phrase] = NIVEAUX[q.niveau];
    const i = q.indicateurs;
    const reperes = [
      `${pourcent(i.part30)} des coordonnateurs à 30 min ou moins`,
      `sessions remplies à ${pourcent(i.remplissage)} en moyenne`,
      `${pourcent(1 - i.partEstimee)} des trajets utilisés calculés par l'IGN`,
    ];
    const auto = etat.objectifAuto;
    const total = q.objectif.total;
    let comparaison = "";
    if (auto && Math.abs(total - auto) > 0.5) {
      const ecart = (total / auto - 1) * 100;
      comparaison = ecart > 1000 ? "" : `<p>Vos modifications ${ecart > 0 ? "dégradent" : "améliorent"} la répartition de ${virgule(Math.abs(ecart))} % par rapport à la proposition automatique (score ${Math.round(total).toLocaleString("fr-FR")} contre ${Math.round(auto).toLocaleString("fr-FR")}, plus bas = mieux).</p>`;
    } else if (etat.recherche) {
      const r = etat.recherche;
      const gain = r.objectifDepart > 0 ? (1 - r.objectifFinal / r.objectifDepart) * 100 : 0;
      comparaison = `<p>La page a essayé ${r.evaluations} variantes de la première répartition et en a retenu ${r.acceptes}` +
        (gain > 0.05 ? ` : score amélioré de ${virgule(gain)} %.</p>` : ".</p>");
    }
    const lignes = q.controles.map((c) => `<li class="${c.ok ? "ok" : c.grave ? "erreur" : "alerte"}">${c.ok ? "✓" : "✗"} ${echapper(c.libelle)}` +
      `${c.ok ? "" : ` (${echapper(c.detail)})`}</li>`).join("");
    return `<div class="qualite ${classe}"><p><b>Qualité de la proposition :</b><span class="badge">${titre}</span></p><p>${phrase}</p>
      <p>${reperes.join(" ; ")}.</p>${comparaison}
      <details><summary>Contrôle règle par règle</summary><ul class="messages">${lignes}</ul>
      <p class="aide">Repère : sur la liste de l'EAR 2027 (543 communes), la proposition automatique est à environ 8 % du calcul définitif
      (CP-SAT), contre 34 % avant la recherche locale (décembre 2026). Le calcul définitif fait donc encore un peu mieux.</p></details></div>`;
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

  function afficherSessions() {
    const { resultat, modele } = etat;
    const lignes = resultat.sessions.map((session, i) => {
      const membres = etat.communes.filter((c) => resultat.affectation.get(c.code) === session.id);
      const maxT = Math.max(...membres.map((c) => modele.tau.get(`${c.code}|${session.pivot}`)));
      const pivot = modele.parCode.get(session.pivot);
      return `<tr><td><span class="pastille" style="background:${couleur(i)}"></span>${echapper(pivot.nom)} <small>(${pivot.code})</small></td>
        <td>${session.type}</td><td class="n">${resultat.charge.get(session.id)}</td><td class="n">${membres.length}</td>
        <td class="n">${maxT} min</td><td>${echapper(pivot.territoire)}</td>
        <td>${M.estImposee(modele, resultat.sessions, session) ? "Lieu imposé"
    : `<button class="second" data-retirer="${echapper(session.id)}" aria-label="Retirer la session de ${echapper(pivot.nom)}">Retirer</button>`}</td></tr>`;
    });
    $("sessions").innerHTML = `<table><thead><tr><th>Lieu de formation</th><th>Pour les communes</th><th>Coordonnateurs</th><th>Communes rattachées</th><th>Trajet max</th><th>Territoire</th><th><span class="invisible">Action</span></th></tr></thead><tbody>${lignes.join("")}</tbody></table>`;
    $("sessions").querySelectorAll("[data-retirer]").forEach((b) => b.addEventListener("click", () => retirerSession(b.dataset.retirer)));
  }

  /** [lat, lon, lat, lon…] → [[lat, lon]…] (format compact de massifs.json). */
  function enPoints(plat) {
    const points = [];
    for (let i = 0; i < plat.length; i += 2) points.push([plat[i], plat[i + 1]]);
    return points;
  }

  /** Massifs et routes qui les traversent, entre le fond de carte et les liens ; ils ne captent pas la souris. */
  function ajouterMassifs() {
    carte.createPane("massifs").style.zIndex = 350;
    carte.getPane("massifs").style.pointerEvents = "none";
    const options = { pane: "massifs", renderer: L.canvas({ pane: "massifs" }), interactive: false };
    const contours = L.layerGroup(massifs.massifs.map((anneaux) => L.polygon(anneaux.map(enPoints),
      { ...options, color: MASSIF, weight: 2, fillColor: MASSIF, fillOpacity: 0.14 })));
    for (const [nom, lat, lon] of massifs.noms) {
      L.marker([lat, lon], { pane: "massifs", interactive: false, keyboard: false,
        icon: L.divIcon({ className: "nom-massif", html: `<span>${echapper(nom)}</span>`, iconSize: [0, 0] }) }).addTo(contours);
    }
    const routes = L.layerGroup(massifs.routes.map((r) => L.polyline(enPoints(r), { ...options, color: ROUTE, weight: 1.5 })));
    selecteur.addOverlay(contours.addTo(carte), legende("zone", "Massifs montagneux"));
    selecteur.addOverlay(routes.addTo(carte), legende("route", "Routes principales des massifs"));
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

  function afficherCarte() {
    if (typeof L === "undefined") return;
    if (!carte) {
      carte = L.map("carte");
      carte.attributionControl.setPrefix('<a href="https://leafletjs.com">Leaflet</a>');
      L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 13, attribution: '© <a href="https://www.openstreetmap.org/copyright">les contributeurs d\'OpenStreetMap</a>',
      }).addTo(carte);
      carte.createPane("liens").style.zIndex = 390; // sous les points des communes
      calqueLiens = L.layerGroup().addTo(carte);
      calqueCommunes = L.layerGroup().addTo(carte);
      selecteur = L.control.layers(null, null, { position: "bottomleft", collapsed: window.innerWidth < 700 }).addTo(carte);
      selecteur.addOverlay(calqueLiens, legende("lien", "Liens vers le lieu de formation"));
      // Noms des massifs : illisibles sur une vue d'ensemble trop large.
      carte.on("zoomend", () => $("carte").classList.toggle("zoom-proche", carte.getZoom() >= 8));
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
      const bulle = `${echapper(c.nom)} (${c.categorie})<br>${pivot ? `Formation à ${echapper(pivot.nom)} : ${modele.tau.get(`${c.code}|${session.pivot}`)} min` : "Sans session"}`;
      if (pivot && pivot.code !== c.code) {
        L.polyline([[c.lat, c.lon], [pivot.lat, pivot.lon]], { pane: "liens", color: teinte, weight: 2, opacity: 0.8 })
          .bindTooltip(bulle, { sticky: true }).addTo(calqueLiens);
      }
      L.circleMarker([c.lat, c.lon], { radius: pivots.has(c.code) ? 8 : 4, color: teinte, fillColor: teinte, fillOpacity: pivots.has(c.code) ? 1 : 0.6, weight: pivots.has(c.code) ? 3 : 1 })
        .bindTooltip(bulle).addTo(calqueCommunes);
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
        "Session pour": s ? s.type : "", "Trajet (min)": s ? modele.tau.get(`${c.code}|${s.pivot}`) : "" };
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
    const q = M.controlerSolution(modele, resultat);
    const controles = q.controles.map((c) => ({ "Règle": c.libelle, "Respectée": c.ok ? "oui" : "non", "Détail": c.ok ? "" : c.detail }));
    controles.push({ "Règle": "Qualité", "Respectée": NIVEAUX[q.niveau][1], "Détail": `score ${Math.round(q.objectif.total)}` });
    XLSX.utils.book_append_sheet(classeur, XLSX.utils.json_to_sheet(controles), "Contrôles");
    XLSX.writeFile(classeur, nomRepartition());
  }

  /** Massifs et routes de la carte en image, sans déborder sur le titre ni la source. */
  function dessinerMassifs(g, point, cadre) {
    const tracer = (plat) => enPoints(plat).forEach(([lat, lon], i) => {
      const [x, y] = point({ lat, lon });
      if (i) g.lineTo(x, y); else g.moveTo(x, y);
    });
    g.save();
    g.beginPath(); g.rect(...cadre); g.clip();
    g.lineWidth = 2; g.strokeStyle = MASSIF; g.fillStyle = MASSIF + "24";
    for (const anneaux of massifs.massifs) {
      g.beginPath(); anneaux.forEach(tracer); g.fill("evenodd"); g.stroke();
    }
    g.lineWidth = 1.2; g.strokeStyle = ROUTE;
    for (const route of massifs.routes) { g.beginPath(); tracer(route); g.stroke(); }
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
    // Massifs et leurs routes, traits commune → lieu de formation, communes, puis lieux.
    if (massifs) dessinerMassifs(g, point, [0, legende, largeur, hauteur - legende - 50]);
    g.lineWidth = 1.5;
    for (const c of etat.communes) {
      const sid = resultat.affectation.get(c.code);
      if (sid == null) continue;
      const [x, y] = point(c);
      const [px, py] = point(modele.parCode.get(resultat.sessions[indice.get(sid)].pivot));
      g.strokeStyle = couleur(indice.get(sid)) + "99";
      g.beginPath(); g.moveTo(x, y); g.lineTo(px, py); g.stroke();
    }
    for (const c of etat.communes) {
      const sid = resultat.affectation.get(c.code);
      const [x, y] = point(c);
      g.fillStyle = sid == null ? "#000000" : couleur(indice.get(sid));
      g.beginPath(); g.arc(x, y, 5, 0, 2 * Math.PI); g.fill();
    }
    const vus = new Set();
    g.font = "bold 17px system-ui, sans-serif";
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
    g.fillStyle = "#111111";
    g.textBaseline = "alphabetic";
    g.font = "bold 34px system-ui, sans-serif";
    g.fillText(`Formations des coordonnateurs EAR ${etat.annee === M.ESSAI ? "(essai)" : etat.annee} : répartition provisoire`, marge, 56);
    g.font = "22px system-ui, sans-serif";
    g.fillStyle = "#444444";
    g.fillText(`${resultat.sessions.length} sessions, ${st.cc} coordonnateurs, trajet moyen ${virgule(st.moyen)} min, le plus long ${st.max} min.` +
      " Gros points : lieux de formation ; petits points : communes, de la couleur de leur lieu" +
      (st.nonAffectees.length ? " ; noirs : sans session." : "."), marge, 94);
    g.font = "16px system-ui, sans-serif";
    g.fillText(`Calcul rapide du ${new Date().toLocaleDateString("fr-FR")}, avant le calcul définitif. Coordonnées : geo.api.gouv.fr.` +
      (massifs ? " Massifs (contours bruns) et leurs routes principales (traits noirs) : IGN." : ""), marge, hauteur - 24);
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
  const enLigne = { acces: null, depot: null, minuterie: null };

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
    bouton.disabled = true;
    retour.className = "aide";
    retour.textContent = "Vérification du mot de passe…";
    try {
      const depot = await ouvrir($("mot-de-passe").value);
      const id = crypto.randomUUID();
      const p = etat.params;
      const demande = {
        annee: etat.annee === M.ESSAI ? "essai" : etat.annee,
        regles: { T: p.T, Q: p.Q, L: p.L, f: p.f, k: p.k },
        lieux_imposes: etat.imposes,
        remarque: $("remarque").value.trim().slice(0, 1000),
        cree: new Date().toISOString(),
        communes: etat.communes.length,
      };
      retour.textContent = "Envoi du fichier…";
      await depot.deposer(id, nomCommunesCsv(), new TextEncoder().encode(communesCsv()), demande);
      memoriserDemandes([{ id, cree: demande.cree, annee: demande.annee, communes: demande.communes }, ...demandesMemorisees()]);
      retour.textContent = "Demande envoyée : suivez-la dans « Calculs en ligne », en bas de la page.";
      $("etape-resultats").hidden = false;
      $("deverrouiller").hidden = true;
      await suivre();
      $("etape-resultats").scrollIntoView({ behavior: "smooth" });
    } catch (e) {
      retour.className = "erreur";
      retour.textContent = e.message;
    } finally {
      bouton.disabled = false;
    }
  }

  async function afficherEnLigne() {
    const bouton = $("afficher-en-ligne");
    bouton.disabled = true;
    try {
      await ouvrir($("mot-de-passe-suivi").value);
      $("deverrouiller").hidden = true;
      await suivre();
    } catch (e) {
      $("liste-en-ligne").prepend(Object.assign(document.createElement("p"), { className: "erreur", textContent: e.message }));
    } finally {
      bouton.disabled = false;
    }
  }

  async function suivre() {
    clearTimeout(enLigne.minuterie);
    const liste = demandesMemorisees();
    const etats = {};
    await Promise.all(liste.map(async (d) => {
      try {
        const e = (await enLigne.depot.etat(d.id)) || { etat: "attente", messages: [] };
        if (e.etat === "termine" || e.etat === "echec") e.resultats = await enLigne.depot.resultats(d.id);
        etats[d.id] = e;
      } catch (err) {
        etats[d.id] = { etat: "inconnu", messages: [err.message] };
      }
    }));
    afficherDemandes(etats);
    if (Object.values(etats).some((e) => !CEL.FINAUX.has(e.etat))) enLigne.minuterie = setTimeout(suivre, 30000);
  }

  function afficherDemandes(etats) {
    const zone = $("liste-en-ligne");
    zone.replaceChildren();
    for (const d of demandesMemorisees()) {
      const e = etats[d.id];
      const bloc = document.createElement("div");
      bloc.className = "demande-en-ligne";
      const titre = document.createElement("div");
      const libelle = e ? (CEL.ETATS[e.etat] || "état inconnu") : "état masqué (mot de passe demandé)";
      titre.innerHTML = `<b>${echapper(libelle[0].toUpperCase() + libelle.slice(1))}</b> <span class="aide">· ${d.annee === "essai" ? "essai" : `EAR ${echapper(d.annee)}`} · ${echapper(d.communes || "?")} communes · envoyée le ${echapper(new Date(d.cree).toLocaleString("fr-FR", { dateStyle: "short", timeStyle: "short" }))}</span>`;
      bloc.append(titre);
      if (e && e.resultats && e.resultats.length) {
        const boutons = document.createElement("div");
        boutons.className = "gros";
        for (const nom of e.resultats) {
          const b = document.createElement("button");
          b.className = nom.endsWith(".xlsx") ? "" : "second";
          b.textContent = `Télécharger ${nom}`;
          b.addEventListener("click", async () => {
            try { telecharger(nom, await enLigne.depot.telecharger(d.id, nom)); } catch (err) { b.textContent = err.message; }
          });
          boutons.append(b);
        }
        bloc.append(boutons);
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
    $("reproposer").addEventListener("click", proposer);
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
