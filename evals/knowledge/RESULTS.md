# Retrieval eval

12 short documents for the fictional Maple Grove Dental (insurance, whitening,
emergencies, aftercare...), 30 caller-style questions written to share few words
with the answer ("invisible braces" → aligners, "tooth came out playing hockey" →
emergencies). Each question is labelled with the one document that answers it.
Indexed with the production chunker and Qdrant code; `python scripts/knowledge_eval.py -v`.

Measured 2026-12-09, CPU only (no GPU), Qdrant 1.20 in Docker:

| Embedder | Recall@1 | Recall@3 | Recall@5 | MRR | Search p50 |
|---|---|---|---|---|---|
| hash (lexical baseline) | 0.33 | 0.50 | 0.67 | 0.47 | 3 ms |
| bge-small-en-v1.5 (fastembed, local) | 0.83 | 0.93 | 1.00 | 0.90 | 8 ms |

Of the five rank-1 misses, three were ranked second (behind a related document,
e.g. "can I use a straw after getting a tooth pulled" → emergencies first) and two
ranked fourth or fifth: "I don't have dental coverage, is there a cheaper option"
(insurance ranked above the membership plan) and "my teeth hurt after using the trays"
(emergencies and aftercare above whitening). The voice tool passes the top 4 chunks to
the LLM, so most of these still reach it with the answer in context.
