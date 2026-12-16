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


if __name__ == "__main__":
    unittest.main()
