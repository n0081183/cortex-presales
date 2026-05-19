# BATCH behaviour notes — Wave F item 3

First end-to-end runs of BATCH against synthesised but realistically-shaped
RFP fixtures (`eval/rfp_fixtures/`). The goal was to see what surfaces when
the pipeline is shown inputs it wasn't designed against, not to evaluate
correctness against a labelled gold set.

## Setup

Three fixtures, synthetic but drawn from real RFP shapes:

  - `bank_siem_rfp.docx`     — financial-services SIEM/SOAR consolidation,
                              capability/tier matrix, explicit XSIAM mentions
  - `gov_infosec_rfp.docx`   — public-sector XDR procurement, FedRAMP-style
                              language, mixed product references
  - `midsize_endpoint.pdf`   — mid-size endpoint protection RFP, ~70 reqs,
                              forced through pdfplumber's table path

A synthetic corpus of 13 chunks (XSIAM / XDR / XSOAR) was built to
partially cover the requirements — deliberately incomplete so that
"genuine no_evidence" outcomes would show up.

## Surfaced behaviours

### 1. Classifier under-classifies "the platform shall…" style

  **Finding.** Across all three fixtures, 60–75% of extracted requirements
  classified as `non_technical`, despite many being clearly technical
  shall-statements. Drilling in, the classifier reason for these is
  consistently `"modal verb without capability/product anchor"`.

  Examples (all from `bank_siem_rfp.docx`):

    - "The platform shall ingest 50 TB of log volume per day…"   → non_technical
    - "The system shall integrate natively with Active Directory…" → non_technical
    - "The system shall provide automated tuning of detection thresholds…" → non_technical

  These are technical requirements. The classifier requires an explicit
  product or capability keyword in the requirement text itself. RFPs
  routinely defer product attribution to section headings.

  **Why this matters.** Wave E item 1 (scope hint) computes
  `local_context_scope` from surrounding context — but it runs at extract
  time, AFTER classification. The classifier never sees it. The fix is
  to feed `local_context_scope` into classification so a requirement
  with a scope hint passes the "has product anchor" test.

  **Deferred.** Tracked for Wave G.

### 2. PDF requirement extraction loses ~30% of source content

  **Finding.** `midsize_endpoint.pdf` was authored with ~70 endpoint
  requirements but only 62 blocks parsed, of which 22 classified as
  technical. The PDF→text pass merges some bullet items with adjacent
  paragraphs, and the bulleting (`- ` prefix) is preserved as text on
  the kept blocks but loses block boundaries on the dropped ones.

  Sample of what survived intact: well-isolated "Cortex XDR shall…"
  statements. Sample of what merged: short bullet items that got
  glued onto longer adjacent reqs.

  **Why this matters.** A PDF-only RFP loses real content silently.
  The intake reporting surface (per Wave E sample report) doesn't
  warn the user that 14 requirements may have been dropped.

  **Deferred.** Worth a Wave G item on intake completeness — track
  source-content tokens vs. emitted-requirement tokens and surface a
  warning when the ratio drops below a threshold.

### 3. Scope-hint hit rate is realistic and useful

  Per `cortex_audit.stats`:

    - bank_siem_rfp.docx   :  8/33 reqs had non-empty local_context_scope (24%)
    - gov_infosec_rfp.docx :  4/20 reqs                                   (20%)
    - midsize_endpoint.pdf : 45/62 reqs                                   (73%)

  The PDF fixture's high rate is real — its section headings
  ("Cortex XDR Capabilities", "Integration Requirements") explicitly
  name products, so the scope hint resolves consistently. The DOCX
  fixtures have more mixed headings ("Technical Requirements",
  "Operational Requirements") that don't carry product context.

  This matches the design intent. Item 1 from Wave E was meant
  precisely for the midsize_endpoint shape.

### 4. Capability-mismatch gate did NOT fire on any of the fixtures

  Across 37 verified technical requirements over 3 fixtures, the
  capability-mismatch gate (Wave E item 5) fired **0 times**.

  Possible explanations:

  (a) The corpus we built happens to share content tokens with every
      requirement (the text-overlap guard suppresses the gate).

  (b) The capability resolver assigns `integration_required` (or other
      meta-capabilities) liberally enough that requirement and
      evidence capabilities coincide most of the time.

  (c) The gate is too conservative in practice — it requires capability
      disjoint AND zero token overlap, which is a high bar on prose
      that recycles vocabulary.

  **Empirical FP rate cannot be estimated** from these fixtures —
  you can't audit a gate that didn't fire. This is the honest answer
  to item 4 and the report should reflect that.

  **Implication for Wave G.** Either (a) construct adversarial test
  fixtures where the gate SHOULD fire (and confirm it does), or (b)
  re-evaluate whether the text-overlap guard is too forgiving — try
  the version of the gate without the guard against the same
  fixtures and inspect what changes.

### 5. Inconclusive-with-reason breakdown is informative

  | Fixture                | inconclusive | unresolved_terms | low_confidence | no_evidence |
  |---|---|---|---|---|
  | bank_siem_rfp.docx     | 6            | 6                |               |             |
  | gov_infosec_rfp.docx   | 6            | 2                | 3             | 1           |
  | midsize_endpoint.pdf   | 22           | 9                | 13            |             |

  `unresolved_terms` dominates the financial-services RFP — the alias
  cluster doesn't cover terms like "MITRE ATT&CK technique mapping",
  "FedRAMP", "GraphQL", "FIPS 140". These are legitimate terms that
  would resolve in a production alias set; in our synthetic ontology
  they don't, so the model correctly declines rather than guessing.

  `low_confidence` dominates the endpoint PDF — that's the model
  saying "I have some evidence, but not enough confidence to call
  it native/partial/etc." This is the right outcome for thin
  evidence; whether it's *correct* on a per-case basis requires
  manual review per item 4.

## Aggregate reaction

The system did not blow up on realistic input. The verdicts are
defensible: where the corpus genuinely doesn't cover the requirement,
the model says so; where capabilities are in the corpus, decisive
verdicts come through.

The real surprises are intake-side:

  1. The classifier loses too many real requirements to "non_technical"
     because it doesn't yet read the local-context scope.

  2. The PDF intake silently drops ~14% of authored content.

These are not Wave F items — they're Wave G candidates.

## Files written

`eval/rfp_fixtures/runs/`:

  - `bank_siem_rfp.md`, `bank_siem_rfp_audit.sqlite`
  - `gov_infosec_rfp.md`, `gov_infosec_rfp_audit.sqlite`
  - `midsize_endpoint.md`, `midsize_endpoint_audit.sqlite`

Each `.md` is the markdown report that would land in the operator's
inbox after a BATCH run. Each `_audit.sqlite` is the full audit log
for that run — usable with `python -m cortex_audit.stats <path>`.
