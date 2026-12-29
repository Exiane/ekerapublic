// Lecture de la table visible uniquement. Aucun accès aux clés ni appel API.
async function readUltra(tab) {
  const page = "https://platform.claude.com/spending/billing";
  if (await tab.url() !== page) throw Error("Page inattendue");
  const cells = await tab.playwright.getByRole("table", {
    name: "Crédits promotionnels", exact: true
  }).getByRole("cell").allTextContents({timeoutMs: 3000});
  if (await tab.url() !== page || cells.length !== 5 ||
      cells[0] !== "API credit (Ultra)" || !cells[2].split(", ").includes("API"))
    throw Error("Attribution ambiguë");
  const match = /^(0|[1-9][0-9]{0,2}),([0-9]{2}) \$US sur 200,00 \$US$/
    .exec(cells[1].replace(/[\u00a0\u202f]/g, " "));
  if (!match) throw Error("Devise ou attribution inconnue");
  const cents = Number(match[1]) * 100 + Number(match[2]);
  if (cents > 20000) throw Error("Solde incohérent");
  const date = /^([1-9]|[12][0-9]|3[01]) ([a-zéû.]+) ([0-9]{4}), ([01][0-9]|2[0-3]):([0-5][0-9]) UTC\+([12])$/.exec(cells[3]);
  if (!date) throw Error("Expiration inconnue");
  const month = "janv. févr. mars avr. mai juin juil. août sept. oct. nov. déc.".split(" ").indexOf(date[2]);
  const local = new Date(Date.UTC(+date[3], month, +date[1], +date[4], +date[5]));
  if (month < 0 || local.getUTCMonth() !== month) throw Error("Date incorrecte");
  const expiry = new Date(local.getTime() - Number(date[6]) * 3600000);
  // Affichage seul. Ni le cycle complet ni le contrôle du hors-forfait ne sont attestés.
  return {remaining_usd_cents: cents, expires_utc: expiry.toISOString(), enabled: false};
}

export { readUltra };

// Transmettre en mémoire au contrôleur Python. Pas de stockage de page.
export async function collectUltra(tab) {
  const observed = Math.floor(Date.now()/1000);
  const grant = await readUltra(tab);
  return JSON.stringify({...grant, observed});
}
