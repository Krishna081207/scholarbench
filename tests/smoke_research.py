"""Exercise a running ScholarBench stack through its Next.js endpoints."""

import argparse
from uuid import uuid4

import httpx

from test_research import make_pdf
from stream_timing import timed_stream


def run(base_url: str, discover: bool) -> None:
    with httpx.Client(base_url=base_url, timeout=180) as client:
        def json_request(method: str, path: str, **kwargs):
            response = client.request(method, path, **kwargs)
            if not response.is_success:
                raise RuntimeError(f"{path}: HTTP {response.status_code} {response.text[:500]}")
            return response.json()

        home = client.get("/")
        home.raise_for_status()
        assert "Discover papers" in home.text
        assert client.get("/benchmark").is_success
        print("PASS server-rendered workspace and benchmark route", flush=True)

        fixture = make_pdf(
            "This paper documents the schedule for a botanical field survey.",
            "The field survey counts 37 silver birch trees in Plot Delta.",
        )
        specimen = json_request("POST", "/api/research/upload", params={"filename": "Field survey.pdf"}, content=fixture)
        comparison = json_request("POST", "/api/research/upload", params={"filename": "Follow-up survey.pdf"},
                                  content=make_pdf("The follow-up survey counts 41 silver birch trees in Plot Delta."))
        source = specimen["source"]
        assert specimen["page_count"] == 2
        assert {p["id"] for p in json_request("GET", "/api/research/library")} >= {specimen["id"], comparison["id"]}
        assert client.get("/api/research/pdf", params={"source": source}).content == fixture
        print("PASS multipart-free PDF upload, page extraction, indexing, persistence, and download", flush=True)

        question = "How many silver birch trees were counted in Plot Delta?"
        results = json_request("POST", "/api/research/search-library", json={"query": question, "sources": [source]})
        assert results["hits"] and all(hit["source"] == source for hit in results["hits"])
        page_hit = next(hit for hit in results["hits"] if hit["page"] == 2)
        page = json_request("GET", "/api/research/page", params={"source": source, "page": 2})
        assert page_hit["text"] in page["text"]
        print("PASS scoped retrieval and exact cited page text", flush=True)

        def streamed(**payload):
            result, timings = timed_stream(client, "/api/ask", payload)
            print(payload["agent"], "seconds", timings, flush=True)
            return result

        for agent in ("python", "rust"):
            result = streamed(question=question, agent=agent, sources=[source])
            assert "37" in result["answer"], (agent, result["answer"])
            assert {hit["source"] for hit in result["hits"]} == {source}
            print(f"PASS {agent} agent answered from the selected PDF", flush=True)

        synth = streamed(question="Compare the silver birch counts across the two Plot Delta surveys.",
                         agent="python", sources=[source, comparison["source"]], group_by_source=True)
        assert {hit["source"] for hit in synth["hits"]} == {source, comparison["source"]}
        print("PASS synthesis retrieved evidence from both selected papers", flush=True)

        report = json_request("POST", "/api/evaluate", json={"cases": [{
            "question": question, "expected_sources": [source], "expected_answer_terms": ["silver birch"],
        }]})
        assert report["cases"] == 1 and set(report["agents"]) == {"python", "rust"}
        print("PASS paired evaluation returned results for both agents", flush=True)

        # A known source ID must not grant access. Uploading identical bytes
        # in a second workspace must not overwrite the first workspace's vectors.
        with httpx.Client(base_url=base_url, timeout=180) as other:
            assert other.get("/api/research/library").json() == []
            assert other.get("/api/research/history").json() == []
            assert other.get("/api/research/pdf", params={"source": source}).status_code == 404
            params = {"source": source, "indexed": False}
            assert other.post("/api/research/embeddings", params=params).status_code == 404
            search = {"query": question, "sources": [source]}
            assert other.post("/api/research/search-library", json=search).json()["hits"] == []
            for agent in ("rust", "python"):
                answer = other.post("/api/ask", json={"agent": agent, "question": question}).json()
                assert answer["hits"] == []
            duplicate = other.post("/api/research/upload", params={"filename": "Duplicate.pdf"}, content=fixture)
            assert duplicate.json()["source"] == source
            before = json_request("GET", "/api/research/usage")
            assert before["questions"] == 2 and before["syntheses"] == 1
            json_request("POST", "/api/research/embeddings", params=params)
            assert not json_request("POST", "/api/research/search-library", json=search)["hits"]
            assert other.post("/api/research/search-library", json=search).json()["hits"]
            assert client.get("/api/research/pdf", params={"source": source}).content == fixture
            assert json_request("GET", "/api/research/usage")["embeddings"] == before["embeddings"] - specimen["chunks"]
            json_request("POST", "/api/research/embeddings", params={**params, "indexed": True})
            assert json_request("POST", "/api/research/search-library", json=search)["hits"]
            assert json_request("GET", "/api/research/usage") == before
            print("PASS isolated retrieval, duplicate PDF, embedding removal, reindex and usage", flush=True)

            saved = {"question": question, "agent": "rust", "sources": [source],
                     "chat_request_id": str(uuid4()), "chat_version": before["version"]}
            turn = json_request("POST", "/api/ask", json=saved)
            assert json_request("POST", "/api/ask", json=saved) == turn
            temporary = json_request("POST", "/api/ask", json={**saved, "temporary": True})
            assert "id" not in temporary and temporary["hits"]
            assert json_request("GET", "/api/research/history") == [turn]
            assert other.get("/api/research/history").json() == []
            json_request("POST", "/api/research/clear-chat")
            assert json_request("GET", "/api/research/history") == []
            assert client.post("/api/ask", json=saved).status_code == 409
            assert json_request("GET", "/api/research/usage")["questions"] == before["questions"] + 2
            print("PASS saved retry, independent temporary question, usage and stale chat rejection", flush=True)

        if discover:
            papers = json_request("GET", "/api/research/discover", params={"query": "silver birch population genetics"})
            assert papers and all(paper["doi"] for paper in papers)
            saved = json_request("POST", "/api/research/bookmark", json=papers[0])
            assert saved["doi"] == papers[0]["doi"] and not saved["source"]
            print("PASS public discovery and publication bookmark", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:3000")
    parser.add_argument("--discover", action="store_true", help="Also call the live Crossref catalog.")
    args = parser.parse_args()
    run(args.base_url, args.discover)
