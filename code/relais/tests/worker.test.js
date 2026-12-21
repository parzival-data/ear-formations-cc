// Tests du relais : node --test tests/ (Node 20 ou plus, sans dépendance).
import { test, before, beforeEach } from "node:test";
import assert from "node:assert/strict";
import relais, { verifierJetonAccess } from "../src/worker.js";

const EQUIPE = "https://equipe-test.cloudflareaccess.com";
const AUD = "aud-test";
const SECRET = "s".repeat(40);
const ORIGINE = "https://ear-relais.exemple.workers.dev";

let cles;
let appelsGithub;
let reponseGithub;

class FauxKV {
  constructor() { this.donnees = new Map(); }
  async get(cle, type) {
    if (!this.donnees.has(cle)) return null;
    const v = this.donnees.get(cle);
    if (type === "json") return JSON.parse(v);
    if (type === "arrayBuffer") return v instanceof ArrayBuffer ? v : new TextEncoder().encode(v).buffer;
    return v;
  }
  async put(cle, valeur) { this.donnees.set(cle, valeur); }
  async delete(cle) { this.donnees.delete(cle); }
  async list({ prefix }) {
    return { keys: [...this.donnees.keys()].filter((k) => k.startsWith(prefix)).map((name) => ({ name })) };
  }
}

let env;

const b64url = (octets) => Buffer.from(octets).toString("base64url");

async function jeton(charge, { cle = cles.privateKey, kid = "k1" } = {}) {
  const entete = b64url(JSON.stringify({ alg: "RS256", kid, typ: "JWT" }));
  const corps = b64url(JSON.stringify(charge));
  const signature = await crypto.subtle.sign("RSASSA-PKCS1-v1_5", cle, new TextEncoder().encode(`${entete}.${corps}`));
  return `${entete}.${corps}.${b64url(new Uint8Array(signature))}`;
}

const maintenant = () => Math.floor(Date.now() / 1000);
const chargeValide = (email = "tuteur@exemple.fr") => ({ iss: EQUIPE, aud: [AUD], email, exp: maintenant() + 600, iat: maintenant() });

async function requetePersonne(chemin, { email = "tuteur@exemple.fr", methode = "GET", corps, entetes = {} } = {}) {
  const headers = { "Cf-Access-Jwt-Assertion": await jeton(chargeValide(email)), ...entetes };
  return relais.fetch(new Request(ORIGINE + chemin, { method: methode, body: corps, headers }), env);
}

function requeteMachine(chemin, { methode = "GET", corps, secret = SECRET } = {}) {
  return relais.fetch(new Request(ORIGINE + chemin, { method: methode, body: corps, headers: { Authorization: `Bearer ${secret}` } }), env);
}

function formulaire({ nom = "communes_ear2028.csv", contenu = "code;categorie;territoire\n01001;PC;A\n", annee = "2028", regles = {} } = {}) {
  const f = new FormData();
  f.set("fichier", new File([contenu], nom));
  f.set("annee", annee);
  for (const [c, v] of Object.entries(regles)) f.set(c, String(v));
  return f;
}

before(async () => {
  cles = await crypto.subtle.generateKey(
    { name: "RSASSA-PKCS1-v1_5", modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" },
    true, ["sign", "verify"]);
  const publique = await crypto.subtle.exportKey("jwk", cles.publicKey);
  globalThis.fetch = async (url, options = {}) => {
    if (String(url) === `${EQUIPE}/cdn-cgi/access/certs`) {
      return new Response(JSON.stringify({ keys: [{ ...publique, kid: "k1" }] }));
    }
    if (String(url).startsWith("https://api.github.com/")) {
      appelsGithub.push({ url: String(url), options });
      return new Response(null, { status: reponseGithub });
    }
    throw new Error(`appel inattendu : ${url}`);
  };
});

beforeEach(() => {
  appelsGithub = [];
  reponseGithub = 204;
  env = {
    DONNEES: new FauxKV(), ACCESS_EQUIPE: EQUIPE, ACCESS_AUD: AUD, AUTORISES: "Tuteur@exemple.fr, autre@exemple.fr",
    GITHUB_DEPOT: "proprio/depot-prive", GITHUB_JETON: "jeton-github", RELAIS_SECRET: SECRET, LIMITE_JOUR: "2",
  };
});

test("jeton Access : signature, audience, émetteur et date vérifiés", async () => {
  assert.equal((await verifierJetonAccess(await jeton(chargeValide()), env)).email, "tuteur@exemple.fr");
  assert.equal(await verifierJetonAccess(await jeton({ ...chargeValide(), aud: ["autre"] }), env), null);
  assert.equal(await verifierJetonAccess(await jeton({ ...chargeValide(), iss: "https://pirate.cloudflareaccess.com" }), env), null);
  assert.equal(await verifierJetonAccess(await jeton({ ...chargeValide(), exp: maintenant() - 1 }), env), null);
  const autres = await crypto.subtle.generateKey(
    { name: "RSASSA-PKCS1-v1_5", modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" }, true, ["sign"]);
  assert.equal(await verifierJetonAccess(await jeton(chargeValide(), { cle: autres.privateKey }), env), null);
  assert.equal(await verifierJetonAccess("pas.un.jeton", env), null);
});

test("sans jeton ou avec une adresse hors liste : refus", async () => {
  const sans = await relais.fetch(new Request(ORIGINE + "/"), env);
  assert.equal(sans.status, 403);
  const intrus = await requetePersonne("/", { email: "intrus@exemple.fr" });
  assert.equal(intrus.status, 403);
  const ok = await requetePersonne("/");
  assert.equal(ok.status, 200);
  assert.match(ok.headers.get("Content-Security-Policy"), /frame-ancestors 'none'/);
});

test("une demande garde le fichier et lance l'action avec le seul identifiant", async () => {
  const r = await requetePersonne("/api/demandes", { methode: "POST", corps: formulaire({ regles: { T: 50 } }) });
  assert.equal(r.status, 201);
  const { demande } = await r.json();
  assert.equal(demande.etat, "attente");
  assert.deepEqual(demande.regles, { T: 50, Q: 14, L: 6, f: 50, k: 5 });
  assert.ok(env.DONNEES.donnees.has(`fichier:${demande.id}`));
  assert.equal(appelsGithub.length, 1);
  assert.equal(appelsGithub[0].url, "https://api.github.com/repos/proprio/depot-prive/actions/workflows/calcul-en-ligne.yml/dispatches");
  assert.deepEqual(JSON.parse(appelsGithub[0].options.body), { ref: "main", inputs: { demande: demande.id } });
  assert.equal(appelsGithub[0].options.headers.Authorization, "Bearer jeton-github");
});

test("demandes refusées : extension, règles, origine, limite par jour", async () => {
  const ext = await requetePersonne("/api/demandes", { methode: "POST", corps: formulaire({ nom: "communes.exe" }) });
  assert.equal(ext.status, 400);
  const regles = await requetePersonne("/api/demandes", { methode: "POST", corps: formulaire({ regles: { L: 20, Q: 10 } }) });
  assert.equal(regles.status, 400);
  const annee = await requetePersonne("/api/demandes", { methode: "POST", corps: formulaire({ annee: "1990" }) });
  assert.equal(annee.status, 400);
  const origine = await requetePersonne("/api/demandes", { methode: "POST", corps: formulaire(), entetes: { Origin: "https://pirate.exemple" } });
  assert.equal(origine.status, 403);
  for (let i = 0; i < 2; i += 1) {
    assert.equal((await requetePersonne("/api/demandes", { methode: "POST", corps: formulaire() })).status, 201);
  }
  assert.equal((await requetePersonne("/api/demandes", { methode: "POST", corps: formulaire() })).status, 429);
  assert.equal(appelsGithub.length, 2);
});

test("GitHub refuse le lancement : la demande passe en échec et le fichier est effacé", async () => {
  reponseGithub = 401;
  const r = await requetePersonne("/api/demandes", { methode: "POST", corps: formulaire() });
  assert.equal(r.status, 502);
  const { demande } = await r.json();
  assert.equal(demande.etat, "echec");
  assert.ok(!env.DONNEES.donnees.has(`fichier:${demande.id}`));
});

test("parcours de la machine, puis téléchargement réservé à l'auteur", async () => {
  const { demande } = await (await requetePersonne("/api/demandes", { methode: "POST", corps: formulaire() })).json();
  const id = demande.id;
  assert.equal((await requeteMachine(`/machine/demandes/${id}`, { secret: "mauvais" })).status, 401);

  const vue = await (await requeteMachine(`/machine/demandes/${id}`)).json();
  assert.equal(vue.annee, 2028);
  assert.equal(vue.email, undefined);
  assert.match(await (await requeteMachine(`/machine/demandes/${id}/fichier`)).text(), /01001;PC;A/);

  assert.equal((await requeteMachine(`/machine/demandes/${id}/resultats/evil.html`, { methode: "PUT", corps: "x" })).status, 404);
  assert.equal((await requeteMachine(`/machine/demandes/${id}/resultats/carte_ear2028.html`, { methode: "PUT", corps: "<html></html>" })).status, 200);
  const etat = await requeteMachine(`/machine/demandes/${id}/etat`, {
    methode: "POST", corps: JSON.stringify({ etat: "termine", messages: ["Terminé en 21 min."], execution: "https://github.com/proprio/depot-prive/actions/runs/1" }),
  });
  assert.equal(etat.status, 200);
  assert.ok(!env.DONNEES.donnees.has(`fichier:${id}`));

  const liste = await (await requetePersonne("/api/demandes")).json();
  assert.equal(liste.demandes[0].etat, "termine");
  assert.deepEqual(liste.demandes[0].resultats, ["carte_ear2028.html"]);
  assert.equal(liste.demandes[0].execution, undefined);

  const telechargement = await requetePersonne(`/api/demandes/${id}/resultats/carte_ear2028.html`);
  assert.equal(telechargement.status, 200);
  assert.match(telechargement.headers.get("Content-Disposition"), /^attachment;/);
  const autre = await requetePersonne(`/api/demandes/${id}/resultats/carte_ear2028.html`, { email: "autre@exemple.fr" });
  assert.equal(autre.status, 404);
  assert.deepEqual((await (await requetePersonne("/api/demandes", { email: "autre@exemple.fr" })).json()).demandes, []);
});

test("secret de la machine trop court : toujours refusé", async () => {
  env.RELAIS_SECRET = "court";
  assert.equal((await requeteMachine("/machine/demandes/x", { secret: "court" })).status, 401);
});
