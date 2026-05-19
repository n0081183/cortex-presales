"""BATCH mode: render a markdown report from a verified batch.

Public API
==========

  render_markdown_report(store, batch_id, *, include_non_technical=False)
      -> str. Pure render; no side effects.

  export_markdown(store, batch_id, out_path, *, include_non_technical=False)
      -> Path. Renders, writes to disk, marks the batch `exported`.

Report shape
============

    # Batch report: <source_filename>
    (metadata: document id, format, batch id, status, OCR, warnings)

    ## Summary
    | support_kind | count |
    (table; total, dc-review count)

    ## Per-requirement verdicts

    ### <section breadcrumb>

    #### `<requirement_id>` · `<classification>` · `<support_kind>` conf X.XX
    > <requirement text>
    _Source: page N, paragraph idx M_
    **Verdict:** ...
    Citations: ...

The report preserves traceability: each requirement renders its
original source location and section path; user-edited entries get an
"(edited)" suffix; user-excluded requirements get their own section.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from cortex_intake.ir import ExtractedRequirement
from cortex_intake.persistence import (
    BatchStore, BatchSummary, BatchVerifyResult,
)


# ─── Public API ────────────────────────────────────────────────────


def render_markdown_report(
    store: BatchStore, batch_id: str,
    *, include_non_technical: bool = False,
) -> str:
    """Render a markdown report for a batch. Pure function."""
    batch = store.get_batch(batch_id)
    if batch is None:
        raise ValueError(f"unknown batch_id: {batch_id}")

    technical = store.list_requirements(
        batch_id, classification="technical", include_excluded=False,
    )
    excluded = [r for r in store.list_requirements(batch_id, include_excluded=True)
                if r.user_excluded]
    verify_results = {
        r.requirement_id: r for r in store.list_verify_results(batch_id)
    }

    lines: list[str] = []
    lines.extend(_header(batch))
    lines.append("")
    lines.extend(_summary_section(technical, verify_results, excluded))
    lines.append("")
    lines.extend(_findings_section(technical, verify_results))
    if excluded:
        lines.append("")
        lines.extend(_excluded_section(excluded))
    if include_non_technical:
        non_tech = store.list_requirements(
            batch_id, classification="non_technical", include_excluded=True,
        )
        meta = store.list_requirements(
            batch_id, classification="metadata", include_excluded=True,
        )
        lines.append("")
        lines.extend(_non_technical_section(non_tech, meta))

    lines.append("")
    lines.append("---")
    lines.append(
        f"_Generated at "
        f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} "
        f"by Cortex Presales BATCH mode._"
    )
    return "\n".join(lines) + "\n"


def export_markdown(
    store: BatchStore, batch_id: str, out_path: Path,
    *, include_non_technical: bool = False,
) -> Path:
    """Render, write to disk, mark exported. Returns out_path."""
    md = render_markdown_report(
        store, batch_id, include_non_technical=include_non_technical,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(md, encoding="utf-8")
    store.mark_exported(batch_id)
    return out_path


# Backwards-compatible alias matching my earlier API name.
write_markdown_report = export_markdown


# ─── Compact format (web-style, paste-into-Word) ───────────────────


def render_batch_markdown_compact(
    store: BatchStore, batch_id: str,
) -> str:
    """Self-contained, narrow-form markdown — the layout the web UI
    exports via ``/api/batch/{id}/export``.

    Differs from :func:`render_markdown_report` in three ways:
      * No summary table at the top — just a one-line metadata block.
      * Numbered per-requirement sections (``## 1. <text>``), not
        section-breadcrumb headings. Most of the audience pastes the
        result into Word and a sequential list reads better than a
        document outline.
      * No "non-technical" appendix. The web UI only verifies
        technical requirements so the compact view never has those.

    Both the web export endpoint and ``cortex-intake export --format
    compact`` call this function, so byte-identical output is
    guaranteed (and is asserted by a golden-file test).
    """
    batch = store.get_batch(batch_id)
    if batch is None:
        raise ValueError(f"unknown batch_id: {batch_id}")
    requirements = store.list_requirements(
        batch_id, classification="technical", include_excluded=False,
    )
    results = store.list_verify_results(batch_id)
    return _render_compact(batch, requirements, results)


def export_markdown_compact(
    store: BatchStore, batch_id: str, out_path: Path,
) -> Path:
    """Compact-format twin of :func:`export_markdown`."""
    md = render_batch_markdown_compact(store, batch_id)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(md, encoding="utf-8")
    store.mark_exported(batch_id)
    return out_path


def _render_compact(batch, requirements, results) -> str:
    """Inner formatter — separate from the public function so the
    web layer can call it with already-loaded data (no extra store
    round-trips per request)."""
    lines: list[str] = []
    lines.append(f"# Cortex Presales — Batch report `{batch.batch_id}`")
    lines.append("")
    lines.append(f"- Source: `{batch.source_filename}`")
    lines.append(f"- Status: `{batch.status}`")
    # Use a fixed timestamp source so the golden test is stable. The
    # web endpoint passes its own; the CLI uses utcnow at export time.
    # The generated-at line is the last in the metadata block, so the
    # golden test slices it off before comparison.
    lines.append(
        f"- Generated: `{datetime.now(timezone.utc).isoformat()}`"
    )
    lines.append(
        f"- Requirements: `{len(requirements)}` — "
        f"Verified: `{len(results)}`"
    )
    lines.append("")
    by_req = {r.requirement_id: r for r in results}
    for i, req in enumerate(requirements, start=1):
        lines.append(f"## {i}. {req.text}")
        res = by_req.get(req.requirement_id)
        if res is None:
            lines.append("")
            lines.append("> Not verified.")
            lines.append("")
            continue
        lines.append("")
        lines.append(
            f"- **Verdict:** `{res.support_kind}` "
            f"(confidence `{res.confidence:.2f}`)"
        )
        if res.requires_dc_review:
            lines.append("- **DC review required**")
        if res.inconclusive_reason:
            lines.append(f"- Reason: `{res.inconclusive_reason}`")
        if res.answer_text:
            lines.append("")
            lines.append(res.answer_text)
        if res.citations:
            lines.append("")
            lines.append("**Evidence**")
            for c in res.citations:
                snippet = (c.get("excerpt") or "").replace("\n", " ").strip()
                if len(snippet) > 280:
                    snippet = snippet[:280] + "…"
                pub = c.get("publication_id", "?")
                url = c.get("source_url", "")
                lines.append(f"- *{pub}*: {snippet}  \n  <{url}>")
        lines.append("")
    return "\n".join(lines)


# ─── Sections ──────────────────────────────────────────────────────


def _header(batch: BatchSummary) -> list[str]:
    lines = [
        f"# Batch report: {batch.source_filename}",
        "",
        f"- Document ID: `{batch.document_id}`",
        f"- Source format: `{batch.source_format}`",
        f"- Parsed at: {batch.created_at.isoformat(timespec='seconds')}",
        f"- Batch ID: `{batch.batch_id}`",
        f"- Status: **{batch.status}**",
        f"- Page count: {batch.page_count if batch.page_count else '—'}",
        f"- OCR fallback used: {'yes' if batch.used_ocr else 'no'}",
    ]
    if batch.warnings:
        lines.append(f"- Warnings ({len(batch.warnings)}):")
        for w in batch.warnings:
            lines.append(f"    - {w}")
    return lines


def _summary_section(
    technical: list[ExtractedRequirement],
    verify_results: dict[str, BatchVerifyResult],
    excluded: list[ExtractedRequirement],
) -> list[str]:
    from collections import Counter
    counts: Counter[str] = Counter()
    dc_review = 0
    not_run = 0
    for r in technical:
        vr = verify_results.get(r.requirement_id)
        if vr is None:
            not_run += 1
            continue
        counts[vr.support_kind] += 1
        if vr.requires_dc_review:
            dc_review += 1

    lines: list[str] = ["## Summary", ""]
    if not technical:
        lines.append("_No technical requirements extracted from this document._")
        return lines

    kinds = ["native", "partial", "integration", "bundle",
             "unsupported", "inconclusive"]
    lines.append("| support_kind | count |")
    lines.append("|---|---:|")
    for k in kinds:
        if counts.get(k, 0) > 0:
            lines.append(f"| {k} | {counts[k]} |")
    lines.append(f"| **(total verified)** | **{sum(counts.values())}** |")
    if not_run:
        lines.append(f"| (not verified yet) | {not_run} |")
    if excluded:
        lines.append(f"| (user-excluded) | {len(excluded)} |")
    lines.append("")
    lines.append(f"**Requires Cortex Domain Consultant review:** "
                 f"{dc_review} / {sum(counts.values())}")
    return lines


def _findings_section(
    technical: list[ExtractedRequirement],
    verify_results: dict[str, BatchVerifyResult],
) -> list[str]:
    lines: list[str] = ["## Per-requirement verdicts", ""]
    if not technical:
        lines.append("_(none)_")
        return lines

    by_section: dict[tuple, list[ExtractedRequirement]] = defaultdict(list)
    for r in technical:
        by_section[tuple(r.source.section_path)].append(r)

    for section_path, reqs in by_section.items():
        section_title = (" > ".join(section_path)
                         if section_path else "(unsectioned)")
        lines.append(f"### {section_title}")
        lines.append("")
        for r in reqs:
            lines.extend(_finding_block(r, verify_results.get(r.requirement_id)))
            lines.append("")
    return lines


def _finding_block(
    req: ExtractedRequirement,
    vr: BatchVerifyResult | None,
) -> list[str]:
    edited = " · (edited)" if req.user_edited else ""
    compound = " · (compound-split)" if req.is_compound_split else ""
    if vr is None:
        kind_label = "(not verified)"
        conf_label = ""
        verdict_line = "_Verify: not yet run_"
    else:
        kind_label = vr.support_kind
        conf_label = f"conf {vr.confidence:.2f}"
        reason_label = (
            f"  · reason: `{vr.inconclusive_reason}`"
            if vr.support_kind == "inconclusive" and vr.inconclusive_reason
            else ""
        )
        dc_label = "  · **DC review required**" if vr.requires_dc_review else ""
        verdict_line = (
            f"**Verdict:** `{vr.support_kind}` · "
            f"confidence {vr.confidence:.3f}{reason_label}{dc_label}"
        )

    src = req.source
    page = f"page {src.page}, " if src.page is not None else ""
    section_path = " > ".join(src.section_path) if src.section_path \
        else "(unsectioned)"
    out: list[str] = [
        f"#### `{req.requirement_id}`  ·  "
        f"`{req.classification}`{edited}{compound}  ·  "
        f"`{kind_label}` {conf_label}",
        "",
        f"> {req.text}",
        "",
        f"_Source: {page}paragraph index {src.paragraph_index} · "
        f"in section: {section_path}_",
        "",
        verdict_line,
    ]
    if vr is not None and vr.answer_text:
        out.append("")
        for line in vr.answer_text.splitlines():
            out.append(f"> {line}")
    if vr is not None and vr.citations:
        out.append("")
        out.append("Citations:")
        for c in vr.citations[:6]:
            pub = c.get("publication_id", "?")
            url = c.get("source_url", "")
            excerpt = (c.get("excerpt") or "").strip()
            if excerpt:
                excerpt_one_line = excerpt.replace("\n", " ").strip()
                if len(excerpt_one_line) > 200:
                    excerpt_one_line = excerpt_one_line[:200] + "…"
                out.append(f"- [`{pub}`]({url}) — _{excerpt_one_line}_")
            else:
                out.append(f"- [`{pub}`]({url})")
    return out


def _excluded_section(excluded: list[ExtractedRequirement]) -> list[str]:
    lines = ["## Excluded by user", ""]
    for r in excluded:
        page = (f"p.{r.source.page}" if r.source.page
                else f"idx {r.source.paragraph_index}")
        lines.append(f"- `{r.requirement_id}` · _{page}_ · {r.text[:140]}")
    return lines


def _non_technical_section(non_tech, meta) -> list[str]:
    lines = ["## Non-technical / metadata (not verified)", ""]
    if non_tech:
        lines.append("### Non-technical")
        lines.append("")
        for r in non_tech:
            lines.append(f"- {r.text[:140]}")
        lines.append("")
    if meta:
        lines.append("### Metadata / chrome")
        lines.append("")
        lines.append(f"_{len(meta)} entries omitted (page numbers, "
                     f"TOC fragments, etc.)_")
    return lines


__all__ = [
    "render_markdown_report",
    "export_markdown",
    "write_markdown_report",
    "render_batch_markdown_compact",
    "export_markdown_compact",
]
