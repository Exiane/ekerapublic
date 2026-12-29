import assert from "node:assert/strict";
import { readUltra } from "../phase0/read_ultra.mjs";
const row = ["API credit (Ultra)", "12,34 $US sur 200,00 $US", "Agent SDK, API, Playground", "8 juin 2030, 09:00 UTC+2", "8 mai 2030"];
function fake(cells) {
  const ui = {getByRole: () => ui, allTextContents: async () => cells};
  return {url: async () => "https://platform.claude.com/spending/billing", playwright: ui};
}
assert.deepEqual(await readUltra(fake(row)), {remaining_usd_cents:1234, expires_utc:"2030-06-08T07:00:00.000Z", enabled:false});
for (const cells of [[], row.concat(row), ["Autre", ...row.slice(1)],
  [row[0], "201,00 $US sur 200,00 $US", ...row.slice(2)],
  [row[0], "10,00 € sur 200,00 €", ...row.slice(2)],
  [...row.slice(0,3), "31 juin 2030, 09:00 UTC+2", row[4]]])
  await assert.rejects(readUltra(fake(cells)));
import { collectUltra } from "../phase0/read_ultra.mjs";
const report = await collectUltra(fake(row));
assert.equal(JSON.parse(report).remaining_usd_cents, 1234);
if (process.argv.includes("--fixture")) console.log(JSON.stringify({...JSON.parse(report), observed:Date.parse("2030-06-08T06:00:00Z")/1000}));
