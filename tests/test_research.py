import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from rag_eval.api import app
from rag_eval import open_papers
from fastapi import HTTPException
from time import monotonic


def make_pdf(*passages: str) -> bytes:
    writer = PdfWriter()
    for passage in passages:
        page = writer.add_blank_page(width=400, height=400)
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({
                NameObject("/F1"): DictionaryObject({
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                }),
            }),
        })
        content = DecodedStreamObject()
        content.set_data(f"BT /F1 14 Tf 25 360 Td ({passage}) Tj ET".encode("ascii"))
        page.replace_contents(content)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


class ResearchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        env = patch.dict("os.environ", {"SCHOLARBENCH_DB": str(Path(temporary.name) / "test.sqlite3")})
        env.start()
        self.addCleanup(env.stop)
        self.client = TestClient(app)
        self.pdf = make_pdf("Page one has context.", "Page two contains the evidence.")

    def upload(self, name="methods.pdf", bookmark=None):
        params = {"filename": name}
        if bookmark:
            params["bookmark"] = bookmark
        return self.client.post("/research/upload", params=params, content=self.pdf)

    def test_pdf_pages_and_download_survive_repeat_upload(self):
        with patch("rag_eval.research.api_post", return_value={"chunks": 2}) as index:
            original = self.upload().json()
            repeat = self.upload("another-name.pdf").json()
        self.assertEqual(original, repeat)
        self.assertEqual(original["page_count"], 2)
        self.assertEqual(index.call_count, 2)
        source = original["source"]
        index.assert_called_with("/documents", {
            "source": source, "pages": ["Page one has context.", "Page two contains the evidence."],
        })
        page = self.client.get("/research/page", params={"source": source, "page": 2})
        self.assertEqual(page.json(), {"page": 2, "text": "Page two contains the evidence."})
        self.assertEqual(self.client.get("/research/pdf", params={"source": source}).content, self.pdf)
        self.assertEqual(self.client.get("/research/library").json(), [original])

    def test_invalid_pdf_and_failed_index_do_not_show_ready_papers(self):
        data = self.pdf
        self.pdf = b"not a pdf"
        self.assertEqual(self.upload().status_code, 422)
        self.pdf = make_pdf("")
        self.assertIn("No selectable text", self.upload().json()["detail"])
        self.pdf = data
        with patch("rag_eval.research.api_post", side_effect=httpx.ConnectError("offline")):
            self.assertEqual(self.upload().status_code, 502)
        self.assertEqual(self.client.get("/research/library").json(), [])

    def test_web_import_is_idempotent_and_keeps_source(self):
        record = self.client.post("/research/bookmark", json={
            "doi": "10.1234/Test", "title": "Saved citation",
        }).json()
        params = {"bookmark": record["id"]}
        url = "https://arxiv.org/pdf/1706.03762"
        with patch("rag_eval.research.find_pdf", return_value=(self.pdf, url)) as resolve, \
                patch("rag_eval.research.api_post", return_value={"chunks": 2}) as index:
            result = self.client.post("/research/import", params=params).json()
            repeat = self.client.post("/research/import", params=params).json()
        resolve.assert_called_once_with("10.1234/test")
        index.assert_called_once_with("/documents", {
            "source": result["source"], "pages": ["Page one has context.", "Page two contains the evidence."],
        })
        self.assertEqual(result["pdf_url"], url)
        self.assertEqual(result["page_count"], 2)
        self.assertEqual(repeat, result)
        self.assertEqual(self.client.get("/research/library").json(), [result])

    def test_unavailable_import_keeps_citation_unindexed(self):
        record = self.client.post("/research/bookmark", json={
            "doi": "10.1234/closed", "title": "No PDF",
        }).json()
        with patch("rag_eval.research.find_pdf", side_effect=HTTPException(404, "No open PDF")):
            result = self.client.post("/research/import", params={"bookmark": record["id"]})
        self.assertEqual(result.status_code, 404)
        self.assertEqual(self.client.get("/research/library").json(), [record])

    def test_open_search_filters_and_deduplicates_supported_sources(self):
        item = {"doi": "https://doi.org/10.1234/test", "title": "An open paper",
                "locations": [{"pdf_url": "https://arxiv.org/pdf/1706.03762"}]}
        other = {**item, "doi": "https://doi.org/10.1234/other", "locations": [{"pdf_url": "http://localhost/"}]}
        upstream = httpx.Response(200, request=httpx.Request("GET", open_papers.OPENALEX),
                                  json={"results": [other, item, item]})
        with patch("rag_eval.open_papers.httpx.get", return_value=upstream) as search:
            results = self.client.get("/research/discover", params={
                "query": "paper", "provider": "openalex", "sort": "newest", "from_year": 2020,
            }).json()
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["pdf_url"], item["locations"][0]["pdf_url"])
        self.assertEqual(results[0]["doi"], "10.1234/test")
        self.assertIn("from_publication_date:2020-01-01", search.call_args.kwargs["params"]["filter"])
        self.assertEqual(search.call_args.kwargs["params"]["sort"], "publication_date:desc")

    def test_remote_download_revalidates_redirects_and_checks_bytes(self):
        url = "https://arxiv.org/pdf/1706.03762"
        def respond(request):
            self.assertEqual(str(request.url), url)
            return httpx.Response(302, headers={"Location": "http://127.0.0.1/private"})
        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            for address in (url, "https://arxiv.org@localhost/", "https://arxiv.org.invalid/x", "file:///data"):
                self.assertIsNone(open_papers.download(client, address, monotonic() + 10))
        with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, content=b"<html>"))) as client:
            self.assertIsNone(open_papers.download(client, url, monotonic() + 10))
        with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, content=self.pdf))) as client:
            self.assertEqual(open_papers.download(client, url, monotonic() + 10), (self.pdf, url))
            with patch.object(open_papers, "MAX_PDF_BYTES", 10), self.assertRaises(HTTPException) as error:
                open_papers.download(client, url, monotonic() + 10)
            self.assertEqual(error.exception.status_code, 413)

    def test_bookmark_attachment_and_scoped_search(self):
        bookmark = self.client.post("/research/bookmark", json={
            "doi": "10.1234/Sample", "title": "A methods paper", "year": 2025,
        }).json()
        self.assertEqual(bookmark["doi"], "10.1234/sample")
        self.assertIsNone(bookmark["source"])
        with patch("rag_eval.research.api_post", return_value={"chunks": 2, "hits": []}) as rust:
            attached = self.upload(bookmark=bookmark["id"]).json()
            self.assertEqual(attached["id"], bookmark["id"])
            result = self.client.post("/research/search-library", json={
                "query": "evidence", "sources": [attached["source"]],
            })
            self.assertEqual(result.status_code, 200)
            rust.assert_called_with("/search", {"query": "evidence", "limit": 12, "sources": [attached["source"]]})

    def test_ask_forwards_scope_history_and_grouping_to_selected_runtime(self):
        for agent in ("python", "rust"):
            with self.subTest(agent=agent), patch("rag_eval.api.run_agent", return_value={"answer": "Answer [1]", "hits": []}) as run:
                response = self.client.post("/ask", json={
                    "agent": agent, "question": "Next question?", "sources": ["example"],
                    "history": ["Previous question?"], "group_by_source": True,
                })
                self.assertEqual(response.status_code, 200)
                run.assert_called_once_with(
                    agent, "Next question?", sources=["example"],
                    history=["Previous question?"], group_by_source=True,
                )

    def test_saved_chat_restores_citations_scope_and_follow_up_context(self):
        question = {"question": "What did page two say?", "agent": "rust", "sources": ["example"], "chat_request_id": str(uuid4())}
        evidence = {"answer": "Page two contains the evidence. [1]", "hits": [
            {"source": "example", "page": 2, "text": "Page two contains the evidence.", "chunk_index": 1, "score": 0.9},
        ]}
        with patch("rag_eval.api.run_agent", return_value=evidence) as run:
            first = self.client.post("/ask", json=question)
            self.assertEqual(first.status_code, 200)
            restored = self.client.get("/research/history")
            self.assertIn("no-store", restored.headers["cache-control"])
            self.assertEqual(restored.json(), [first.json()])
            self.assertEqual(restored.json()[0]["hits"], evidence["hits"])
            self.assertEqual(restored.json()[0]["sources"], ["example"])

            self.assertEqual(self.client.post("/ask", json=question).json(), first.json())
            self.assertEqual(self.client.post("/ask", json={**question, "question": "Different request"}).status_code, 409)
            self.assertEqual(run.call_count, 1)
            follow_up = self.client.post("/ask", json={
                **question, "question": "Which page was that?", "chat_request_id": str(uuid4()),
            })
            self.assertEqual(follow_up.status_code, 200)
            run.assert_called_with("rust", "Which page was that?", sources=["example"],
                                   history=[question["question"]], group_by_source=False)
            history = self.client.get("/research/history").json()
            self.assertEqual([turn["id"] for turn in history], [first.json()["id"], follow_up.json()["id"]])

    def test_saved_follow_up_context_resets_when_paper_selection_changes(self):
        turns = [
            ("What did they measure?", ["a", "b"], []),
            ("How did they measure it?", ["b", "a"], ["What did they measure?"]),
            ("What did the other paper measure?", ["c"], []),
            ("What was the sample size?", ["a", "b"], []),
            ("How was it recruited?", ["a", "b"], ["What was the sample size?"]),
        ]
        with patch("rag_eval.api.run_agent", return_value={"answer": "An answer", "hits": []}) as run:
            for question, sources, history in turns:
                with self.subTest(question=question):
                    response = self.client.post("/ask", json={
                        "question": question, "sources": sources, "chat_request_id": str(uuid4()),
                    })
                    self.assertEqual(response.status_code, 200)
                    run.assert_called_with("python", question, sources=sources, history=history, group_by_source=False)
        self.assertEqual(len(self.client.get("/research/history").json()), len(turns))

    def test_account_restores_guest_library_and_rotates_session(self):
        credentials = {"username": "User_A", "password": str(uuid4())}
        with patch("rag_eval.research.api_post", return_value={"chunks": 2}):
            paper = self.upload().json()
        guest = self.client.cookies.get("scholar_session")
        response = self.client.post("/research/account", json={**credentials, "create_account": True})
        self.assertEqual(response.json(), {"username": "user_a"})
        session = self.client.cookies.get("scholar_session")
        self.assertNotEqual(guest, session)
        self.assertEqual(self.client.post("/research/logout").status_code, 200)
        self.assertEqual(self.client.get("/research/library").json(), [])
        for old in (guest, session):
            revoked = TestClient(app)
            revoked.cookies.set("scholar_session", old)
            self.assertEqual(revoked.get("/research/library").json(), [])
        other = TestClient(app)
        self.assertEqual(other.post("/research/account", json={
            **credentials, "password": str(uuid4()),
        }).status_code, 401)
        self.assertEqual(other.post("/research/account", json=credentials).status_code, 200)
        self.assertEqual(other.get("/research/library").json(), [paper])

    def test_chat_requests_history_and_usage_are_per_workspace(self):
        other = TestClient(app)
        common = {"chat_request_id": str(uuid4()), "question": "First?", "sources": ["paper"]}
        with patch("rag_eval.api.run_agent", return_value={"answer": "First", "hits": []}) as run:
            first = self.client.post("/ask", json=common).json()
            self.assertEqual(self.client.post("/ask", json=common).json(), first)
            self.assertEqual(other.get("/research/history").json(), [])
            run.return_value = {"answer": "Second", "hits": []}
            second = other.post("/ask", json={**common, "question": "Second?"}).json()
            self.assertEqual(second["answer"], "Second")
            self.assertEqual(run.call_args.kwargs["history"], [])
            self.client.post("/ask", json={**common, "temporary": True, "history": ["Ignore me"]})
            self.assertEqual(run.call_args.kwargs["history"], [])
            self.assertEqual(self.client.get("/research/history").json(), [first])
            self.client.post("/ask", json={"question": "Compare?", "group_by_source": True})
            run.side_effect = httpx.ConnectError("offline")
            self.assertEqual(self.client.post("/ask", json={"question": "Error?"}).status_code, 502)
        self.assertEqual(self.client.post("/research/clear-chat").json(), {"version": 1})
        self.assertEqual(self.client.get("/research/history").json(), [])
        self.assertEqual(other.get("/research/history").json(), [second])
        usage = self.client.get("/research/usage").json()
        self.assertEqual((usage["questions"], usage["syntheses"]), (2, 1))
        self.assertEqual(other.get("/research/usage").json()["questions"], 1)

    def test_clear_rejects_inflight_and_stale_chat(self):
        self.client.get("/research/usage")
        delayed = TestClient(app)
        delayed.cookies.update(self.client.cookies)

        def answer(*args, **kwargs):
            self.assertEqual(delayed.post("/research/clear-chat").status_code, 200)
            return {"answer": "Too late", "hits": []}

        payload = {"chat_request_id": str(uuid4()), "question": "Pending?", "chat_version": 0}
        with patch("rag_eval.api.run_agent", side_effect=answer) as run:
            self.assertEqual(self.client.post("/ask", json=payload).status_code, 409)
            self.assertEqual(self.client.post("/ask", json=payload).status_code, 409)
            self.assertEqual(run.call_count, 1)
        self.assertEqual(self.client.get("/research/history").json(), [])
        self.assertEqual(self.client.get("/research/usage").json()["questions"], 0)

    def stream(self, **body):
        response = self.client.post("/ask", json={"stream": True, "question": "What?", **body})
        self.assertTrue(response.headers["content-type"].startswith("text/event-stream"))
        return [json.loads(line[5:]) for line in response.iter_lines() if line.startswith("data:")]

    def test_stream_retry_returns_saved_answer_once(self):
        request = {"chat_request_id": str(uuid4()), "chat_version": 0}
        chunks = [{"hits": [{"source": "one"}]}, {"token": "A\n"}, {"token": "β [1]"}]
        with patch("rag_eval.api.stream_agent", return_value=iter(chunks)) as run:
            events = self.stream(**request)
            self.assertEqual(events[:-1], chunks)
            self.assertEqual(events[-1]["done"]["answer"], "A\nβ [1]")
            self.assertEqual(self.stream(**request), events[-1:])
            run.assert_called_once()
        self.assertEqual(self.client.get("/research/history").json(), [events[-1]["done"]])
        self.assertEqual(self.client.get("/research/usage").json()["questions"], 1)

    def test_stream_error_and_clear_do_not_save_partial_answers(self):
        self.client.get("/research/usage")
        other = TestClient(app)
        other.cookies.update(self.client.cookies)

        def interrupted(*args, **kwargs):
            yield {"hits": []}
            yield {"token": "Unfinished"}
            raise httpx.ReadError("offline")

        def cleared(*args, **kwargs):
            yield {"hits": []}
            yield {"token": "Cleared"}
            other.post("/research/clear-chat").raise_for_status()

        for action in (interrupted, cleared):
            with patch("rag_eval.api.stream_agent", side_effect=action):
                events = self.stream(chat_request_id=str(uuid4()), chat_version=0)
                self.assertIn("error", events[-1])
                self.assertFalse(any("done" in event for event in events))
        self.assertEqual(self.client.get("/research/history").json(), [])
        self.assertEqual(self.client.get("/research/usage").json()["questions"], 0)

    def test_stream_empty_scope_refuses_without_model_or_history(self):
        from rag_eval.__main__ import REFUSAL, build_graph
        build_graph.cache_clear()
        self.addCleanup(build_graph.cache_clear)
        with patch("rag_eval.__main__.ChatOllama") as model, patch(
            "rag_eval.__main__.api_post", return_value={"hits": []}
        ) as search:
            events = self.stream(temporary=True, history=["Previous?"], sources=[])
            self.assertEqual(events[0], {"hits": []})
            self.assertEqual(events[1], {"token": REFUSAL})
            self.assertEqual(events[2]["done"]["answer"], REFUSAL)
            self.assertEqual(search.call_args.args[1]["query"], "What?")
            model.return_value.stream.assert_not_called()
        self.assertEqual(self.client.get("/research/history").json(), [])

    def test_embedding_removal_keeps_pages_and_checks_owner_and_failure(self):
        with patch("rag_eval.research.api_post", return_value={"chunks": 4}):
            paper = self.upload().json()
            self.upload()
        source = paper["source"]
        params = {"source": source, "indexed": False}
        endpoint = "/research/embeddings"
        other = TestClient(app)
        with patch("rag_eval.research.api_post", side_effect=httpx.ConnectError("offline")) as rust:
            self.assertEqual(other.post(endpoint, params=params).status_code, 404)
            self.assertEqual(other.get("/research/pdf", params={"source": source}).status_code, 404)
            self.assertEqual(other.get("/research/page", params={"source": source, "page": 1}).status_code, 404)
            rust.assert_not_called()
            self.assertEqual(self.client.post(endpoint, params=params).status_code, 502)
        self.assertEqual(self.client.get("/research/usage").json()["embeddings"], 4)
        with patch("rag_eval.research.api_post", return_value={"indexed": False}) as rust:
            self.assertEqual(self.client.post(endpoint, params=params).status_code, 200)
            rust.assert_called_once_with("/documents/remove", {"source": source})
        usage = self.client.get("/research/usage").json()
        self.assertEqual((usage["pdfs"], usage["pages"], usage["embeddings"]), (1, 2, 0))
        self.assertIsNone(self.client.get("/research/library").json()[0]["chunks"])
        self.assertEqual(self.client.get("/research/pdf", params={"source": source}).content, self.pdf)
        with patch("rag_eval.research.api_post", return_value={"chunks": 4}):
            self.assertEqual(self.client.post(endpoint, params={**params, "indexed": True}).status_code, 200)
        self.assertEqual(self.client.get("/research/library").json(), [paper])

    def test_failed_and_untracked_requests_do_not_create_chat_history(self):
        payload = {"question": "What happened?", "agent": "python"}
        with patch("rag_eval.api.run_agent", return_value={"answer": "An answer", "hits": []}):
            self.assertEqual(self.client.post("/ask", json=payload).status_code, 200)
        with patch("rag_eval.api.run_agent", side_effect=httpx.ConnectError("offline")):
            failed = self.client.post("/ask", json={**payload, "chat_request_id": str(uuid4())})
            self.assertEqual(failed.status_code, 502)
        self.assertEqual(self.client.get("/research/history").json(), [])

    def test_webcmd_discovery_returns_bookmarkable_papers(self):
        record = {"doi": "10.1234/Example", "title": "A <i>paper</i>", "year": 2025, "summary": "Evidence."}
        with patch("rag_eval.research.search_papers", return_value=[record, record, {"title": "Missing DOI"}]) as search:
            response = self.client.get("/research/discover", params={
                "provider": "webcmd", "query": " evidence ", "from_year": 2024, "sort": "newest",
            })
        search.assert_called_once_with("evidence", 2024, "newest")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()), 1)
        paper = response.json()[0]
        self.assertEqual(paper["doi"], "10.1234/example")
        self.assertEqual(paper["title"], "A  paper")
        self.assertEqual(self.client.post("/research/bookmark", json=paper).status_code, 200)

    def test_webcmd_unavailable_returns_an_error_for_the_web_provider(self):
        with patch("rag_eval.research.search_papers", side_effect=FileNotFoundError):
            response = self.client.get("/research/discover", params={"provider": "webcmd", "query": "evidence"})
        self.assertEqual(response.status_code, 502)
        self.assertIn("Webcmd", response.json()["detail"])

    def test_crossref_metadata_and_search_filters(self):
        upstream = httpx.Response(200, request=httpx.Request("GET", "https://api.crossref.org/works"), text=json.dumps({
            "message": {"items": [{
                "DOI": "10.1234/Sample", "title": ["Paper &amp; methods"],
                "author": [{"given": "A.", "family": "Lee"}],
                "published": {"date-parts": [[2025]]}, "abstract": "<p>Evidence overview</p>",
            }]},
        }))
        with patch("rag_eval.research.httpx.get", return_value=upstream) as search:
            papers = self.client.get("/research/discover", params={
                "query": "retrieval", "from_year": 2020, "sort": "newest",
            }).json()
        self.assertEqual(papers[0]["title"], "Paper & methods")
        self.assertEqual(papers[0]["summary"], "Evidence overview")
        self.assertEqual(search.call_args.kwargs["params"]["filter"], "from-pub-date:2020-01-01")
        self.assertEqual(search.call_args.kwargs["params"]["sort"], "published")
