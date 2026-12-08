#!/usr/bin/env bash
# Build paper.pdf and an arXiv source bundle (paper/arxiv.tar.gz) that
# compiles with pdflatex alone, as arXiv does: the .bbl ships with it.
set -euo pipefail
cd "$(dirname "$0")/.."
latexmk -pdf -interaction=nonstopmode -halt-on-error paper.tex >/dev/null
if grep -E "Undefined|Multiply defined|undefined|Overfull \\\\hbox" paper.log; then
  echo "fix the LaTeX warnings above first" >&2; exit 1
fi
out=$(mktemp -d)
mkdir -p "$out/sections" "$out/generated" "$out/figures"
cp paper.tex paper.bbl references.bib "$out/"
cp sections/*.tex "$out/sections/"
cp generated/*.tex "$out/generated/"
cp figures/*.pdf "$out/figures/"
(cd "$out" && for _ in 1 2; do pdflatex -interaction=nonstopmode -halt-on-error paper.tex >/dev/null; done)
rm -f "$out"/paper.{aux,log,out,pdf}
tar -czf arxiv.tar.gz -C "$out" .
rm -rf "$out"
echo "paper/arxiv.tar.gz"
