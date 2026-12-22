/* Calcul en ligne (D-043) : chiffrement de l'accès et échanges avec le dépôt privé des calculs.
 *
 * La page ne contient qu'un accès chiffré (donnees/acces.json) : un jeton GitHub à grain fin,
 * limité au dépôt des calculs (droit « Contents » en écriture), chiffré en AES-GCM avec une clé
 * tirée du mot de passe par PBKDF2-SHA-256. Sans le mot de passe, le fichier ne donne rien.
 * Avec lui, la page dépose la demande dans le dépôt, suit son état et télécharge les résultats.
 * Aucune bibliothèque : WebCrypto et fetch du navigateur (ou de Node pour les tests).
 */
(function (racine, fabrique) {
  if (typeof module === "object" && module.exports) module.exports = fabrique();
  else racine.CalculEnLigne = fabrique();
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  const ITERATIONS = 600000;
  const ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"; // sans 0/o, 1/l/i : se recopie sans erreur
  const RE_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
  const RE_DEPOT = /^[A-Za-z0-9-]+\/[A-Za-z0-9._-]+$/;
  const RE_RESULTAT = /^(?:(?:repartition|carte|rapport)_(?:ear\d{4}|essai)\.(?:xlsx|html|md)|journal\.md)$/;
  const FINAUX = new Set(["termine", "echec", "refuse"]);
  const ETATS = { attente: "en attente", en_cours: "en cours", termine: "terminé", echec: "échec", refuse: "refusé" };

  const encodeur = new TextEncoder();
  const decodeur = new TextDecoder();

  function versBase64(octets) {
    let binaire = "";
    for (let i = 0; i < octets.length; i += 0x8000) binaire += String.fromCharCode.apply(null, octets.subarray(i, i + 0x8000));
    return btoa(binaire);
  }

  function depuisBase64(texte) {
    const binaire = atob(texte.replace(/\s/g, ""));
    const octets = new Uint8Array(binaire.length);
    for (let i = 0; i < binaire.length; i += 1) octets[i] = binaire.charCodeAt(i);
    return octets;
  }

  /** Mot de passe aléatoire de 20 caractères (environ 99 bits), en 4 groupes de 5. */
  function genererMotDePasse() {
    const tirage = crypto.getRandomValues(new Uint32Array(20));
    const lettres = Array.from(tirage, (n) => ALPHABET[n % ALPHABET.length]).join("");
    return lettres.match(/.{5}/g).join("-");
  }

  /** Espaces et majuscules ignorés : le mot de passe se recopie d'un e-mail sans piège. */
  function normaliserMotDePasse(texte) {
    return String(texte || "").toLowerCase().replace(/\s+/g, "");
  }

  async function deriverCle(motDePasse, sel, iterations) {
    const base = await crypto.subtle.importKey("raw", encodeur.encode(normaliserMotDePasse(motDePasse)), "PBKDF2", false, ["deriveKey"]);
    return crypto.subtle.deriveKey({ name: "PBKDF2", salt: sel, iterations, hash: "SHA-256" }, base,
      { name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]);
  }

  async function chiffrer(donnees, motDePasse, iterations = ITERATIONS) {
    const sel = crypto.getRandomValues(new Uint8Array(16));
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const cle = await deriverCle(motDePasse, sel, iterations);
    const chiffre = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv }, cle, encodeur.encode(JSON.stringify(donnees))));
    return { version: 1, iterations, sel: versBase64(sel), iv: versBase64(iv), chiffre: versBase64(chiffre) };
  }

  async function dechiffrer(acces, motDePasse) {
    if (!acces || acces.version !== 1) throw new Error("Accès au calcul en ligne illisible.");
    const cle = await deriverCle(motDePasse, depuisBase64(acces.sel), acces.iterations);
    let clair;
    try {
      clair = await crypto.subtle.decrypt({ name: "AES-GCM", iv: depuisBase64(acces.iv) }, cle, depuisBase64(acces.chiffre));
    } catch {
      throw new Error("Mot de passe incorrect.");
    }
    const donnees = JSON.parse(decodeur.decode(clair));
    if (!donnees.jeton || !RE_DEPOT.test(donnees.depot || "")) throw new Error("Accès au calcul en ligne incomplet.");
    return donnees;
  }

  /** Échanges avec le dépôt des calculs par l'API REST de GitHub. */
  class Depot {
    constructor({ jeton, depot }, f = (...a) => fetch(...a)) {
      this.jeton = jeton;
      this.base = `https://api.github.com/repos/${depot}/contents/demandes`;
      this.f = f;
      this.attente = 1000; // ms avant le premier nouvel essai
    }

    async appel(chemin, options = {}) {
      const reponse = await this.f(this.base + chemin, {
        ...options,
        headers: {
          Authorization: `Bearer ${this.jeton}`,
          Accept: "application/vnd.github+json",
          "X-GitHub-Api-Version": "2022-11-28",
          ...(options.headers || {}),
        },
      });
      if (reponse.status === 404) return null;
      if (reponse.status === 401) throw new Error("Accès refusé par GitHub : le jeton a expiré ou a été retiré.");
      if (!reponse.ok) throw Object.assign(new Error(`GitHub a répondu ${reponse.status}.`), { statut: reponse.status });
      return reponse;
    }

    /** GitHub répond 409 quand un autre commit (état d'un calcul) arrive au même moment : on réessaie. */
    async ecrire(chemin, octets, message) {
      const options = { method: "PUT", body: JSON.stringify({ message, content: versBase64(octets) }) };
      for (let essai = 0; ; essai += 1) {
        try {
          await this.appel(chemin, options);
          return;
        } catch (e) {
          if (e.statut !== 409 || essai >= 3) throw e;
          await new Promise((ok) => setTimeout(ok, this.attente * (essai + 1)));
        }
      }
    }

    /** Le fichier d'abord, puis demande.json, qui déclenche le calcul. */
    async deposer(id, nomFichier, octets, demande) {
      if (!RE_ID.test(id)) throw new Error("Identifiant de demande invalide.");
      await this.ecrire(`/${id}/${nomFichier}`, octets, `Demande ${id} : fichier`);
      await this.ecrire(`/${id}/demande.json`, encodeur.encode(JSON.stringify(demande, null, 1) + "\n"), `Demande ${id}`);
    }

    async etat(id) {
      const reponse = await this.appel(`/${id}/etat.json`, { headers: { Accept: "application/vnd.github.raw+json" }, cache: "no-store" });
      return reponse ? JSON.parse(await reponse.text()) : null;
    }

    async resultats(id) {
      const reponse = await this.appel(`/${id}/resultats`, { cache: "no-store" });
      if (!reponse) return [];
      return (await reponse.json()).map((f) => f.name).filter((nom) => RE_RESULTAT.test(nom));
    }

    async telecharger(id, nom) {
      if (!RE_RESULTAT.test(nom)) throw new Error("Résultat inconnu.");
      const reponse = await this.appel(`/${id}/resultats/${nom}`, { headers: { Accept: "application/vnd.github.raw+json" } });
      if (!reponse) throw new Error("Résultat introuvable.");
      return reponse.blob();
    }
  }

  return { ITERATIONS, ETATS, FINAUX, RE_ID, genererMotDePasse, normaliserMotDePasse, chiffrer, dechiffrer, Depot, versBase64 };
});
