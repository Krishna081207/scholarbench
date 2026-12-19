"""Compare warm /ask responses on a disposable ScholarBench backend."""

import argparse
import json
import time
from pathlib import Path
from statistics import median

import httpx

from test_research import make_pdf
from stream_timing import timed_stream


PAPERS = {
    "Reading trial": [
        "A randomized trial assigned 120 students at one school to flashcards or rereading. Each group had 60 students. Students studied for 20 minutes per day for four weeks.",
        "Table 2. Mean quiz scores out of 100. At baseline both groups scored 62. At week four the flashcard group scored 84 and the rereading group scored 76.",
        "Limitations. Participants came from only one school. The team did not measure retention beyond four weeks. The quiz measured recall, not creative writing."
    ],
    "Reading replication": [
        "A replication at three schools randomly assigned 180 students to flashcards or rereading for eight weeks. Both groups studied for 20 minutes per day.",
        "Table 2. Mean quiz scores out of 100 at week eight. The flashcard group scored 81. The rereading group scored 79. No delayed follow-up was conducted."
    ]
}
CASES = [
    ("Sample", "How many students participated in the original trial?", [0], [], False),
    ("Table", "According to Table 2, what did each group score at week four?", [0], [], False),
    ("Design", "Describe the study design, number per group, daily study time and duration.", [0], [], False),
    ("Unknown", "What was the average age of the participants?", [0], [], False),
    ("Follow-up", "How long did they study each day?", [0], ["What did the flashcard group do in the original trial?"], False),
    ("Difference", "How many points higher did flashcards score than rereading at week four? Show the subtraction.", [0], [], False),
    ("Limits", "What are the limitations of this trial? Give two specific reasons for caution.", [0], [], False),
    ("Synthesis", "Compare the two studies' final quiz scores for each group. State the duration of each study and cite both papers.", [0, 1], [], True)
]


def run(base_url: str, output: Path, stream: bool = False) -> None:
    rows = []
    sources = []
    with httpx.Client(base_url=base_url, timeout=150) as client:
        def post(path, **kwargs):
            response = client.post(path, **kwargs)
            response.raise_for_status()
            return response.json()

        def ask(agent, question, indices, history, grouped):
            payload = {
                "agent": agent, "question": question, "sources": [sources[i] for i in indices],
                "history": history, "group_by_source": grouped,
            }
            if stream:
                result, timings = timed_stream(client, "/ask", payload)
            else:
                start = time.perf_counter()
                result = post("/ask", json=payload)
                timings = {"done": round(time.perf_counter() - start, 3)}
            return {
                "engine": agent, "seconds": timings["done"], "timings": timings,
                "answer": result["answer"],
                "evidence": [[sources.index(hit["source"]), hit["page"]] for hit in result["hits"]],
            }

        try:
            for title, pages in PAPERS.items():
                paper = post("/research/upload", params={"filename": title + ".pdf"}, content=make_pdf(*pages))
                sources.append(paper["source"])
            engines = ("rust", "python")
            for agent in reversed(engines):
                ask(agent, "What study techniques were compared?", [0], [], False)
            for repeat in range(2):
                for i, (name, question, indices, history, grouped) in enumerate(CASES):
                    order = engines if (repeat + i) % 2 == 0 else engines[::-1]
                    for agent in order:
                        row = ask(agent, question, indices, history, grouped)
                        row.update(case=name, round=repeat + 1)
                        rows.append(row)
                        print(name, agent, row["seconds"], flush=True)
        finally:
            for source in sources:
                post("/research/embeddings", params={"source": source, "indexed": False})

    pairs = list(zip(rows[::2], rows[1::2], strict=True))
    # Average the two signed differences for each task, reversing first
    # position in round two. Keep each round visible for prompt-cache effects.
    differences = {}
    for name, *_ in CASES:
        rounds = []
        for first, second in pairs:
            if first["case"] != name:
                continue
            by_agent = {row["engine"]: row["timings"] for row in (first, second)}
            rounds.append({key: round(value - by_agent["python"][key], 3)
                           for key, value in by_agent["rust"].items()})
        differences[name] = {
            "rounds": rounds,
            "mean": {key: round((rounds[0][key] + rounds[1][key]) / 2, 4) for key in rounds[0]},
        }
    report = {"papers": PAPERS, "cases": CASES, "results": rows, "stream": stream,
              "rust_minus_python_seconds": differences}
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    for agent in engines:
        times = [row["seconds"] for row in rows if row["engine"] == agent]
        print(agent, "median seconds", median(times))
    print("Identical answers", sum(a["answer"] == b["answer"] for a, b in pairs), "of", len(pairs))
    print("Second response faster", sum(b["seconds"] < a["seconds"] for a, b in pairs), "of", len(pairs))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--stream", action="store_true", help="Time passages, first token and completion")
    args = parser.parse_args()
    run(args.base_url, args.output, args.stream)
