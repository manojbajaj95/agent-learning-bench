# Paper draft

arXiv-style draft of the Agent Learning Bench paper. Build with `latexmk -pdf paper.tex`.

Regenerate tables and figures from saved jobs with `uv run python scripts/make_tables.py` and `uv run --with matplotlib python scripts/make_figures.py` (from the repo root, prefix `paper/`).

`./scripts/make_arxiv.sh` builds `paper.pdf`, fails on undefined references or overfull boxes, and writes `arxiv.tar.gz`: the source bundle for arXiv, checked to compile with `pdflatex` alone.
