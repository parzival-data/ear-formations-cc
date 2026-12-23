// node --test code/calcul-en-ligne/tests/acces.test.js
const { test } = require("node:test");
const assert = require("node:assert/strict");
const { verifier } = require("../../../web/acces.js");

const DEPOT = "proprio/ear-calculs";

/** GitHub simulé : chemin de l'API -> [statut, corps]. */
function github(reponses) {
  const base = { [`/repos/${DEPOT}`]: [200, { private: true }], ...reponses };
  return async (url) => {
    const [statut, corps] = base[url.replace("https://api.github.com", "")] || [404, {}];
    return new Response(JSON.stringify(corps), { status: statut });
  };
}
const LISTE = "/user/repos?visibility=private&per_page=100";

test("jeton limité au dépôt des calculs : accepté", async () => {
  await verifier("j", DEPOT, github({ [LISTE]: [200, [{ full_name: "Proprio/ear-calculs" }]] }));
});

test("jeton qui ouvre un autre dépôt privé : refusé", async () => {
  const f = github({ [LISTE]: [200, [{ full_name: DEPOT }, { full_name: "proprio/stage" }]], "/repos/proprio/stage": [200, { private: true }] });
  await assert.rejects(verifier("j", DEPOT, f), /trop large.*proprio\/stage/);
});

test("autre dépôt listé mais fermé au jeton : accepté", async () => {
  await verifier("j", DEPOT, github({ [LISTE]: [200, [{ full_name: "proprio/stage" }]] }));
});

test("portée invérifiable, dépôt public ou jeton expiré : refusés", async () => {
  await assert.rejects(verifier("j", DEPOT, github({ [LISTE]: [503, {}] })), /503/);
  await assert.rejects(verifier("j", DEPOT, github({ [`/repos/${DEPOT}`]: [200, { private: false }] })), /privé/);
  await assert.rejects(verifier("j", DEPOT, github({ [`/repos/${DEPOT}`]: [401, {}] })), /expiré/);
});
