"""GC (garbage collection) for the SYNC workspace.

Workspaces accumulate raw snapshots, parsed snapshots, bundles, and
artifacts over time. GC removes the ones no operator cares about,
subject to three rules:

  1. The CURRENT ACTIVE bundle is NEVER deleted, regardless of how
     aggressive --keep-latest is. `--keep-active` is a mandatory flag
     to make this explicit; running gc without it is an error.

  2. Keep the N most recent items of each kind. The "most recent" is
     ordered by the timestamp the ledger recorded.

  3. If a kept item references something the gc would otherwise
     delete (the active bundle's parsed_id, or a kept bundle's
     parsed_id), that referenced item is also kept. We walk
     references rather than blindly applying the N-cap.

The default mode is DRY-RUN: gc prints what it would delete but does
nothing. Add `--apply` to actually delete.
"""
from __future__ import annotations

import logging
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from cortex_sync.ledger import SyncLedger
from cortex_sync.packager import read_active
from cortex_sync.workspace import Workspace


log = logging.getLogger(__name__)


@dataclass
class GCPlan:
    """What the gc would delete; computed before any deletion happens."""
    artifacts_to_delete: list[dict] = field(default_factory=list)
    bundles_to_delete: list[dict] = field(default_factory=list)
    parsed_to_delete: list[dict] = field(default_factory=list)
    raw_to_delete: list[dict] = field(default_factory=list)
    keep_active_bundle: str | None = None
    keep_referenced: dict[str, list[str]] = field(default_factory=dict)
    refusals: list[str] = field(default_factory=list)

    def total_deletions(self) -> int:
        return (
            len(self.artifacts_to_delete) + len(self.bundles_to_delete)
            + len(self.parsed_to_delete) + len(self.raw_to_delete)
        )

    def summary(self) -> str:
        lines = [
            f"GC plan:",
            f"  active bundle (kept): {self.keep_active_bundle or '(none)'}",
            f"  artifacts to delete: {len(self.artifacts_to_delete)}",
            f"  bundles to delete:   {len(self.bundles_to_delete)}",
            f"  parsed to delete:    {len(self.parsed_to_delete)}",
            f"  raw to delete:       {len(self.raw_to_delete)}",
        ]
        if self.keep_referenced:
            lines.append("  kept via reference:")
            for kind, ids in self.keep_referenced.items():
                if ids:
                    lines.append(f"    {kind}: {len(ids)}")
        if self.refusals:
            lines.append(f"  refusals:")
            for r in self.refusals:
                lines.append(f"    {r}")
        return "\n".join(lines)


def plan_gc(
    workspace: Workspace,
    ledger: SyncLedger,
    *,
    keep_active: bool,
    keep_latest: int,
) -> GCPlan:
    """Compute what gc would delete. Idempotent; no side effects."""
    if not keep_active:
        raise ValueError(
            "GC requires --keep-active. Pass it to confirm you accept "
            "that the currently-active bundle will be preserved."
        )
    if keep_latest < 0:
        raise ValueError(f"keep_latest must be >= 0, got {keep_latest}")

    active = ledger.current_active()
    active_bundle_id = active.bundle_id if active else None
    plan = GCPlan(keep_active_bundle=active_bundle_id)

    # ─── 1. Build the keep-set ───
    # Bundles to keep: most recent N + active (if any)
    all_bundles = ledger.list_bundles()  # already ordered by built_at DESC
    kept_bundles_ids: set[str] = set()
    for b in all_bundles[:keep_latest]:
        kept_bundles_ids.add(b["bundle_id"])
    if active_bundle_id:
        kept_bundles_ids.add(active_bundle_id)

    # Walk references from kept bundles to their parsed_id + raw_snapshot_id.
    kept_parsed_ids: set[str] = set()
    for bid in kept_bundles_ids:
        b = ledger.get_bundle(bid)
        if b is None:
            plan.refusals.append(
                f"bundle {bid} is referenced but not in ledger"
            )
            continue
        parsed_id = b["parsed_id"]
        # Imported bundles have a synthetic 'imported:<id>' parsed_id;
        # those don't have ledger rows. Skip those for parsed-walk.
        if not parsed_id.startswith("imported:"):
            kept_parsed_ids.add(parsed_id)

    # Plus the latest N parsed snapshots in their own right.
    all_parsed = ledger._conn.execute(  # noqa: SLF001
        "SELECT * FROM parsed_snapshots ORDER BY parsed_at DESC"
    ).fetchall()
    latest_parsed = [dict(r) for r in all_parsed[:keep_latest]]
    for p in latest_parsed:
        kept_parsed_ids.add(p["parsed_id"])

    # Walk parsed → raw_snapshot_id.
    kept_raw_ids: set[str] = set()
    for pid in kept_parsed_ids:
        p = ledger.get_parsed_snapshot(pid)
        if p is None:
            plan.refusals.append(
                f"parsed snapshot {pid} is referenced but not in ledger"
            )
            continue
        kept_raw_ids.add(p["raw_snapshot_id"])

    # Plus the latest N raw snapshots in their own right.
    all_raw = ledger._conn.execute(  # noqa: SLF001
        "SELECT * FROM raw_snapshots ORDER BY fetched_at DESC"
    ).fetchall()
    latest_raw = [dict(r) for r in all_raw[:keep_latest]]
    for r in latest_raw:
        kept_raw_ids.add(r["snapshot_id"])

    # Artifacts: keep all artifacts whose bundle is kept.
    all_artifacts = ledger.list_artifacts()
    kept_artifact_ids: set[str] = set()
    for art in all_artifacts:
        if art["bundle_id"] in kept_bundles_ids:
            kept_artifact_ids.add(art["artifact_id"])
    # Plus the latest N artifacts in their own right.
    for art in all_artifacts[:keep_latest]:
        kept_artifact_ids.add(art["artifact_id"])

    # ─── 2. Compute deletions ───
    for b in all_bundles:
        if b["bundle_id"] not in kept_bundles_ids:
            plan.bundles_to_delete.append(b)
    for p in [dict(r) for r in all_parsed]:
        if p["parsed_id"] not in kept_parsed_ids:
            plan.parsed_to_delete.append(p)
    for r in [dict(row) for row in all_raw]:
        if r["snapshot_id"] not in kept_raw_ids:
            plan.raw_to_delete.append(r)
    for art in all_artifacts:
        if art["artifact_id"] not in kept_artifact_ids:
            plan.artifacts_to_delete.append(art)

    plan.keep_referenced = {
        "bundles": sorted(kept_bundles_ids),
        "parsed": sorted(kept_parsed_ids),
        "raw": sorted(kept_raw_ids),
        "artifacts": sorted(kept_artifact_ids),
    }

    # ─── 3. Safety check: never delete the active bundle ───
    if active_bundle_id:
        for b in plan.bundles_to_delete:
            if b["bundle_id"] == active_bundle_id:
                plan.refusals.append(
                    f"refused: would delete active bundle "
                    f"{active_bundle_id}"
                )
                # Move it back into kept set (defence in depth).
                plan.bundles_to_delete = [
                    x for x in plan.bundles_to_delete
                    if x["bundle_id"] != active_bundle_id
                ]
    return plan


def apply_gc(
    workspace: Workspace, ledger: SyncLedger, plan: GCPlan,
) -> dict[str, int]:
    """Execute a GC plan. Removes files from disk and rows from ledger.

    Returns counts per kind for telemetry.
    """
    counts = {"artifacts": 0, "bundles": 0, "parsed": 0, "raw": 0}

    # Artifacts: delete tarball + .sha256 sidecar + ledger row.
    for art in plan.artifacts_to_delete:
        p = Path(art["storage_path"])
        if p.exists():
            p.unlink()
        sidecar = p.with_suffix(p.suffix + ".sha256")
        if sidecar.exists():
            sidecar.unlink()
        with ledger._conn:  # noqa: SLF001
            ledger._conn.execute(  # noqa: SLF001
                "DELETE FROM artifacts WHERE artifact_id=?",
                (art["artifact_id"],),
            )
        counts["artifacts"] += 1

    # Bundles: rmtree the dir + ledger row. (The active bundle is
    # already filtered out by plan_gc.)
    for b in plan.bundles_to_delete:
        d = Path(b["storage_path"])
        if d.exists():
            shutil.rmtree(d)
        with ledger._conn:  # noqa: SLF001
            ledger._conn.execute(  # noqa: SLF001
                "DELETE FROM built_bundles WHERE bundle_id=?",
                (b["bundle_id"],),
            )
        counts["bundles"] += 1

    # Parsed: rmtree + ledger row + matching diff rows.
    for p in plan.parsed_to_delete:
        d = Path(p["storage_path"])
        if d.exists():
            shutil.rmtree(d)
        with ledger._conn:  # noqa: SLF001
            ledger._conn.execute(  # noqa: SLF001
                "DELETE FROM diffs WHERE new_parsed_id=? OR old_parsed_id=?",
                (p["parsed_id"], p["parsed_id"]),
            )
            ledger._conn.execute(  # noqa: SLF001
                "DELETE FROM parsed_snapshots WHERE parsed_id=?",
                (p["parsed_id"],),
            )
        counts["parsed"] += 1

    # Raw: rmtree + ledger row.
    for r in plan.raw_to_delete:
        d = Path(r["storage_path"])
        if d.exists():
            shutil.rmtree(d)
        with ledger._conn:  # noqa: SLF001
            ledger._conn.execute(  # noqa: SLF001
                "DELETE FROM raw_snapshots WHERE snapshot_id=?",
                (r["snapshot_id"],),
            )
        counts["raw"] += 1

    return counts
