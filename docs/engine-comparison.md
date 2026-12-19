# Choosing a ScholarBench answer engine

**Rust · Direct** sends the retrieved passages to Ollama from the Rust service. **LangGraph · Workflow** runs retrieval and generation as separate Python graph steps using LangChain. Both rely on Rust for search. In this implementation the graph makes one generation call, just as the direct path does. There is no extra fact-checking step.

Keep answer style independent of the runtime. A useful future choice would be **Brief** for a direct answer with a supporting citation and **Detailed** for an explanation with evidence and limitations. Offer either style with both engines. Validate how often answers include the requested facts and cite the right pages before making claims about depth.

## How the comparison worked

The [test script](../tests/compare_engines.py) sends eight questions about two synthetic PDFs through the Python `/ask` endpoint. Each engine answers each question twice, once first and once second. These are 16 matched pairs across eight distinct tasks. Each engine gets a warm-up call outside the timing window. The clock includes the local HTTP round trip, retrieval and generation. It excludes browser and public network overhead.

The Windows test stack used CPU inference with Ollama `qwen2.5:0.5b`, `nomic-embed-text`, local Qdrant and the Rust debug build. The model had temperature zero. The Python and Rust system prompts were aligned and the Python process reused its compiled graph and Rust HTTP client. See the [reproduction steps](../README.md#evaluation-contract).

## Final run

Each engine was faster in **8 of 16 pairs**. Both returned the same ordered paper and page references in all 16 pairs. Ten pairs had identical answer text. The [raw results](engine-comparison.json) list requests in execution order.

| Measure | Rust | LangGraph |
| --- | ---: | ---: |
| Median response time | 2.22 s | 2.52 s |
| Mean response time | 3.49 s | 3.03 s |
| Median when first, eight requests | 3.40 s | 4.56 s |
| Median when second, eight requests | 2.07 s | 1.78 s |
| Median words excluding citation markers | 20 | 20 |
| Mean words excluding citation markers | 26.9 | 22.7 |

The second request finished faster in 14 of 16 pairs. Ollama logs showed prompt reuse. In one pair, evaluating the prompt took 2.24 seconds for 268 tokens on the first call and 0.06 seconds for one token on the second. Rust's longest response took 17.33 seconds and repeated passages with internal PDF identifiers. It raised both the mean time and mean length without adding useful information. The sample is too small to infer a general speed ranking.

Before the graph and client reuse changes, Rust was faster in 14 of 16 pairs, with a median of 3.63 seconds versus 4.19 seconds for LangGraph. The initial prompts differed slightly. Machine load, prompt alignment and reuse all changed between runs, so the timing difference cannot be attributed to a single change.

## Manual review against the supplied pages

| Question | What the answers showed |
| --- | --- |
| Sample size | Both gave 120 students in both rounds. The longer Rust answer repeated source text. |
| Table 2 | Both reported 84 for flashcards and 76 for rereading. Neither cited the table. |
| Study design | Both described random assignment, 60 per group, 20 minutes daily and four weeks. |
| Missing age | The papers gave no ages. Three of four answers used a citation marker as the age. LangGraph once said the age was unavailable. None used the requested refusal sentence. |
| Follow-up | Each engine gave the correct 20 minutes when first and an incorrect 60 minutes when second. The trial had 60 students per group. |
| Subtraction | All four got eight points. Only the first answer in each pair showed the requested subtraction. |
| Limitations | Both identified the lack of longer follow-up and the quiz's narrow focus on recall. |
| Two-paper comparison | Both omitted the original 84 and 76, gave only the replication scores of 81 and 79, confused daily study time with trial duration, and cited neither paper. The trials lasted four and eight weeks. |

For the next quality check, score missing information, requested calculations and per-paper attribution separately. A correct number by itself can hide a missing explanation, and finding the right passage does not guarantee the model used it correctly.
