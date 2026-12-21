/**
 * Relais du calcul en ligne (D-042) : Cloudflare Worker entre la page publique et GitHub.
 *
 * - Les personnes (le maître de stage…) passent d'abord par Cloudflare Access : code à usage
 *   unique envoyé par e-mail. Le relais revérifie le jeton d'Access (signature, audience, date)
 *   et l'adresse, qui doit figurer dans le secret AUTORISES.
 * - Une demande = le fichier des communes + l'année + les règles. Le relais garde le fichier
 *   dans KV (7 jours au plus, effacé dès la fin du calcul) et lance l'action
 *   « Calcul en ligne » du dépôt privé (workflow_dispatch) avec le seul identifiant de demande.
 * - L'action (machine de GitHub) lit la demande et le fichier, puis renvoie son état et ses
 *   résultats par les routes /machine/, protégées par le secret RELAIS_SECRET.
 * - Le jeton GitHub ne quitte jamais le relais ; le fichier n'est jamais écrit dans un dépôt.
 *
 * Liaisons (wrangler.toml) : KV « DONNEES ». Variables : ACCESS_EQUIPE (https://<équipe>.cloudflareaccess.com),
 * GITHUB_DEPOT (propriétaire/dépôt privé), GITHUB_WORKFLOW, GITHUB_BRANCHE, LIMITE_JOUR.
 * Secrets : ACCESS_AUD, AUTORISES (adresses séparées par des virgules), GITHUB_JETON, RELAIS_SECRET.
 */

const RE_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const EXTENSIONS = [".ods", ".xlsx", ".csv"];
const TAILLE_MAX = 2 * 1024 * 1024;
const RESULTAT_MAX = 10 * 1024 * 1024;
const RE_RESULTAT = /^(?:(?:repartition|carte|rapport)_(?:ear\d{4}|essai)\.(?:xlsx|html|md)|journal\.md)$/;
const JOUR = 86400;
const DUREE_FICHIER = 7 * JOUR;
const DUREE_DEMANDE = 30 * JOUR;
const ETATS = { attente: "en attente", en_cours: "en cours", termine: "terminé", echec: "échec" };
const FINAUX = new Set(["termine", "echec"]);
// Règles (D-026) : clé du code -> [défaut, minimum, maximum, libellé métier].
const REGLES = {
  T: [60, 5, 240, "Trajet maximal vers le lieu de formation (minutes)"],
  Q: [14, 1, 200, "Nombre maximal de coordonnateurs par session"],
  L: [6, 1, 200, "Nombre minimal de coordonnateurs par session"],
  f: [50, 1, 500, "Nombre maximal de sessions pour les communes PC"],
  k: [5, 1, 500, "Nombre maximal de sessions pour les communes TPC"],
};
const TYPES = {
  ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  ".html": "text/html; charset=utf-8",
  ".md": "text/markdown; charset=utf-8",
};

// ------------------------------------------------------------------ réponses

const ENTETES_SURS = {
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "no-referrer",
  "Cache-Control": "no-store",
};

function json(donnees, statut = 200) {
  return new Response(JSON.stringify(donnees), {
    status: statut,
    headers: { "Content-Type": "application/json; charset=utf-8", ...ENTETES_SURS },
  });
}

function erreur(statut, message) {
  return json({ erreur: message }, statut);
}

// ------------------------------------------------------------------ Cloudflare Access

let certificats = { cles: null, lu: 0, source: "" };

function base64urlOctets(texte) {
  const b64 = texte.replace(/-/g, "+").replace(/_/g, "/").padEnd(Math.ceil(texte.length / 4) * 4, "=");
  const brut = atob(b64);
  return Uint8Array.from(brut, (c) => c.charCodeAt(0));
}

function base64urlJson(texte) {
  return JSON.parse(new TextDecoder().decode(base64urlOctets(texte)));
}

async function cleAccess(env, kid, forcer = false) {
  const source = `${env.ACCESS_EQUIPE}/cdn-cgi/access/certs`;
  const perime = Date.now() - certificats.lu > 3600 * 1000 || certificats.source !== source;
  if (forcer || perime || !certificats.cles) {
    const reponse = await fetch(source);
    if (!reponse.ok) throw new Error(`certificats Access illisibles (${reponse.status})`);
    certificats = { cles: (await reponse.json()).keys || [], lu: Date.now(), source };
  }
  return certificats.cles.find((c) => c.kid === kid);
}

/** Vérifie le jeton posé par Cloudflare Access ; renvoie son contenu, ou null. */
export async function verifierJetonAccess(jeton, env, maintenant = Date.now() / 1000) {
  if (!jeton || !env.ACCESS_EQUIPE || !env.ACCESS_AUD) return null;
  const morceaux = jeton.split(".");
  if (morceaux.length !== 3) return null;
  let entete, charge;
  try {
    entete = base64urlJson(morceaux[0]);
    charge = base64urlJson(morceaux[1]);
  } catch {
    return null;
  }
  if (entete.alg !== "RS256" || !entete.kid) return null;
  let jwk = await cleAccess(env, entete.kid);
  if (!jwk) jwk = await cleAccess(env, entete.kid, true);
  if (!jwk) return null;
  const cle = await crypto.subtle.importKey(
    "jwk", { kty: jwk.kty, n: jwk.n, e: jwk.e, alg: "RS256", ext: true },
    { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }, false, ["verify"]);
  const valide = await crypto.subtle.verify(
    "RSASSA-PKCS1-v1_5", cle, base64urlOctets(morceaux[2]),
    new TextEncoder().encode(`${morceaux[0]}.${morceaux[1]}`));
  if (!valide) return null;
  const audiences = Array.isArray(charge.aud) ? charge.aud : [charge.aud];
  if (charge.iss !== env.ACCESS_EQUIPE || !audiences.includes(env.ACCESS_AUD)) return null;
  if (!(charge.exp > maintenant) || (charge.nbf && charge.nbf > maintenant + 60)) return null;
  return charge;
}

function autorises(env) {
  return new Set(String(env.AUTORISES || "").split(",").map((a) => a.trim().toLowerCase()).filter(Boolean));
}

/** Adresse de la personne connectée si elle est autorisée, sinon null. */
async function personne(request, env) {
  const charge = await verifierJetonAccess(request.headers.get("Cf-Access-Jwt-Assertion"), env);
  const email = String(charge?.email || "").toLowerCase();
  return email && autorises(env).has(email) ? email : null;
}

// ------------------------------------------------------------------ secret de la machine

async function empreinte(texte) {
  return new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(texte)));
}

/** Comparaison en temps constant (des empreintes, donc de longueur fixe). */
async function secretMachineValide(request, env) {
  const attendu = String(env.RELAIS_SECRET || "");
  if (attendu.length < 32) return false;
  const recu = (request.headers.get("Authorization") || "").replace(/^Bearer\s+/i, "");
  const [a, b] = await Promise.all([empreinte(recu), empreinte(attendu)]);
  let difference = 0;
  for (let i = 0; i < a.length; i += 1) difference |= a[i] ^ b[i];
  return difference === 0;
}

// ------------------------------------------------------------------ stockage (KV)

async function lireDemande(env, id) {
  return RE_ID.test(id) ? env.DONNEES.get(`demande:${id}`, "json") : null;
}

async function ecrireDemande(env, demande) {
  await env.DONNEES.put(`demande:${demande.id}`, JSON.stringify(demande), { expirationTtl: DUREE_DEMANDE });
}

async function demandesDe(env, email) {
  const liste = await env.DONNEES.list({ prefix: `index:${email}:` });
  const ids = liste.keys.map((k) => k.name.split(":").pop());
  const demandes = await Promise.all(ids.map((id) => lireDemande(env, id)));
  return demandes.filter(Boolean).sort((a, b) => b.cree.localeCompare(a.cree));
}

function vuePersonne(d) {
  return {
    id: d.id, cree: d.cree, maj: d.maj, nom_fichier: d.nom_fichier, annee: d.annee, regles: d.regles,
    etat: d.etat, etat_libelle: ETATS[d.etat], messages: d.messages || [], resultats: d.resultats || [],
  };
}

// ------------------------------------------------------------------ demandes des personnes

function lireAnnee(texte, maintenant = new Date()) {
  if (texte === "essai") return "essai";
  const annee = Number(texte);
  const actuelle = maintenant.getUTCFullYear();
  return Number.isInteger(annee) && annee >= actuelle - 1 && annee <= actuelle + 5 ? annee : null;
}

function lireRegles(formulaire) {
  const regles = {};
  for (const [cle, [defaut, min, max, libelle]] of Object.entries(REGLES)) {
    const brut = formulaire.get(cle);
    const valeur = brut === null || brut === "" ? defaut : Number(brut);
    if (!Number.isInteger(valeur) || valeur < min || valeur > max) {
      return { erreur: `${libelle} : nombre entier entre ${min} et ${max} attendu.` };
    }
    regles[cle] = valeur;
  }
  if (regles.L > regles.Q) return { erreur: "Le minimum de coordonnateurs par session dépasse le maximum." };
  return { regles };
}

async function lancerAction(env, id) {
  const depot = env.GITHUB_DEPOT;
  const workflow = env.GITHUB_WORKFLOW || "calcul-en-ligne.yml";
  return fetch(`https://api.github.com/repos/${depot}/actions/workflows/${workflow}/dispatches`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.GITHUB_JETON}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "ear-relais",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ ref: env.GITHUB_BRANCHE || "main", inputs: { demande: id } }),
  });
}

async function creerDemande(request, env, email) {
  const origine = request.headers.get("Origin");
  if (origine && origine !== new URL(request.url).origin) return erreur(403, "Origine refusée.");
  let formulaire;
  try {
    formulaire = await request.formData();
  } catch {
    return erreur(400, "Formulaire illisible.");
  }
  const fichier = formulaire.get("fichier");
  if (!fichier || typeof fichier === "string") return erreur(400, "Choisissez le fichier des communes.");
  const nom = String(fichier.name || "").slice(0, 120);
  const extension = nom.slice(nom.lastIndexOf(".")).toLowerCase();
  if (!EXTENSIONS.includes(extension)) return erreur(400, "Fichier .ods, .xlsx ou .csv attendu.");
  if (fichier.size === 0 || fichier.size > TAILLE_MAX) return erreur(400, "Fichier vide ou trop gros (2 Mo au plus).");
  const annee = lireAnnee(String(formulaire.get("annee") || ""));
  if (annee === null) return erreur(400, "Année de l'EAR invalide.");
  const { regles, erreur: erreurRegles } = lireRegles(formulaire);
  if (erreurRegles) return erreur(400, erreurRegles);
  const remarque = String(formulaire.get("remarque") || "").slice(0, 1000);

  const limite = Number(env.LIMITE_JOUR || 4);
  const veille = new Date(Date.now() - JOUR * 1000).toISOString();
  const recentes = (await demandesDe(env, email)).filter((d) => d.cree > veille);
  if (recentes.length >= limite) {
    return erreur(429, `Limite atteinte : ${limite} calculs par 24 heures. Réessayez plus tard.`);
  }

  const id = crypto.randomUUID();
  const maintenant = new Date().toISOString();
  const demande = {
    id, email, cree: maintenant, maj: maintenant, nom_fichier: nom, annee, regles, remarque,
    etat: "attente", messages: [], resultats: [],
  };
  await env.DONNEES.put(`fichier:${id}`, await fichier.arrayBuffer(), { expirationTtl: DUREE_FICHIER });
  await ecrireDemande(env, demande);
  await env.DONNEES.put(`index:${email}:${maintenant}:${id}`, "", { expirationTtl: DUREE_DEMANDE });

  const reponse = await lancerAction(env, id);
  if (!reponse.ok) {
    demande.etat = "echec";
    demande.messages = [`Le calcul n'a pas pu être lancé (GitHub a répondu ${reponse.status}). Prévenez la personne qui vous a donné l'accès.`];
    await ecrireDemande(env, demande);
    await env.DONNEES.delete(`fichier:${id}`);
    return json({ demande: vuePersonne(demande) }, 502);
  }
  return json({ demande: vuePersonne(demande) }, 201);
}

async function telechargerResultat(env, email, id, nom) {
  const demande = await lireDemande(env, id);
  if (!demande || demande.email !== email || !RE_RESULTAT.test(nom) || !demande.resultats.includes(nom)) {
    return erreur(404, "Résultat introuvable.");
  }
  const contenu = await env.DONNEES.get(`resultat:${id}:${nom}`, "arrayBuffer");
  if (!contenu) return erreur(404, "Résultat expiré.");
  const extension = nom.slice(nom.lastIndexOf("."));
  // Toujours en pièce jointe : la carte HTML ne doit jamais s'exécuter sur l'adresse du relais.
  return new Response(contenu, {
    headers: {
      "Content-Type": TYPES[extension] || "application/octet-stream",
      "Content-Disposition": `attachment; filename="${nom}"`,
      ...ENTETES_SURS,
    },
  });
}

// ------------------------------------------------------------------ routes de la machine

async function routeMachine(request, env, chemin) {
  if (!(await secretMachineValide(request, env))) return erreur(401, "Secret de la machine invalide.");
  const [, , , id, objet, nom] = chemin.split("/"); // /machine/demandes/<id>/<objet>/<nom>
  const demande = await lireDemande(env, id || "");
  if (!demande) return erreur(404, "Demande inconnue.");

  if (request.method === "GET" && !objet) {
    const { email, ...sansAdresse } = demande; // la machine n'a pas besoin de l'adresse
    return json(sansAdresse);
  }
  if (request.method === "GET" && objet === "fichier") {
    const contenu = await env.DONNEES.get(`fichier:${id}`, "arrayBuffer");
    return contenu ? new Response(contenu, { headers: { "Content-Type": "application/octet-stream" } })
      : erreur(404, "Fichier absent (déjà traité ou expiré).");
  }
  if (request.method === "PUT" && objet === "resultats" && RE_RESULTAT.test(nom || "")) {
    const contenu = await request.arrayBuffer();
    if (contenu.byteLength > RESULTAT_MAX) return erreur(413, "Résultat trop gros.");
    await env.DONNEES.put(`resultat:${id}:${nom}`, contenu, { expirationTtl: DUREE_DEMANDE });
    if (!demande.resultats.includes(nom)) demande.resultats.push(nom);
    demande.maj = new Date().toISOString();
    await ecrireDemande(env, demande);
    return json({ ok: true });
  }
  if (request.method === "POST" && objet === "etat") {
    let corps;
    try {
      corps = await request.json();
    } catch {
      return erreur(400, "JSON attendu.");
    }
    if (!(corps.etat in ETATS)) return erreur(400, "État inconnu.");
    demande.etat = corps.etat;
    demande.messages = (Array.isArray(corps.messages) ? corps.messages : []).slice(-60).map((m) => String(m).slice(0, 400));
    if (typeof corps.execution === "string" && corps.execution.startsWith("https://github.com/")) demande.execution = corps.execution;
    demande.maj = new Date().toISOString();
    await ecrireDemande(env, demande);
    if (FINAUX.has(corps.etat)) await env.DONNEES.delete(`fichier:${id}`);
    return json({ ok: true });
  }
  return erreur(404, "Route inconnue.");
}

// ------------------------------------------------------------------ page

const CSP = "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; "
  + "form-action 'self'; frame-ancestors 'none'; base-uri 'none'";

function page(contenu, type) {
  return new Response(contenu, {
    headers: { "Content-Type": type, "Content-Security-Policy": CSP, ...ENTETES_SURS },
  });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const chemin = url.pathname;
    if (chemin.startsWith("/machine/")) return routeMachine(request, env, chemin);

    const email = await personne(request, env);
    if (!email) return erreur(403, "Accès refusé : cette adresse n'est pas autorisée.");

    if (request.method === "GET" && chemin === "/") return page(PAGE_HTML, "text/html; charset=utf-8");
    if (request.method === "GET" && chemin === "/relais.js") return page(PAGE_JS, "text/javascript; charset=utf-8");
    if (request.method === "GET" && chemin === "/relais.css") return page(PAGE_CSS, "text/css; charset=utf-8");
    if (request.method === "GET" && chemin === "/api/moi") {
      return json({ email, regles: Object.fromEntries(Object.entries(REGLES).map(([c, [d, min, max, l]]) => [c, { defaut: d, min, max, libelle: l }])) });
    }
    if (request.method === "GET" && chemin === "/api/demandes") {
      return json({ demandes: (await demandesDe(env, email)).map(vuePersonne) });
    }
    if (request.method === "POST" && chemin === "/api/demandes") return creerDemande(request, env, email);
    const resultat = chemin.match(/^\/api\/demandes\/([0-9a-f-]{36})\/resultats\/([A-Za-z0-9_.]+)$/);
    if (request.method === "GET" && resultat) return telechargerResultat(env, email, resultat[1], resultat[2]);
    return erreur(404, "Page inconnue.");
  },
};

// ------------------------------------------------------------------ contenu de la page

const PAGE_HTML = `<!doctype html>
<html lang="fr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>Formations EAR : calcul définitif</title>
<link rel="stylesheet" href="/relais.css">
</head>
<body>
<main>
  <h1>Calcul définitif des formations EAR</h1>
  <p class="aide">Connecté : <b id="moi">…</b>. Le calcul prend en général 20 à 40 minutes. Vous pouvez fermer la page et revenir : vos demandes restent listées ci-dessous pendant 30 jours.</p>

  <section>
    <h2>Nouvelle demande</h2>
    <form id="formulaire">
      <label>Année de l'EAR <select name="annee" id="annee"></select></label>
      <label>Fichier des communes (.ods, .xlsx ou .csv)
        <input type="file" name="fichier" id="fichier" accept=".ods,.xlsx,.csv" required></label>
      <details>
        <summary>Règles (valeurs habituelles déjà remplies)</summary>
        <div id="regles"></div>
      </details>
      <label>Remarque (facultatif) <textarea name="remarque" maxlength="1000"></textarea></label>
      <button type="submit" id="envoyer">Lancer le calcul</button>
      <p id="retour" role="status"></p>
    </form>
  </section>

  <section>
    <h2>Vos demandes</h2>
    <div id="demandes"><p class="aide">Chargement…</p></div>
  </section>
  <p class="aide pied">Outil indépendant réalisé dans le cadre d'un stage : ce n'est pas un site officiel d'une administration. Votre fichier est effacé dès la fin du calcul ; les résultats sont gardés 30 jours.</p>
</main>
<script src="/relais.js"></script>
</body>
</html>`;

const PAGE_CSS = `
:root { color-scheme: light dark; --accent: #0f417a; --fond: #f5f5f7; --carte: #fff; --texte: #1d1d1f; --doux: #6e6e73; --ok: #1f7a3a; --ko: #b3261e; }
@media (prefers-color-scheme: dark) { :root { --accent: #6ea8fe; --fond: #000; --carte: #1c1c1e; --texte: #f5f5f7; --doux: #a1a1a6; --ok: #5ccf7d; --ko: #ff6b61; } }
* { box-sizing: border-box; }
body { margin: 0; background: var(--fond); color: var(--texte); font: 16px/1.5 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
main { max-width: 760px; margin: 0 auto; padding: 32px 20px 64px; }
h1 { font-size: 1.9rem; margin: 0 0 8px; }
h2 { font-size: 1.2rem; margin: 0 0 14px; }
section { background: var(--carte); border-radius: 16px; padding: 22px; margin: 20px 0; box-shadow: 0 1px 6px rgba(0,0,0,.06); }
label { display: block; margin: 0 0 14px; font-weight: 500; }
input, select, textarea { display: block; margin-top: 6px; font: inherit; padding: 8px 10px; border-radius: 10px; border: 1px solid color-mix(in srgb, var(--texte) 20%, transparent); background: transparent; color: inherit; width: 100%; }
textarea { min-height: 70px; }
details { margin: 0 0 14px; }
summary { cursor: pointer; color: var(--accent); margin-bottom: 10px; }
button { font: inherit; font-weight: 600; border: 0; border-radius: 999px; padding: 11px 22px; min-height: 44px; background: var(--accent); color: #fff; cursor: pointer; }
button:disabled { opacity: .5; cursor: wait; }
.aide { color: var(--doux); font-size: .94rem; }
.pied { font-size: .82rem; }
.erreur { color: var(--ko); }
.demande { border-top: 1px solid color-mix(in srgb, var(--texte) 12%, transparent); padding: 12px 0; }
.demande:first-child { border-top: 0; }
.etat { font-weight: 600; }
.etat.termine { color: var(--ok); }
.etat.echec { color: var(--ko); }
.demande ul { margin: 6px 0 0; padding-left: 20px; }
.messages { margin: 8px 0 0; padding: 8px 10px; border-radius: 8px; background: color-mix(in srgb, var(--texte) 6%, transparent); font-size: .85rem; white-space: pre-wrap; max-height: 220px; overflow: auto; }
`;

const PAGE_JS = `
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const texte = (balise, contenu, classe) => { const e = document.createElement(balise); if (contenu !== undefined) e.textContent = contenu; if (classe) e.className = classe; return e; };
  const parametres = new URLSearchParams(location.search);
  let minuterie = null;

  function remplirAnnees() {
    const actuelle = new Date().getFullYear();
    const voulue = parametres.get("annee");
    for (let a = actuelle; a <= actuelle + 3; a += 1) $("annee").add(new Option(String(a), String(a)));
    $("annee").add(new Option("Essai (sans historique)", "essai"));
    $("annee").value = voulue && [...$("annee").options].some((o) => o.value === voulue) ? voulue : String(actuelle + 1);
  }

  function remplirRegles(regles) {
    for (const [cle, r] of Object.entries(regles)) {
      const label = texte("label", r.libelle);
      const champ = document.createElement("input");
      Object.assign(champ, { type: "number", name: cle, min: r.min, max: r.max, step: 1, required: true });
      const voulu = Number(parametres.get(cle));
      champ.value = Number.isInteger(voulu) && voulu >= r.min && voulu <= r.max ? voulu : r.defaut;
      label.append(champ);
      $("regles").append(label);
    }
    if ([...Object.keys(regles)].some((c) => parametres.has(c))) $("regles").parentElement.open = true;
  }

  function dateFr(iso) {
    return new Date(iso).toLocaleString("fr-FR", { dateStyle: "short", timeStyle: "short" });
  }

  function afficher(demandes) {
    const zone = $("demandes");
    zone.replaceChildren();
    if (!demandes.length) { zone.append(texte("p", "Aucune demande pour l'instant.", "aide")); return; }
    for (const d of demandes) {
      const bloc = texte("div", undefined, "demande");
      const titre = texte("div");
      titre.append(texte("span", d.etat_libelle, "etat " + d.etat), texte("span", " · " + d.nom_fichier + " · " + (d.annee === "essai" ? "essai" : "EAR " + d.annee) + " · " + dateFr(d.cree), "aide"));
      bloc.append(titre);
      if (d.resultats.length) {
        const liste = document.createElement("ul");
        for (const nom of d.resultats) {
          const li = document.createElement("li");
          const lien = texte("a", nom);
          lien.href = "/api/demandes/" + d.id + "/resultats/" + encodeURIComponent(nom);
          li.append(lien);
          liste.append(li);
        }
        bloc.append(liste);
      }
      if (d.messages.length && d.etat !== "attente") bloc.append(texte("div", d.messages.join("\\n"), "messages"));
      zone.append(bloc);
    }
  }

  async function charger() {
    try {
      const r = await fetch("/api/demandes", { credentials: "same-origin" });
      if (!r.ok) throw new Error("code " + r.status);
      const { demandes } = await r.json();
      afficher(demandes);
      clearTimeout(minuterie);
      if (demandes.some((d) => d.etat === "attente" || d.etat === "en_cours")) minuterie = setTimeout(charger, 30000);
    } catch (e) {
      $("demandes").replaceChildren(texte("p", "Liste illisible (" + e.message + "). Rechargez la page.", "erreur"));
    }
  }

  async function envoyer(evenement) {
    evenement.preventDefault();
    const bouton = $("envoyer");
    bouton.disabled = true;
    $("retour").className = "aide";
    $("retour").textContent = "Envoi…";
    try {
      const r = await fetch("/api/demandes", { method: "POST", body: new FormData($("formulaire")), credentials: "same-origin" });
      const corps = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(corps.erreur || (corps.demande && corps.demande.messages[0]) || "code " + r.status);
      $("retour").textContent = "Demande envoyée. Le résultat apparaîtra ci-dessous (la liste se met à jour toute seule).";
      $("fichier").value = "";
      await charger();
    } catch (e) {
      $("retour").className = "erreur";
      $("retour").textContent = e.message;
    } finally {
      bouton.disabled = false;
    }
  }

  async function demarrer() {
    remplirAnnees();
    $("formulaire").addEventListener("submit", envoyer);
    const r = await fetch("/api/moi", { credentials: "same-origin" });
    if (!r.ok) { $("moi").textContent = "accès refusé"; return; }
    const moi = await r.json();
    $("moi").textContent = moi.email;
    remplirRegles(moi.regles);
    await charger();
  }

  demarrer();
})();
`;
