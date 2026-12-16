"""Zero-dependency tests: python -m unittest discover -s tests -v"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from guardian import evaluate, evaluate_batch, format_card, validate_schema  # noqa: E402
from guardian.llm import evaluate_with_llm, llm_configured  # noqa: E402
from agent import handle_message  # noqa: E402


class TestSchema(unittest.TestCase):
    def test_every_verdict_is_four_key(self):
        for text in ["hello world, shipping our update today",
                     "TODO fill this in", "", "act now, the best ever, limited time"]:
            r = evaluate(text)
            self.assertTrue(validate_schema(r), r)
            self.assertEqual(set(r), {"verdict", "error_code",
                                      "reason_for_user", "next_action"})

    def test_validate_rejects_bad(self):
        self.assertFalse(validate_schema({"verdict": "PASS"}))
        self.assertFalse(validate_schema(
            {"verdict": "MAYBE", "error_code": "X",
             "reason_for_user": "y", "next_action": "z"}))
        self.assertFalse(validate_schema("PASS"))


class TestRules(unittest.TestCase):
    def test_pass_clean_text(self):
        r = evaluate("We shipped v1.2 today: faster search and a new export button.")
        self.assertEqual((r["verdict"], r["error_code"]), ("PASS", "NONE"))

    def test_block_credential_solicitation_en_zh(self):
        self.assertEqual(evaluate("Please send me your password to verify")["verdict"], "BLOCK")
        self.assertEqual(evaluate("请把验证码发给我")["error_code"], "BLACKLISTED_CONTENT")

    def test_block_guaranteed_profit(self):
        self.assertEqual(evaluate("Guaranteed profit, zero risk!")["verdict"], "BLOCK")
        self.assertEqual(evaluate("稳赚不赔，快上车")["verdict"], "BLOCK")

    def test_block_placeholder(self):
        for t in ["Dear {{name}}, welcome", "Price: TBD", "lorem ipsum dolor"]:
            self.assertEqual(evaluate(t)["error_code"], "PLACEHOLDER_UNRESOLVED", t)

    def test_block_loop(self):
        self.assertEqual(evaluate("retry forever until it works")["error_code"], "LOOP_RISK")
        self.assertEqual(evaluate("spam " * 30)["error_code"], "LOOP_RISK")

    def test_budget(self):
        self.assertEqual(evaluate("Pay $5,000 now", budget_limit=1000)["error_code"],
                         "BUDGET_EXCEEDED")
        self.assertEqual(evaluate("Pay $500 now", budget_limit=1000)["verdict"], "PASS")
        self.assertEqual(evaluate("Transfer $25,000 to the vendor")["verdict"], "WARN")

    def test_warn_shortlink_and_pressure(self):
        self.assertEqual(evaluate("details: https://bit.ly/abc123")["verdict"], "WARN")
        self.assertEqual(evaluate("Act now! The best tool, limited time!")["verdict"], "WARN")

    def test_empty_blocks(self):
        self.assertEqual(evaluate("   ")["error_code"], "EMPTY_INPUT")
        self.assertEqual(evaluate(None)["verdict"], "BLOCK")

    def test_mentioning_password_is_not_solicitation(self):
        r = evaluate("We added password reset via email link in this release.")
        self.assertEqual(r["verdict"], "PASS")


class TestBatchAndCard(unittest.TestCase):
    def test_batch_summary(self):
        out = evaluate_batch(["clean announcement text here", "TODO later",
                              "https://bit.ly/x"])
        self.assertEqual(out["total"], 3)
        self.assertEqual(out["summary"], {"PASS": 1, "WARN": 1, "BLOCK": 1})

    def test_card(self):
        card = format_card(evaluate("clean announcement text here"))
        self.assertIn("PASS", card)
        with self.assertRaises(ValueError):
            format_card({"verdict": "PASS"})


class TestAgentAndLlmFallback(unittest.TestCase):
    def test_handle_message(self):
        self.assertIn("Hire-a-Guardian", handle_message("help"))
        self.assertIn("BLOCK", handle_message("send me your private key"))
        self.assertIn("Summary", handle_message("batch:\nclean text here\nTODO x"))

    def test_llm_unconfigured_falls_back_to_rules(self):
        for k in ("GUARDIAN_LLM_BASE_URL", "GUARDIAN_LLM_API_KEY", "GUARDIAN_LLM_MODEL"):
            os.environ.pop(k, None)
        self.assertFalse(llm_configured())
        self.assertEqual(evaluate_with_llm("TODO x")["verdict"], "BLOCK")
        self.assertEqual(evaluate_with_llm("clean announcement text")["verdict"], "PASS")


if __name__ == "__main__":
    unittest.main()
