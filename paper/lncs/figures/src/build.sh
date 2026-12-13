#!/bin/sh
# Rebuild the figure PDFs from their TikZ sources (needs pdflatex with TikZ).
set -e
cd "$(dirname "$0")"
for name in architecture completeness; do
  pdflatex -interaction=nonstopmode -halt-on-error "$name.tex" >/dev/null
  mv "$name.pdf" "../$name.pdf"
  rm -f "$name.aux" "$name.log"
done
