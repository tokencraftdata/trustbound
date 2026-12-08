# TrustBound paper

**TrustBound: Mechanized Exact Closure for the Effects of Halted Autonomous Agents (Payment and Robotics Case Studies)**
by Sandip Nandi, Aishwarya Bose, Apurba Bose and Soovadeep Bakshi
(Independent Researchers).

Preprint: [arXiv:2611.19551](https://arxiv.org/abs/2611.19551). The paper uses
Springer's LNCS format.

| File | What it is |
|---|---|
| [lncs/](lncs/) | LaTeX source (LNCS format) |
| [TrustBound_Draft.pdf](TrustBound_Draft.pdf) | Compiled paper, 18 pages including about 2.5 pages of references |
| [TrustBound_arXiv_Source.zip](TrustBound_arXiv_Source.zip) | arXiv upload: source, figures and `llncs.cls` |

## Build

From `lncs/`, run `pdflatex -interaction=nonstopmode -halt-on-error main.tex`
three times. The bibliography is embedded in `references.tex`. To rebuild the
arXiv ZIP, zip `main.tex`, `references.tex`, the two PDFs in `figures/` and
`llncs.cls`, then check that the extracted ZIP compiles.

The figures are TikZ sources in `lncs/figures/src/`. Run `build.sh` there to
regenerate `figures/architecture.pdf` and `figures/completeness.pdf`.

## Artifact

The artifact is this repository, which the paper links to directly. The [reviewer guide](../docs/REVIEWER_GUIDE.md) gives the
reproduction command; CI reruns it on Ubuntu and macOS for every push.

The code is MIT-licensed; the manuscript is distributed under arXiv's
non-exclusive license (see [LICENSE.md](LICENSE.md)).
