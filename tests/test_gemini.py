"""Gemini dans le harnais : étape à blanc, faux fournisseur, aucun réseau."""
import json
import os
import subprocess
import sys
import unittest
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

import yaml

from phase0 import ci
from phase0.adapters import gemini, identifier
from phase0.budget_guard import Blocked, MODELS, ROOT, empty, limits, probe, reserve, settle
from phase0.report import PROBE, validate_observation
from tests import test_runner

# Pas de nom de classe au niveau du module : unittest rejouerait ses essais ici.
TODAY = test_runner.TODAY


class GeminiTests(unittest.TestCase):
    # Réutilise les outils de RunnerTests sans rejouer ses essais.
    init, container, invoke, counts, interrupt = (
        test_runner.RunnerTests.init, test_runner.RunnerTests.container, test_runner.RunnerTests.invoke, test_runner.RunnerTests.counts, test_runner.RunnerTests.interrupt)

    def setUp(self):
        test_runner.RunnerTests.setUp(self)
        self.enterContext(patch.dict(os.environ, {"GEMINI_API_KEY": "FAUSSE-CLE-TEST"}))
        self.init(agent="gemini")

    def test_plan_complet(self):
        for number in range(1, 8):
            self.init("normal", number, "gemini")
            result = self.invoke()
            if number == 7:
                self.assertEqual(result.ticket, "batches/test")
                result = self.invoke(ticket=result.ticket)
            self.assertEqual((result.code, result.obs["correct"], result.obs["format"]), (0, "JUSTE", "PASS_STRICT"))
            self.assertEqual((result.obs["tokens_out"], result.obs["tokens_reasoning"]), (40, 3))
            self.assertEqual(result.obs["variant"], "BATCH" if number == 7 else "SYNCHRONE")
            validate_observation(result.obs, self.store.book["entries"][-1])
            self.counts(1, int(number == 7))

    def test_deux_formes_de_lot(self):
        self.init("guide", 7, "gemini")
        self.assertEqual(self.invoke(ticket=self.invoke().ticket).code, 0)

    def test_arrets(self):
        for mode, code in (("tier", 25), ("missing", 25), ("hidden", 25), ("tool", 25), ("model", 25),
                           ("denied", 2), ("redirect", 1), ("lost", 1), ("invalid", 1), ("cut", 1)):
            self.init(mode, 2, "gemini")
            result = self.invoke()
            self.assertEqual((result.code, result.halt), (code, code in (2, 25)), mode)
            self.assertNotIn("FAUSSE-CLE", repr(result))
            self.counts(1)

    def test_interrupteur_et_annulation(self):
        self.store.switch = b"STOP"
        self.assertEqual(self.invoke().code, 20)
        self.counts(0)
        # Réponse vide à l'annulation : demandée, jamais déclarée confirmée.
        self.interrupt(20, "slow", False, "gemini")
        self.interrupt(22, "slow", False, "gemini")

    def test_resultat_incertain_arrete(self):
        """Annulation jamais confirmée, identifiant perdu : Gemini s'arrête, les autres IA continuent."""
        for mode in ("pending", "lost", "no_id", "bad_id"):
            self.init(mode, 7, "gemini")
            result = self.invoke()
            if mode == "pending":
                result = self.invoke(ticket=result.ticket)
            self.assertTrue(result.halt, mode)
            settle(self.store.book, self.wid, halt=result.halt)
            with self.assertRaises(Blocked) as exc:
                reserve(self.store.book, str(uuid4()), "gemini", 200, today=TODAY, extra=1)
            self.assertEqual(exc.exception.code, 21)
            reserve(self.store.book, str(uuid4()), "claude", 200, today=TODAY)

    def test_lot_termine_jamais_annule(self):
        for mode in ("invalid", "cut", "tier", "hidden", "model"):
            self.init(mode, 7, "gemini")
            result = self.invoke(ticket=self.invoke().ticket)
            self.assertNotEqual(result.code, 0)
            self.counts(1, 1, 0)

    def test_trois_lectures(self):
        self.init("pending", 7, "gemini")
        self.assertEqual(self.invoke(ticket=self.invoke().ticket).code, 22)
        self.counts(1, 3, 1)

    def test_chemins_et_tarif_du_lot(self):
        """Chemins officiels ; le lot est borné par son propre tarif."""
        taux = {"standard": dict(input=Decimal(3), output=Decimal(15)),
                "batch": dict(input=Decimal(3), output=Decimal(30))}
        for number, limite in ((2, 4000), (7, 3587)):
            self.init("slow" if number == 7 else "normal", number, "gemini")
            envoyer = self.fake.request

            def noter(method, path, headers, body, envoyer=envoyer, limite=limite):
                # Le fils écrit dans un fichier : la mémoire n'est pas partagée.
                with (self.dir / "vus").open("a") as out:
                    print(method, path, f'"maxOutputTokens":{limite}' in (body or b"").decode(), file=out)
                return envoyer(method, path, headers, body)

            self.fake.request = noter
            with patch("phase0.probe_runner.prices", return_value=taux):
                result = self.invoke()
                if number == 7:
                    self.invoke(ticket=result.ticket, timeout=0.25, interval=0.02)
            vus = (self.dir / "vus").read_text().splitlines()
            modele = "POST /v1beta/models/gemini-4-neon:"
            self.assertEqual(vus, [modele + "generateContent True"] if number == 2 else [
                modele + "batchGenerateContent True", "GET /v1beta/batches/test False",
                "POST /v1beta/batches/test:cancel False"])

    def test_lot_etranger_et_coupe(self):
        etat = {"name": "batches/autre", "done": True, "response": {}}
        with self.assertRaises(ValueError):
            gemini.read(lambda path: etat, "batches/test", 1)
        self.init("cut", 2, "gemini")
        self.assertEqual(self.invoke().obs["state"], "INCOMPLET")

    def test_identifiant(self):
        for value in ("resp_x", "batches/", "batches/../models", "batches/a?b", "batches/a/b", None):
            with self.assertRaises(Blocked):
                identifier(value, gemini)

    def test_requete(self):
        for background in (False, True):
            data = gemini.payload(MODELS["gemini"], probe("P0-HIGH"), PROBE.schema, "high", 4000, background)
            self.assertNotIn("tools", json.dumps(data))
            if background:
                item, = data["batch"]["inputConfig"]["requests"]["requests"]
                data = item["request"]
            else:
                self.assertEqual(data["serviceTier"], "standard")
            self.assertIs(data["store"], False)
            self.assertEqual(data["generationConfig"]["thinkingConfig"], {"thinkingLevel": "HIGH"})
            self.assertEqual(data["generationConfig"]["maxOutputTokens"], 4000)

    def test_plafonds_communs_inchanges(self):
        """Gemini consomme les plafonds communs : il ne les élargit pas."""
        book = empty()
        for n in range(20):
            agent = ("gemini", "claude")[n // 10]
            wid = str(uuid4())
            reserve(book, wid, agent, 10, n % 10 == 6, today=TODAY, extra=1)
            settle(book, wid, 15)
        limits(book)
        with self.assertRaises(Blocked) as exc:
            reserve(book, str(uuid4()), "chatgpt", 10, today=TODAY)
        self.assertEqual(exc.exception.code, 21)

    def test_aucun_appel_reel(self):
        """Ni groupe CircleCI, ni Context, ni passage par la ligne de commande, même activée."""
        text = (ROOT.parent / ".circleci/config.yml").read_text()
        self.assertNotIn("gemini", json.dumps(yaml.safe_load(text)))
        result = subprocess.run([sys.executable, "-B", "-m", "phase0.ci", "appeler", "gemini", "ordinaire"],
                                capture_output=True)
        self.assertEqual((result.returncode, result.stdout + result.stderr), (20, b""))
        with (patch.object(ci, "C11_VERIFIED", True),
              patch.object(ci, "COMPLIANCE", {"gemini": ("https://example.invalid", "2026-12-16")}),
              patch.object(sys, "argv", ["ci", "appeler", "gemini", "ordinaire"]),
              patch.object(ci, "execute", side_effect=AssertionError)):
            self.assertEqual(ci.main(), 20)

    def _repondre(self, payload, number=1):
        self.init("normal", number, "gemini")
        if number != 7:
            self.fake.request = lambda m, p, h, b: (200, json.dumps(payload).encode(), True)
            return self.invoke()
        base = self.fake.request

        def handler(method, path, headers, body):
            if method == "GET":
                self.fake.record("read")
                return 200, json.dumps({
                    "name": "batches/test",
                    "done": True,
                    "response": {"inlinedResponses": [{"metadata": {"key": "probe"}, "response": payload}]},
                }).encode(), True
            return base(method, path, headers, body)

        self.fake.request = handler
        return self.invoke(ticket=self.invoke().ticket)

    def test_candidats_vides_ou_absents_conservent_jetons_et_cout(self):
        usage = {"promptTokenCount": 200, "thoughtsTokenCount": 15,
                 "totalTokenCount": 215, "serviceTier": "standard"}
        valide = {"text": json.dumps({"probe_id": "P0-LOW", "status": "ok", "answer": 50, "note": "somme"})}
        cas = [
            ("vide", {"candidates": [], "promptFeedback": {"blockReason": "SAFETY"}}),
            ("absent", {"promptFeedback": {"blockReason": "PROHIBITED_CONTENT"}}),
            ("null", {"candidates": None}),
            ("contenu_null", {"candidates": [{"finishReason": "SAFETY", "content": None}]}),
            ("parties_null", {"candidates": [{"finishReason": "STOP", "content": {"parts": None}}]}),
            ("plusieurs", {"candidates": [
                {"finishReason": "STOP", "content": {"parts": [valide]}},
                {"finishReason": "STOP", "content": {"parts": [valide]}},
            ]}),
        ]
        for label, extra in cas:
            with self.subTest(cas=label):
                out = self._repondre({"modelVersion": "gemini-4-neon", "usageMetadata": usage, **extra})
                self.assertEqual((out.code, out.halt), (1, False))
                self.assertEqual(out.obs["model_served"], "gemini-4-neon")
                self.assertEqual((out.obs["tokens_in"], out.obs["tokens_out"], out.obs["tokens_reasoning"]),
                                 (200, 15, 15))
                self.assertEqual(out.obs["estimated_eur"], 0.01)
                self.assertEqual((out.obs["format"], out.obs["correct"], out.obs["state"]),
                                 ("FAIL", "NON_APPLICABLE", "ECHEC"))
                validate_observation(out.obs, self.store.book["entries"][-1])

        out_cut = self._repondre({"modelVersion": "gemini-4-neon", "usageMetadata": usage,
                                  "candidates": [{"finishReason": "MAX_TOKENS", "content": None}]})
        self.assertEqual((out_cut.code, out_cut.halt), (1, False))
        self.assertEqual((out_cut.obs["tokens_in"], out_cut.obs["tokens_out"], out_cut.obs["estimated_eur"]),
                         (200, 15, 0.01))
        self.assertEqual((out_cut.obs["format"], out_cut.obs["state"]), ("INCOMPLET", "INCOMPLET"))

        lot_usage = dict(usage, serviceTier="batch")
        out_lot = self._repondre({"modelVersion": "gemini-4-neon", "usageMetadata": lot_usage, "candidates": []}, 7)
        self.assertEqual((out_lot.code, out_lot.halt), (1, False))
        self.assertEqual((out_lot.obs["tokens_in"], out_lot.obs["tokens_out"], out_lot.obs["estimated_eur"]),
                         (200, 15, 0.01))
        self.assertEqual(out_lot.obs["format"], "FAIL")
        self.counts(1, 1, 0)

    def test_compteurs_tokens_negatifs_refuses(self):
        valide = [{"finishReason": "STOP", "content": {"parts": [{"text": json.dumps({
            "probe_id": "P0-LOW", "status": "ok", "answer": 50, "note": "somme"})}]}}]
        cas = [
            {"promptTokenCount": 200, "thoughtsTokenCount": 50, "candidatesTokenCount": -10,
             "totalTokenCount": 240, "serviceTier": "standard"},
            {"promptTokenCount": 200, "thoughtsTokenCount": -10, "candidatesTokenCount": 50,
             "totalTokenCount": 240, "serviceTier": "standard"},
            {"promptTokenCount": -10, "thoughtsTokenCount": 50, "candidatesTokenCount": 200,
             "totalTokenCount": 240, "serviceTier": "standard"},
            {"promptTokenCount": 200, "thoughtsTokenCount": 0, "candidatesTokenCount": 0,
             "totalTokenCount": 200, "cachedContentTokenCount": -1, "serviceTier": "standard"},
            {"promptTokenCount": 200, "thoughtsTokenCount": 0, "candidatesTokenCount": 0,
             "totalTokenCount": 200, "toolUsePromptTokenCount": -1, "serviceTier": "standard"},
            {"promptTokenCount": 200, "thoughtsTokenCount": 0, "candidatesTokenCount": 0,
             "totalTokenCount": 200, "toolUsePromptTokenCount": False, "serviceTier": "standard"},
        ]
        for usage in cas:
            with self.subTest(usage=usage):
                out = self._repondre({"modelVersion": "gemini-4-neon", "usageMetadata": usage, "candidates": valide})
                self.assertEqual((out.code, out.halt), (25, True))

    def test_cache_superieur_a_l_entree_refuse(self):
        """La partie en cache est comprise dans l'entrée : au-delà, la mesure est incohérente."""
        valide = [{"finishReason": "STOP", "content": {"parts": [{"text": json.dumps({
            "probe_id": "P0-LOW", "status": "ok", "answer": 50, "note": "somme"})}]}}]
        usage = {"promptTokenCount": 200, "candidatesTokenCount": 37, "thoughtsTokenCount": 3, "totalTokenCount": 240}
        for number, tier in ((1, "standard"), (7, "batch")):
            for cache, attendu in ((None, (0, False)), (0, (0, False)), (200, (0, False)), (201, (25, True))):
                with self.subTest(tier=tier, cache=cache):
                    extra = {} if cache is None else {"cachedContentTokenCount": cache}
                    out = self._repondre({"modelVersion": "gemini-4-neon", "candidates": valide,
                                          "usageMetadata": {**usage, **extra, "serviceTier": tier}}, number)
                    self.assertEqual((out.code, out.halt), attendu)

    def test_parties_non_demandees_refusees(self):
        usage = {"promptTokenCount": 200, "candidatesTokenCount": 37, "thoughtsTokenCount": 3,
                 "totalTokenCount": 240, "serviceTier": "standard"}
        texte_ok = {"text": json.dumps({"probe_id": "P0-LOW", "status": "ok", "answer": 50, "note": "somme"})}
        cas = [
            ("functionCall", [{"finishReason": "STOP", "content": {"parts": [
                {"functionCall": {"name": "search", "args": {"q": "test"}}}, texte_ok]}}]),
            ("executableCode", [{"finishReason": "STOP", "content": {"parts": [
                {"executableCode": {"language": "PYTHON", "code": "print(50)"}}, texte_ok]}}]),
            ("codeExecutionResult", [{"finishReason": "STOP", "content": {"parts": [
                {"codeExecutionResult": {"outcome": "OUTCOME_OK", "output": "50"}}, texte_ok]}}]),
            ("inlineData", [{"finishReason": "STOP", "content": {"parts": [
                {"inlineData": {"mimeType": "text/plain", "data": "e30="}}, texte_ok]}}]),
            ("fileData", [{"finishReason": "STOP", "content": {"parts": [
                {"fileData": {"mimeType": "text/plain", "fileUri": "https://example.invalid/a"}}, texte_ok]}}]),
            ("texte_plus_appel", [{"finishReason": "STOP", "content": {"parts": [
                {**texte_ok, "functionCall": {"name": "search"}}]}}]),
            ("groundingMetadata", [{"finishReason": "STOP", "content": {"parts": [texte_ok]},
                                    "groundingMetadata": {"webSearchQueries": ["test"]}}]),
            ("groundingMetadata_vide", [{"finishReason": "STOP", "content": {"parts": [texte_ok]},
                                         "groundingMetadata": {}}]),
            ("urlContextMetadata", [{"finishReason": "STOP", "content": {"parts": [texte_ok]},
                                     "urlContextMetadata": {"urlMetadata": []}}]),
            ("malformed_function_call", [{"finishReason": "MALFORMED_FUNCTION_CALL"}]),
        ]
        for label, candidates in cas:
            with self.subTest(cas=label):
                out = self._repondre({"modelVersion": "gemini-4-neon", "usageMetadata": usage,
                                      "candidates": candidates})
                self.assertEqual((out.code, out.halt), (25, True))

        out_lot = self._repondre({"modelVersion": "gemini-4-neon",
                                  "usageMetadata": dict(usage, serviceTier="batch"),
                                  "candidates": cas[0][1]}, 7)
        self.assertEqual((out_lot.code, out_lot.halt), (25, True))
        self.counts(1, 1, 0)

        out_sig = self._repondre({
            "modelVersion": "gemini-4-neon",
            "usageMetadata": usage,
            "candidates": [{"finishReason": "STOP", "content": {"parts": [
                {"text": "résumé", "thought": True, "thoughtSignature": "sig-ok"},
                texte_ok,
            ]}}],
        })
        self.assertEqual(out_sig.code, 0)

    def test_reserve_asynchrone_controle_tarif_batch(self):
        taux = {
            "standard": dict(input=Decimal(3), output=Decimal(15)),
            "batch": dict(input=Decimal(3), output=Decimal(200)),
        }
        for agent in ("gemini", "claude"):
            with self.subTest(agent=agent):
                book = empty()
                with patch("phase0.budget_guard.prices", return_value=taux):
                    for _ in range(6):
                        wid = str(uuid4())
                        reserve(book, wid, agent, 100, today=TODAY)
                        settle(book, wid, 1)
                    with self.assertRaises(Blocked) as exc:
                        reserve(book, str(uuid4()), agent, 100, asynchronous=True, today=TODAY)
                self.assertEqual(exc.exception.code, 21)
                self.assertEqual(len(book["entries"]), 6)

        book_gpt = empty()
        with patch("phase0.budget_guard.prices", return_value=taux):
            for _ in range(6):
                wid = str(uuid4())
                reserve(book_gpt, wid, "chatgpt", 100, today=TODAY)
                settle(book_gpt, wid, 1)
            reserve(book_gpt, str(uuid4()), "chatgpt", 100, asynchronous=True, today=TODAY)
        self.assertEqual(len(book_gpt["entries"]), 7)


if __name__ == "__main__":
    unittest.main()
