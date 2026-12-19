# Streaming measurements

ScholarBench now returns the retrieved passages before model text. A reader can open a page while the answer is still being written.

## Through the website

These elapsed times come from an HTTP client calling the local Next.js production server at `/api/ask`. They measure arrival at the client, excluding browser rendering. Each row is a single request, in execution order.

| Request | Passages | First text | Complete |
| --- | ---: | ---: | ---: |
| LangGraph, one paper | 0.190 s | 2.527 s | 3.145 s |
| Rust, same question | 0.174 s | 0.831 s | 1.599 s |
| LangGraph, two-paper synthesis | 0.187 s | 2.635 s | 4.724 s |

The single-paper question asked for the number of silver birch trees in Plot Delta. Both answers included 37. Synthesis retrieved passages from both surveys. The second engine had the benefit of a repeated prompt. These timings cannot establish which engine is faster.

In a preceding run with lazy graph creation, the first LangGraph request returned passages at 2.713 s and completed at 5.520 s. Moving setup to service startup shifts work out of the first question. This observation is based on two service starts. Both runs enabled background model loading.

## Repeated questions through the Python API

The [test script](../tests/compare_engines.py) ran eight tasks in both orders on two synthetic papers. Each engine answered 16 times after a warm-up. The stack used the Rust release build on Windows, local Qdrant, Ollama on CPU, `qwen2.5:0.5b` and `nomic-embed-text`. Times include retrieval and generation up to the indicated event. [Raw responses and timings](streaming.json) include both rounds.

| Engine | Median passages | Median first text | Median completion |
| --- | ---: | ---: | ---: |
| LangGraph | 0.150 s | 0.843 s | 2.287 s |
| Rust | 0.139 s | 0.796 s | 1.908 s |

### Timing differences by task

The values below are Rust time minus LangGraph time in seconds. Negative values favor Rust. The first three columns of numbers average the two orders within each task. The last two show the completion differences separately so order effects remain visible.

| Task | Passages | First text | Complete | Complete, Rust first | Complete, LangGraph first |
| --- | ---: | ---: | ---: | ---: | ---: |
| Sample | -0.009 | -0.528 | 4.771 | 0.222 | 9.321 |
| Table | 0.003 | -0.306 | -0.291 | 1.182 | -1.765 |
| Design | -0.032 | -0.381 | -1.042 | -0.271 | -1.813 |
| Unknown | -0.035 | -0.945 | -0.960 | 0.119 | -2.038 |
| Follow-up | -0.010 | 0.036 | 0.061 | 1.350 | -1.228 |
| Difference | -0.013 | -0.015 | -0.020 | 0.453 | -0.493 |
| Limits | -0.004 | -0.013 | 0.010 | 0.205 | -0.185 |
| Synthesis | 0.002 | -0.009 | -0.040 | 1.718 | -1.797 |

The second call finished sooner in 14 of 16 pairs. The sample-size task included a 13.409 s Rust response that repeated passages. The median measures a typical request but hides this outlier. Prompt caching, answer length and execution order still matter. Streaming lets users start reading sooner, with no guarantee of faster completion.

All 32 final answers matched their counterparts in the [earlier comparison](engine-comparison.md). The missing-age and two-paper comparison errors remain. These tests measure delivery and confirm that the received fragments reconstruct the final answer. They do not verify factual accuracy.
