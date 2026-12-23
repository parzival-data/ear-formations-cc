#!/usr/bin/env node
/* Versions des scripts de la page (« ?v=… ») : une empreinte du contenu, pour qu'une page à jour
 * ne charge jamais un ancien script gardé en mémoire par le navigateur.
 *
 * Usage : `node outils/web/versions.js` après une modification de web/*.js ; `--verifier` ne change rien
 * et échoue si une version est périmée (vérifié aussi par web/tests/moteur.test.js).
 */
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");

const WEB = path.resolve(__dirname, "../../web");
// Un fichier chargé par un autre vient avant lui : sa version entre dans l'empreinte de l'autre.
const CHARGEMENTS = [
  ["moteur.js", ["calcul.js", "index.html"]],
  ["calcul-en-ligne.js", ["index.html", "acces.html"]],
  ["calcul.js", ["app.js"]],
  ["app.js", ["index.html"]],
  ["acces.js", ["acces.html"]],
];

/** Renvoie les fichiers dont une version est périmée ; les corrige si `ecrire`. */
function versions(ecrire) {
  const textes = new Map();
  const lire = (nom) => {
    if (!textes.has(nom)) textes.set(nom, fs.readFileSync(path.join(WEB, nom), "utf8").replace(/\r\n/g, "\n"));
    return textes.get(nom);
  };
  const perimes = new Set();
  for (const [script, pages] of CHARGEMENTS) {
    const empreinte = crypto.createHash("sha256").update(lire(script)).digest("hex").slice(0, 10);
    for (const page of pages) {
      const motif = new RegExp(`(["'])${script.replace(/\./g, "\\.")}\\?v=[^"']*`);
      if (!motif.test(lire(page))) throw new Error(`${page} ne charge pas ${script}?v=…`);
      const corrige = lire(page).replace(motif, `$1${script}?v=${empreinte}`);
      if (corrige !== lire(page)) perimes.add(page);
      textes.set(page, corrige);
    }
  }
  if (ecrire) for (const page of perimes) fs.writeFileSync(path.join(WEB, page), textes.get(page));
  return [...perimes];
}

module.exports = { versions };

if (require.main === module) {
  const verifier = process.argv.includes("--verifier");
  const perimes = versions(!verifier);
  console.log(perimes.length ? `${verifier ? "Versions périmées" : "Versions mises à jour"} : ${perimes.join(", ")}` : "Versions à jour.");
  if (verifier && perimes.length) process.exitCode = 1;
}
