# Architecture and completeness diagrams

These diagrams describe the trusted-service research scope. They do not certify
an actual deployment, isolation boundary, provider contract or completeness source.

![Architecture](diagrams/architecture.png)

The agents propose requests. The service owns the journal, activation policy
and reconciliation. Source-side recovery remains outstanding authority until
qualified evidence discharges it. Provider observations are not independently
trusted just because they were obtained separately from the journal.

![Completeness dependencies](diagrams/completeness.png)

This second diagram is an AND-dependency map, not a sequential workflow:

1. The journal must cover the predefined population, and the fence prevents
   new admission/grants.
2. All earlier effective rights must be discharged at the source.
3. Truthful outcomes and a faithful complete export must identify past effects.

The first two establish future stability in the model. The third is additionally
needed for exact identity accounting. Outcomes may arrive before drainage;
there is no imposed observation order or guarantee of eventual completion.

## Editable Mermaid version

```mermaid
flowchart TD
  J[Fixed covered journal and admission fence] --> S[Execution stopped]
  R[All earlier effective rights discharged] --> S
  S --> C[Exact identity-level closure]
  O[Truthful outcomes and faithful complete export] --> C
```

Each multi-input node requires **all** inputs. An uncertain outcome is not
treated as zero; stopping future work does not retrospectively reveal it.
Unknown inert objects are safe only under the constrained activation contract.

## Diagram source

The PNG files are rendered from the paper's TikZ figures in
`paper/lncs/figures/src/`. To update them, run `build.sh` there, then render each
PDF with `pdftoppm -png -r 200 -singlefile`.
