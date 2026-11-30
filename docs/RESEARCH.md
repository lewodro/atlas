# Research loop

For questions that need real sources, Atlas uses a harness-owned loop in
`researchloop.py`: plan several distinct queries, search, fetch, extract
passages, filter by relevance, evaluate completeness, reformulate if needed,
then synthesize an answer. The model only makes small structured decisions;
the budget, cache, validation and stop conditions are rules.

```bash
ATLAS_RESEARCH_MAX_QUERIES=6
ATLAS_RESEARCH_MAX_SOURCES=8
ATLAS_RESEARCH_MAX_PAGES=5
ATLAS_RESEARCH_SECONDS=240
ATLAS_RESEARCH_MIN_EVIDENCE=2
```

Search uses DuckDuckGo with retry/backoff and a disk cache; Brave is optional
via `ATLAS_BRAVE_KEY`. Wikipedia provides a clean-text fallback. Company
research adds real SEC filings (10-K, 10-Q, 8-K) plus Wikipedia. The validator
checks approximate-number questions, source URLs and evidence counts before an
answer is allowed, and refuses fabricated citations or numbers. If the budget
runs out, an extractive fallback keeps the answer grounded.
