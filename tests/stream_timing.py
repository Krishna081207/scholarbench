"""Validate ScholarBench SSE framing and time each stage at the client."""

import json
from time import perf_counter

import httpx


def timed_stream(client: httpx.Client, path: str, payload: dict) -> tuple[dict, dict]:
    started = perf_counter()
    timings = {}
    tokens = []
    hits = None
    with client.stream("POST", path, json={**payload, "stream": True}) as response:
        response.raise_for_status()
        assert response.headers["content-type"].startswith("text/event-stream")
        for line in response.iter_lines():
            if not line.startswith("data:"):
                continue
            event = json.loads(line[5:])
            assert "error" not in event, event
            timings.setdefault(next(iter(event)), round(perf_counter() - started, 3))
            if "hits" in event:
                assert hits is None and not tokens
                hits = event["hits"]
            elif "token" in event:
                assert hits is not None
                tokens.append(event["token"])
            elif "done" in event:
                result = event["done"]
                assert tokens and result["answer"] == "".join(tokens)
                assert hits == result["hits"]
                return result, timings
    raise AssertionError("No completion event")
