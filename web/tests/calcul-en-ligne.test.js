// node --test web/tests/calcul-en-ligne.test.js
const { test } = require("node:test");
const assert = require("node:assert/strict");
const C = require("../calcul-en-ligne.js");

const ID = "0b6c1f3e-2a4d-4c8e-9f10-123456789abc";

test("mot de passe : 4 groupes de 5 caractères sans ambiguïté, tous différents", () => {
  const a = C.genererMotDePasse();
  assert.match(a, /^[a-hj-km-np-z2-9]{5}(-[a-hj-km-np-z2-9]{5}){3}$/);
  assert.notEqual(a, C.genererMotDePasse());
  assert.equal(C.normaliserMotDePasse(" ABCDE-fghjk \n"), "abcde-fghjk");
});

test("chiffrer puis déchiffrer ; mauvais mot de passe et accès altéré refusés", async () => {
  const acces = await C.chiffrer({ jeton: "github_pat_x", depot: "proprio/ear-calculs" }, "abcde-fghjk", 1000);
  assert.equal(acces.version, 1);
  assert.ok(!JSON.stringify(acces).includes("github_pat_x"));
  assert.deepEqual(await C.dechiffrer(acces, "ABCDE-FGHJK"), { jeton: "github_pat_x", depot: "proprio/ear-calculs" });
  await assert.rejects(C.dechiffrer(acces, "mauvais"), /Mot de passe incorrect/);
  const altere = { ...acces, chiffre: C.versBase64(Uint8Array.from(Buffer.from(acces.chiffre, "base64"), (o, i) => (i === 0 ? o ^ 1 : o))) };
  await assert.rejects(C.dechiffrer(altere, "abcde-fghjk"), /Mot de passe incorrect/);
  const sansDepot = await C.chiffrer({ jeton: "x", depot: "../pirate" }, "m", 1000);
  await assert.rejects(C.dechiffrer(sansDepot, "m"), /incomplet/);
});

function fauxFetch(reponses) {
  const appels = [];
  const f = async (url, options) => {
    appels.push({ url, options });
    const r = reponses.shift() || { status: 200, corps: "{}" };
    return new Response(r.status === 404 ? null : r.corps, { status: r.status });
  };
  return { f, appels };
}

test("dépôt d'une demande : fichier puis demande.json, jeton en en-tête", async () => {
  const { f, appels } = fauxFetch([]);
  const depot = new C.Depot({ jeton: "jeton", depot: "proprio/ear-calculs" }, f);
  await depot.deposer(ID, "communes_ear2028.csv", new TextEncoder().encode("a;b\n"), { annee: 2028 });
  assert.equal(appels.length, 2);
  assert.equal(appels[0].url, `https://api.github.com/repos/proprio/ear-calculs/contents/demandes/${ID}/communes_ear2028.csv`);
  assert.equal(appels[1].url.endsWith(`/${ID}/demande.json`), true);
  assert.equal(appels[0].options.method, "PUT");
  assert.equal(appels[0].options.headers.Authorization, "Bearer jeton");
  assert.equal(Buffer.from(JSON.parse(appels[0].options.body).content, "base64").toString(), "a;b\n");
  await assert.rejects(depot.deposer("../x", "f.csv", new Uint8Array(1), {}), /invalide/);
});

test("état absent, état lu, résultats filtrés, jeton retiré", async () => {
  const { f } = fauxFetch([
    { status: 404 },
    { status: 200, corps: JSON.stringify({ etat: "termine", messages: ["ok"] }) },
    { status: 200, corps: JSON.stringify([{ name: "carte_ear2028.html" }, { name: "autre.exe" }]) },
    { status: 401 },
  ]);
  const depot = new C.Depot({ jeton: "j", depot: "p/d" }, f);
  assert.equal(await depot.etat(ID), null);
  assert.equal((await depot.etat(ID)).etat, "termine");
  assert.deepEqual(await depot.resultats(ID), ["carte_ear2028.html"]);
  await assert.rejects(depot.etat(ID), /expiré ou a été retiré/);
  await assert.rejects(depot.telecharger(ID, "../../secret"), /inconnu/);
});

test("dépôt pendant un autre commit : 409 réessayé, autre erreur signalée", async () => {
  const { f, appels } = fauxFetch([{ status: 409 }, { status: 201 }, { status: 201 }, { status: 403 }]);
  const depot = new C.Depot({ jeton: "j", depot: "p/d" }, f);
  depot.attente = 1;
  await depot.deposer(ID, "communes_ear2028.csv", new Uint8Array(1), {});
  assert.equal(appels.length, 3);
  await assert.rejects(depot.ecrire("/x", new Uint8Array(1), "m"), /403/);
});
