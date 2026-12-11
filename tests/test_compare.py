import unittest
from unittest.mock import patch

from rag_eval.__main__ import evaluate_cases


class PairedEvaluationTests(unittest.TestCase):
    def test_both_agents_receive_each_case_and_metrics_are_separate(self):
        cases = [
            {"question": "Retention?", "expected_sources": ["policy/logging"], "expected_answer_terms": ["30 days"]},
            {"question": "Unknown?", "should_refuse": True},
        ]
        calls = []

        def fake_run(agent, question, graph):
            calls.append((agent, question))
            if question == "Unknown?":
                return {"answer": "I don't know based on the provided documents.", "hits": []}
            answer = "30 days" if agent == "python" else "31 days"
            return {"answer": answer, "hits": [{"source": "policy/logging"}]}

        with patch("rag_eval.__main__.build_graph", return_value=object()), patch(
            "rag_eval.__main__.run_agent", side_effect=fake_run
        ):
            report = evaluate_cases(cases)

        self.assertEqual(calls, [
            ("python", "Retention?"), ("rust", "Retention?"),
            ("rust", "Unknown?"), ("python", "Unknown?"),
        ])
        self.assertEqual(report["cases"], 2)
        self.assertEqual(report["agents"]["python"]["answer_terms_pass_rate"], 1.0)
        self.assertEqual(report["agents"]["rust"]["answer_terms_pass_rate"], 0.0)
        self.assertEqual(report["agents"]["python"]["retrieval_hit_rate"], 1.0)
        self.assertEqual(report["agents"]["rust"]["refusal_pass_rate"], 1.0)


if __name__ == "__main__":
    unittest.main()
