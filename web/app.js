/* Interface de la page : lecture du fichier, proposition des sessions, carte, envoi. Règles dans moteur.js. */
(function () {
  "use strict";
  const M = window.Moteur;
  const $ = (id) => document.getElementById(id);

  // Aucune adresse dans le code : la personne écrit celle du destinataire
  // (retenue dans ce navigateur pour la fois suivante).
  const CLE_DESTINATAIRE = "ear-destinataire";
  const COULEURS = ["#1f77b4", "#d62728", "#2ca02c", "#9467bd", "#ff7f0e", "#17becf", "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22"];

  const etat = {
    referentiel: new Map(), trajets: null, regles: null,
    nomFichier: "", annee: null, communes: [], params: {}, sessions: [], modele: null, resultat: null, compteur: 0,
  };
  let carte = null;
  let calque = null;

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
    const [communes, trajets, regles] = await Promise.all(["communes.json", "trajets.json", "regles.json"].map(lire));
    for (const c of communes) etat.referentiel.set(c.code, c);
    etat.trajets = M.indexerTrajets(communes.map((c) => c.code), trajets.paires);
    etat.regles = regles;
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
    ["etape-sessions", "etape-envoi"].forEach((id) => ($(id).hidden = true));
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
    remplirListeCommunes();
    $("noms-fichiers").textContent = `(${nomCommunesCsv()} et ${nomRepartition()})`;
    ["etape-sessions", "etape-envoi"].forEach((id) => ($(id).hidden = false));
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
        etat.params[cle] = valeur;
        proposer();
      });
    }
  }

  // ------------------------------------------------------------ étape 2

  /** Choix automatique des lieux de formation (liste nouvelle, sans répartition antérieure). */
  function proposer() {
    $("bilan").innerHTML = `<p class="attente">Calcul de la répartition en cours (quelques secondes)…</p>`;
    $("sessions").innerHTML = "";
    if (calque) calque.remove();
    // Laisse le navigateur afficher le message avant le calcul.
    setTimeout(() => {
      try {
        etat.modele = M.construireModele(etat.communes, etat.trajets, etat.regles, etat.params);
        const proposition = M.proposerSessions(etat.modele);
        etat.sessions = proposition.sessions.map((s) => ({ ...s }));
        etat.resultat = proposition.resultat;
        afficherResultat();
      } catch (e) {
        etat.resultat = null;
        $("bilan").innerHTML = messages([["erreur", `Répartition impossible : ${e.message}`]]);
      }
    }, 30);
  }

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
    XLSX.writeFile(classeur, nomRepartition());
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
    // Traits commune → lieu de formation, puis communes, puis lieux.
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
    g.fillText(`${resultat.sessions.length} sessions, ${st.cc} coordonnateurs, trajet moyen ${st.moyen.toFixed(1)} min, le plus long ${st.max} min.` +
      " Gros points : lieux de formation ; petits points : communes, de la couleur de leur lieu.", marge, 94);
    g.font = "16px system-ui, sans-serif";
    g.fillText(`Calcul rapide du ${new Date().toLocaleDateString("fr-FR")}, avant le calcul définitif. Coordonnées : geo.api.gouv.fr.`, marge, hauteur - 24);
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

  function telechargerEnvoi() {
    telecharger(nomCommunesCsv(), communesCsv(), "text/csv;charset=utf-8");
    // Deux téléchargements d'un coup : le second un peu après, sinon certains navigateurs l'ignorent.
    setTimeout(telechargerRepartition, 600);
  }

  function ecrireMail() {
    const champ = $("destinataire");
    const adresse = champ.value.trim();
    if (!adresse || !champ.checkValidity()) {
      champ.setCustomValidity(adresse ? "" : "Écrivez l'adresse e-mail du destinataire.");
      champ.reportValidity();
      champ.setCustomValidity("");
      return;
    }
    ecrireMemoire(CLE_DESTINATAIRE, adresse);
    const s = statistiques();
    const p = etat.params;
    const essai = etat.annee === M.ESSAI;
    const objet = essai ? "Formations EAR : essai (ne pas conserver)" : `Formations EAR ${etat.annee} : fichier des communes`;
    const corps = [
      "Bonjour,",
      "",
      `Voici le fichier des communes pour ${essai ? "un essai (sans historique)" : `l'EAR ${etat.annee}`}, à passer au calcul définitif.`,
      "Pièces jointes :",
      `- ${nomCommunesCsv()} (${etat.communes.length} communes)`,
      `- ${nomRepartition()} (répartition provisoire)`,
      "",
      `Règles : trajet max ${p.T} min, ${p.L} à ${p.Q} coordonnateurs par session, ${p.f} sessions PC et ${p.k} sessions TPC au plus.`,
      `Répartition provisoire : ${etat.resultat.sessions.length} sessions, trajet moyen ${s.moyen.toFixed(1)} min, max ${s.max} min, ${s.nonAffectees.length} commune(s) sans session.`,
      `Sessions : ${etat.resultat.sessions.map((x) => `${x.pivot}:${x.type}`).join(" ")}`,
    ];
    const remarque = $("remarque").value.trim();
    if (remarque) corps.push("", "Remarque :", remarque);
    corps.push("", "Merci !");
    const url = `mailto:${adresse}?subject=${encodeURIComponent(objet)}&body=${encodeURIComponent(corps.join("\n"))}`;
    location.href = url;
    $("adresse-secours").innerHTML = `<span class="aide">Votre messagerie devrait s'ouvrir. Sinon, écrivez vous-même l'e-mail en joignant les deux fichiers.</span>`;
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
    $("reproposer").addEventListener("click", proposer);
    $("telecharger-repartition").addEventListener("click", telechargerRepartition);
    $("telecharger-carte").addEventListener("click", telechargerCarte);
    $("telecharger-envoi").addEventListener("click", telechargerEnvoi);
    $("ecrire-mail").addEventListener("click", ecrireMail);
    $("destinataire").value = lireMemoire(CLE_DESTINATAIRE);
  }

  initialiserAnnee();
  brancher();
  chargerDonnees()
    .then(initialiserParametres)
    .catch((e) => {
      $("resultat-controle").innerHTML = messages([["erreur", `Données de la page introuvables (${e.message}).`]]);
    });
})();
