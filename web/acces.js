/* Préparation de l'accès au calcul en ligne (D-043) : vérifie le jeton puis le chiffre. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const C = window.CalculEnLigne;

  async function verifier(jeton, depot) {
    const r = await fetch(`https://api.github.com/repos/${depot}`, {
      headers: { Authorization: `Bearer ${jeton}`, Accept: "application/vnd.github+json" },
    });
    if (r.status === 401) throw new Error("Jeton refusé par GitHub (expiré, mal copié ou supprimé).");
    if (r.status === 404) throw new Error("Ce jeton n'ouvre pas ce dépôt : vérifiez « Only select repositories ».");
    if (!r.ok) throw new Error(`GitHub a répondu ${r.status}.`);
    const infos = await r.json();
    if (!infos.private) throw new Error("Le dépôt des calculs doit être privé.");
  }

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
