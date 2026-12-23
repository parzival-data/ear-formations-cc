/* Préparation de l'accès au calcul en ligne (D-043) : vérifie le jeton puis le chiffre. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);

  /** Refuse un jeton qui n'ouvre pas le dépôt des calculs, ou qui ouvre un autre dépôt privé. */
  async function verifier(jeton, depot, f = (...a) => fetch(...a)) {
    const appel = (chemin) => f(`https://api.github.com${chemin}`, {
      headers: { Authorization: `Bearer ${jeton}`, Accept: "application/vnd.github+json" },
      cache: "no-store",
    });
    const r = await appel(`/repos/${depot}`);
    if (r.status === 401) throw new Error("Jeton refusé par GitHub (expiré, mal copié ou supprimé).");
    if (r.status === 404) throw new Error("Ce jeton n'ouvre pas ce dépôt : vérifiez « Only select repositories ».");
    if (!r.ok) throw new Error(`GitHub a répondu ${r.status}.`);
    const infos = await r.json();
    if (!infos.private) throw new Error("Le dépôt des calculs doit être privé.");

    // Le mot de passe est partagé : le jeton ne doit donner accès à rien d'autre.
    const liste = await appel("/user/repos?visibility=private&per_page=100");
    if (!liste.ok) throw new Error(`Impossible de vérifier que le jeton n'ouvre rien d'autre (GitHub a répondu ${liste.status}). Réessayez.`);
    const autres = (await liste.json()).map((d) => d.full_name).filter((nom) => nom.toLowerCase() !== depot.toLowerCase());
    for (const nom of autres) {
      // La liste seule ne prouve pas l'accès : on essaie d'ouvrir le dépôt.
      const essai = await appel(`/repos/${nom}`);
      if (essai.status === 404 || essai.status === 403) continue;
      if (!essai.ok) throw new Error(`Impossible de vérifier l'accès du jeton à ${nom} (GitHub a répondu ${essai.status}). Réessayez.`);
      throw new Error(`Jeton trop large : il ouvre aussi ${nom}. Créez-en un autre avec « Only select repositories » et ${depot} seulement, puis supprimez celui-ci.`);
    }
  }

  if (typeof module !== "undefined" && module.exports) { // tests Node
    module.exports = { verifier };
    return;
  }
  const C = window.CalculEnLigne;

  async function preparer() {
    const jeton = $("jeton").value.trim();
    const depot = $("depot").value.trim();
    $("retour").className = "aide";
    $("retour").textContent = "Vérification auprès de GitHub…";
    try {
      if (!/^github_pat_\w+$/.test(jeton)) throw new Error("Collez un jeton à grain fin (il commence par github_pat_).");
      await verifier(jeton, depot);
      const motDePasse = C.genererMotDePasse();
      const acces = await C.chiffrer({ jeton, depot }, motDePasse);
      await C.dechiffrer(acces, motDePasse);
      $("mot-de-passe").textContent = motDePasse;
      $("acces").value = JSON.stringify(acces, null, 1);
      $("sortie").hidden = false;
      $("jeton").value = "";
      $("retour").className = "ok";
      $("retour").textContent = "Jeton valide : accès chiffré ci-dessous.";
    } catch (e) {
      $("retour").className = "erreur";
      $("retour").textContent = e.message;
    }
  }

  function telecharger() {
    const lien = document.createElement("a");
    lien.href = URL.createObjectURL(new Blob([$("acces").value + "\n"], { type: "application/json" }));
    lien.download = "acces.json";
    lien.click();
    setTimeout(() => URL.revokeObjectURL(lien.href), 1000);
  }

  $("preparer").addEventListener("click", preparer);
  $("telecharger").addEventListener("click", telecharger);
})();
