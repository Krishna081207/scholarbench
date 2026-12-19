import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import httpx
from fastapi.testclient import TestClient

from rag_eval.__main__ import REFUSAL, build_graph, evaluate_cases, run_agent, stream_agent
from rag_eval.api import app
from rag_eval.workspaces import owner


class PairedEvaluationTests(unittest.TestCase):
    def test_rust_stream_handles_split_utf8_and_rejects_truncated_generation(self):
        class Chunks(httpx.SyncByteStream):
            def __iter__(self):
                yield b'{"hits":[]}\n{"message":{"content":"\xce'
                yield b'\xb2"},"done":false}\n'

        def respond(request):
            self.assertEqual(request.headers["X-Scholar-Workspace"], "first")
            return httpx.Response(200, stream=Chunks(), headers={"content-type": "application/x-ndjson"})

        marker = owner.set("first")
        self.addCleanup(owner.reset, marker)
        with httpx.Client(transport=httpx.MockTransport(respond)) as client, patch(
            "rag_eval.__main__.rust_client", return_value=client
        ):
            events = stream_agent("rust", "Question?")
            self.assertEqual(next(events), {"hits": []})
            self.assertEqual(next(events), {"token": "β"})
            with self.assertRaisesRegex(ValueError, "Incomplete"):
                next(events)

    def test_langgraph_requires_model_completion_after_tokens(self):
        build_graph.cache_clear()
        self.addCleanup(build_graph.cache_clear)
        hits = [{"source": "paper", "text": "Sample"}]
        with patch("rag_eval.__main__.ChatOllama") as model, patch(
            "rag_eval.__main__.api_post", return_value={"hits": hits}
        ):
            model.return_value.stream.return_value = [Mock(content="First", response_metadata={})]
            events = stream_agent("python", "Question?")
            self.assertEqual(next(events), {"hits": hits})
            self.assertEqual(next(events), {"token": "First"})
            with self.assertRaisesRegex(ValueError, "Incomplete"):
                next(events)

    def test_cached_graph_and_connection_pool_do_not_share_request_state(self):
        seen = []

        def respond(request):
            seen.append((request.headers.get("X-Scholar-Workspace"), request.headers.get("cookie")))
            return httpx.Response(200, headers={"Set-Cookie": "unexpected=value"},
                                  json={"hits": [{"source": "one", "text": "first"}] if len(seen) == 1 else []})

        build_graph.cache_clear()
        self.addCleanup(build_graph.cache_clear)
        with httpx.Client(transport=httpx.MockTransport(respond)) as client, patch(
            "rag_eval.__main__.rust_client", return_value=client
        ), patch("rag_eval.__main__.ChatOllama") as model:
            model.return_value.invoke.return_value = Mock(content="first [1]")
            for workspace, expected in [("one", "first [1]"), ("two", REFUSAL), (None, REFUSAL)]:
                token = owner.set(workspace)
                try:
                    self.assertEqual(run_agent("python", "Question?")["answer"], expected)
                finally:
                    owner.reset(token)
            model.assert_called_once()
            model.return_value.invoke.assert_called_once()
        self.assertEqual(seen, [("one", None), ("two", None), (None, None)])

    def test_pair_timings_and_non_answers(self):
        cases = [
            {"question": "Difference?", "expected_answer_terms": ["8", "1"],
             "expected_evidence": [{"source": "trial", "page": 2}]},
            {"question": "Age?", "should_refuse": True},
            {"question": "Score?", "expected_answer_terms": ["84"]},
        ]
        hits = [{"source": "trial", "page": 2}]
        replies = ["[1]", "84 [1]", REFUSAL, "Age is 60. " + REFUSAL, "84 [1]", "84 [1]"]
        with patch("rag_eval.__main__.build_graph"), patch(
            "rag_eval.__main__.run_agent", side_effect=[{"answer": a, "hits": hits} for a in replies]
        ), patch("rag_eval.__main__.time.perf_counter", side_effect=[0, 1, 1, 3, 3, 4, 4, 8, 8, 11, 11, 14]):
            report = evaluate_cases(cases)
        self.assertEqual(report["comparison"], {
            "identical_answers": 1, "python_faster": 1, "rust_faster": 1, "ties": 1,
        })
        python, rust = report["agents"]["python"], report["agents"]["rust"]
        self.assertEqual(python["median_latency_ms"], 3000)
        self.assertEqual(rust["median_latency_ms"], 2000)
        self.assertEqual([row["ran_first"] for row in python["results"]], [True, False, True])
        self.assertEqual(python["results"][0]["answer_words"], 0)
        self.assertFalse(python["results"][0]["evidence_citation_pass"])
        self.assertEqual(rust["results"][0]["missing_answer_terms"], ["8", "1"])
        self.assertEqual(python["refusal_pass_rate"], 0)
        self.assertEqual(rust["refusal_pass_rate"], 1)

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

    def test_evaluation_endpoint_checks_page_rank_and_cited_passage(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        env = patch.dict("os.environ", {"SCHOLARBENCH_DB": str(Path(temporary.name) / "test.sqlite3")})
        env.start()
        self.addCleanup(env.stop)
        cases = [{
            "question": "Which metrics appear in Table 3?",
            "sources": ["paper", "other"],
            "expected_sources": ["paper"],
            "expected_evidence": [{"source": "paper", "page": 9}],
        }]
        hits = [
            {"source": "paper", "page": 7},
            {"source": "other", "page": 9},
            {"source": "paper", "page": 9},
        ]
        graph = object()
        python = {"answer": "BLEU and perplexity [3]", "hits": hits}
        for answer, rust_hits, evidence_hit in (
            ("BLEU and perplexity [1] [2]", hits, True),
            ("BLEU and perplexity [3] [4]", hits, True),
            ("BLEU and perplexity [2]", hits[:2], False),
        ):
            with self.subTest(answer=answer), patch(
                "rag_eval.__main__.build_graph", return_value=graph
            ), patch("rag_eval.__main__.run_agent", side_effect=[
                python, {"answer": answer, "hits": rust_hits},
            ]) as run:
                response = TestClient(app).post("/evaluate", json={"cases": cases})
                for call in run.call_args_list:
                    self.assertEqual(call.kwargs, {"sources": ["paper", "other"]})

            self.assertEqual(response.status_code, 200)
            agents = response.json()["agents"]
            self.assertEqual(agents["python"]["results"][0]["evidence_rank"], 3)
            self.assertEqual(agents["python"]["evidence_citation_pass_rate"], 1.0)
            self.assertEqual(agents["rust"]["retrieval_hit_rate"], 1.0)
            self.assertEqual(agents["rust"]["evidence_hit_rate"], float(evidence_hit))
            self.assertEqual(agents["rust"]["evidence_citation_pass_rate"], 0.0)


if __name__ == "__main__":
    unittest.main()
