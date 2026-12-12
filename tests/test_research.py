import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from rag_eval.api import app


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

    def test_bookmark_attachment_and_scoped_search(self):
        bookmark = self.client.post("/research/bookmark", json={
            "doi": "10.1234/Sample", "title": "A methods paper", "year": 2025,
        }).json()
        self.assertEqual(bookmark["doi"], "10.1234/sample")
        self.assertIsNone(bookmark["source"])
        with patch("rag_eval.research.api_post", return_value={"hits": []}) as rust:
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
