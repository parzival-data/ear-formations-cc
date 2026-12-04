/* Interface de la page : lecture du fichier, sessions, carte, envoi. Règles dans moteur.js. */
(function () {
  "use strict";
  const M = window.Moteur;
  const $ = (id) => document.getElementById(id);

  // Dépôt GitHub qui reçoit les demandes : déduit de l'adresse GitHub Pages
  // (https://PROPRIETAIRE.github.io/DEPOT/), sinon valeur ci-dessous.
  const DEPOT_PAR_DEFAUT = "";
  const MODELE_TICKET = "nouvelle-campagne.yml";
  const COULEURS = ["#1f77b4", "#d62728", "#2ca02c", "#9467bd", "#ff7f0e", "#17becf", "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22"];

  const etat = {
    referentiel: new Map(), trajets: null, regles: null, sessionsDepart: [],
    nomFichier: "", annee: null, communes: [], params: {}, sessions: [], modele: null, resultat: null, compteur: 0,
  };
  let carte = null;
  let calque = null;

  function depotGithub() {
    const hote = location.hostname.match(/^([^.]+)\.github\.io$/);
    const segment = location.pathname.split("/").filter(Boolean)[0];
    if (hote && segment) return `${hote[1]}/${segment}`;
    return DEPOT_PAR_DEFAUT;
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
    const [communes, trajets, regles, depart] = await Promise.all(
      ["communes.json", "trajets.json", "regles.json", "sessions_depart.json"].map(lire),
    );
    for (const c of communes) etat.referentiel.set(c.code, c);
    etat.trajets = M.indexerTrajets(communes.map((c) => c.code), trajets.paires);
    etat.regles = regles;
    etat.sessionsDepart = depart.sessions;
    etat.params = { ...regles.defauts };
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
    ["etape-parametres", "etape-sessions", "etape-envoi"].forEach((id) => ($(id).hidden = true));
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
    etat.sessions = etat.sessionsDepart.filter((s) => communes.some((c) => c.code === s.pivot)).map((s) => ({ ...s }));
    remplirListeCommunes();
    ["etape-parametres", "etape-sessions", "etape-envoi"].forEach((id) => ($(id).hidden = false));
    recalculer(true);
  }

  // ------------------------------------------------------------ étape 2

  function initialiserParametres() {
    $("params").innerHTML = Object.entries(M.LIBELLES).map(([cle, libelle]) =>
      `<label>${echapper(libelle)}<input type="number" min="1" step="1" id="param-${cle}" value="${etat.params[cle]}"></label>`).join("");
    for (const cle of Object.keys(M.LIBELLES)) {
      $(`param-${cle}`).addEventListener("change", (e) => {
        const valeur = parseInt(e.target.value, 10);
        if (!(valeur > 0)) { e.target.value = etat.params[cle]; return; }
        etat.params[cle] = valeur;
        recalculer(cle === "T");
      });
    }
  }

  // ------------------------------------------------------------ étape 3

  function remplirListeCommunes() {
    $("liste-communes").innerHTML = etat.communes
      .map((c) => `<option value="${echapper(`${c.nom} (${c.code})`)}"></option>`).join("");
  }

  function ajouterSession() {
    const saisie = $("nouveau-pivot").value.trim();
    const code = (saisie.match(/\(([0-9AB]{5})\)$/) || [])[1] || saisie;
    const commune = etat.communes.find((c) => c.code === code || c.nom.toLowerCase() === saisie.toLowerCase());
    if (!commune) { $("nouveau-pivot").setCustomValidity("Commune absente du fichier"); $("nouveau-pivot").reportValidity(); return; }
    $("nouveau-pivot").setCustomValidity("");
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
    if (reconstruire || !etat.modele) etat.modele = M.construireModele(etat.communes, etat.trajets, etat.regles, etat.params);
    etat.modele.params = etat.params;
    if (!etat.sessions.length) {
      $("bilan").innerHTML = messages([["erreur", "Aucune session : ajoutez au moins une session."]]);
      $("sessions").innerHTML = "";
      etat.resultat = null;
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
      if (!etat.trajets.connues.has(c.code) || !etat.trajets.connues.has(parId.get(sid).pivot)) estimes += 1;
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
      tuile(`${s.moyen.toFixed(1)} min`, "trajet moyen"),
      tuile(`${s.max} min`, "trajet le plus long"),
      tuile(s.nonAffectees.length, "communes sans session"),
    ].join("")}</div>`;
    const liste = [];
    for (const c of s.nonAffectees) liste.push(["erreur", `${c.nom} (${c.code}) : aucune session à ${params.T} min ou moins, ou sessions pleines.`]);
    for (const [id, manque] of resultat.deficits) liste.push(["alerte", `Session à ${nomPivot(id)} : ${manque} coordonnateur(s) de moins que le minimum (${params.L}).`]);
    for (const id of resultat.sessionsVides) liste.push(["alerte", `Session ${nomPivot(id)} restée vide : elle est retirée.`]);
    for (const a of resultat.alertes) liste.push(["alerte", a]);
    if (s.estimes) liste.push(["alerte", `${s.estimes} trajet(s) estimé(s) à vol d'oiseau (communes nouvelles) : le calcul définitif utilisera l'IGN.`]);
    html += messages(liste);
    $("bilan").innerHTML = html;
    afficherSessions();
    afficherCarte();
  }

  function nomPivot(idSession) {
    const session = etat.sessions.find((x) => x.id === idSession);
    const commune = session && etat.modele.parCode.get(session.pivot);
    return commune ? commune.nom : idSession;
  }

  function couleur(index) {
    return COULEURS[index % COULEURS.length];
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
        <td><button class="second" data-retirer="${echapper(session.id)}" aria-label="Retirer la session de ${echapper(pivot.nom)}">Retirer</button></td></tr>`;
    });
    $("sessions").innerHTML = `<table><thead><tr><th>Lieu de formation</th><th>Pour les communes</th><th>Coordonnateurs</th><th>Communes rattachées</th><th>Trajet max</th><th>Territoire</th><th></th></tr></thead><tbody>${lignes.join("")}</tbody></table>`;
    $("sessions").querySelectorAll("[data-retirer]").forEach((b) => b.addEventListener("click", () => retirerSession(b.dataset.retirer)));
  }

  function afficherCarte() {
    if (typeof L === "undefined") return;
    if (!carte) {
      carte = L.map("carte");
      L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 13, attribution: "© OpenStreetMap" }).addTo(carte);
    }
    if (calque) calque.remove();
    calque = L.layerGroup().addTo(carte);
    const { resultat, modele } = etat;
    const indice = new Map(resultat.sessions.map((s, i) => [s.id, i]));
    const pivots = new Set(resultat.sessions.map((s) => s.pivot));
    for (const c of etat.communes) {
      const sid = resultat.affectation.get(c.code);
      const session = resultat.sessions[indice.get(sid)];
      const teinte = sid == null ? "#000000" : couleur(indice.get(sid));
      const pivot = session ? modele.parCode.get(session.pivot) : null;
      L.circleMarker([c.lat, c.lon], { radius: pivots.has(c.code) ? 8 : 4, color: teinte, fillColor: teinte, fillOpacity: pivots.has(c.code) ? 1 : 0.6, weight: pivots.has(c.code) ? 3 : 1 })
        .bindTooltip(`${echapper(c.nom)} (${c.categorie})<br>${pivot ? `Formation à ${echapper(pivot.nom)} : ${modele.tau.get(`${c.code}|${session.pivot}`)} min` : "Sans session"}`)
        .addTo(calque);
    }
    carte.fitBounds(L.latLngBounds(etat.communes.map((c) => [c.lat, c.lon])), { padding: [20, 20] });
  }

  // ------------------------------------------------------------ étape 4

  function telecharger(nom, contenu, type) {
    const lien = document.createElement("a");
    lien.href = URL.createObjectURL(new Blob([contenu], { type }));
    lien.download = nom;
    lien.click();
    setTimeout(() => URL.revokeObjectURL(lien.href), 1000);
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
    const sessions = resultat.sessions.map((s) => ({ "Lieu de formation": modele.parCode.get(s.pivot).nom, "Code du lieu": s.pivot,
      "Session pour": s.type, Coordonnateurs: resultat.charge.get(s.id) }));
    const classeur = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(classeur, XLSX.utils.json_to_sheet(sessions), "Sessions");
    XLSX.utils.book_append_sheet(classeur, XLSX.utils.json_to_sheet(communes), "Communes");
    XLSX.writeFile(classeur, `repartition_provisoire_${etiquette()}.xlsx`);
  }

  function etiquette() {
    return etat.annee === M.ESSAI ? "essai" : `ear${etat.annee}`;
  }

  function ouvrirTicket() {
    const depot = depotGithub();
    if (!depot) { alert("Adresse du dépôt GitHub inconnue : à renseigner dans app.js (DEPOT_PAR_DEFAUT)."); return; }
    const s = statistiques();
    const p = etat.params;
    const bilan = [
      `Fichier : ${etat.nomFichier.replace(/\.[^.]+$/, ".csv")} (${etat.communes.length} communes)`,
      `Répartition provisoire : ${etat.resultat.sessions.length} sessions, trajet moyen ${s.moyen.toFixed(1)} min, max ${s.max} min, ${s.nonAffectees.length} commune(s) sans session`,
    ].join("\n");
    const champs = {
      template: MODELE_TICKET,
      title: etat.annee === M.ESSAI ? "Essai (sans historique) : ne pas conserver" : `Campagne EAR ${etat.annee}`,
      labels: etat.annee === M.ESSAI ? "essai" : "campagne",
      annee: String(etat.annee), trajet_max: p.T, max_cc: p.Q, min_cc: p.L, sessions_pc: p.f, sessions_tpc: p.k,
      sessions: etat.resultat.sessions.map((x) => `${x.pivot}:${x.type}`).join(" "),
      bilan, remarque: $("remarque").value,
    };
    const url = `https://github.com/${depot}/issues/new?` + new URLSearchParams(champs).toString();
    window.open(url, "_blank", "noopener");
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
    $("telecharger-communes").addEventListener("click", () =>
      telecharger(etat.nomFichier.replace(/\.[^.]+$/, ".csv"), communesCsv(), "text/csv;charset=utf-8"));
    $("telecharger-repartition").addEventListener("click", telechargerRepartition);
    $("ouvrir-ticket").addEventListener("click", ouvrirTicket);
  }

  initialiserAnnee();
  brancher();
  chargerDonnees()
    .then(initialiserParametres)
    .catch((e) => {
      $("resultat-controle").innerHTML = messages([["erreur", `Données de la page introuvables (${e.message}).`]]);
    });
})();
