/* Calcul de la proposition dans un fil à part : la page reste réactive pendant la recherche locale. */
/* global importScripts, Moteur */
importScripts("moteur.js?v=7ce298c1c4");

self.onmessage = (e) => {
  const { communes, minutes, regles, params } = e.data;
  try {
    const modele = Moteur.construireModele(communes, { minutes }, regles, params);
    const proposition = Moteur.proposerSessions(modele);
    self.postMessage({ sessions: proposition.sessions, recherche: proposition.recherche });
  } catch (erreur) {
    self.postMessage({ erreur: erreur.message });
  }
};
