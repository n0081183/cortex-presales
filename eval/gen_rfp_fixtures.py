"""Wave F item 3: synthesized RFP fixtures.

Generates 3 fixtures at eval/rfp_fixtures/ representing realistic
RFP shapes:

  - bank_siem_rfp.docx      — large-financial-services SIEM RFP with
                              capability/tier matrix, multi-section
                              technical requirements, commercial sections
  - gov_infosec_rfp.docx    — public-sector security platform RFP with
                              mixed-product references and procurement
                              boilerplate
  - midsize_endpoint.pdf    — mid-size company endpoint protection RFP,
                              rendered as PDF (forces the pdfplumber
                              extraction path through real content)

These are SYNTHETIC — no real customer data — but use realistic
language patterns drawn from published presales templates. The goal
is to surface failure modes the gold/probe sets weren't designed
to catch.

To regenerate:  python -m eval.gen_rfp_fixtures
"""
from __future__ import annotations

import sys
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import (
    PageBreak, Paragraph, SimpleDocTemplate, Spacer,
    Table as RLTable, TableStyle,
)


REPO_ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = REPO_ROOT / "eval" / "rfp_fixtures"


# ─── Fixture 1: bank SIEM RFP (DOCX) ──────────────────────────────


def build_bank_siem_rfp() -> Path:
    """Large-FS firm RFP for SIEM/SOAR consolidation. Heavy on
    capability/tier matrix style and explicit XSIAM/XSOAR mentions."""
    d = Document()
    d.add_heading("Request for Proposal — SIEM and SOAR consolidation", 0)
    p = d.add_paragraph(
        "Issued by Treasury Bank N.A.  Response deadline: 2026-08-15.  "
        "Confidential."
    )
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER

    d.add_heading("1. Background", level=1)
    d.add_paragraph(
        "Treasury Bank operates two parallel detection-and-response "
        "stacks. This RFP seeks consolidation onto a single platform "
        "providing native SIEM, native SOAR, and integrated UEBA "
        "across our global footprint."
    )

    d.add_heading("2. Technical Requirements", level=1)

    d.add_heading("2.1 Cortex XSIAM Core Capabilities", level=2)
    d.add_paragraph(
        "The system shall provide UEBA natively, without requiring a "
        "separate license or product."
    )
    d.add_paragraph(
        "Cortex XSIAM must include SOAR playbooks in the standard "
        "subscription bundle."
    )
    d.add_paragraph(
        "The platform shall ingest 50 TB of log volume per day with "
        "sub-second search latency on the most recent 30 days."
    )
    d.add_paragraph(
        "The system shall integrate natively with Active Directory, "
        "Okta, and AWS CloudTrail."
    )

    d.add_heading("2.2 Detection Coverage", level=2)
    d.add_paragraph(
        "The platform shall provide detection content mapped to the "
        "MITRE ATT&CK framework, with coverage for at least 80% of "
        "Enterprise techniques."
    )
    d.add_paragraph(
        "Cortex XSIAM shall support custom correlation rules expressible "
        "in a vendor-neutral query language."
    )
    d.add_paragraph(
        "The system shall support automated tuning of detection "
        "thresholds based on historical false-positive rates."
    )

    d.add_heading("2.3 Endpoint Integration", level=2)
    d.add_paragraph(
        "The vendor's EDR product (Cortex XDR or equivalent) shall "
        "stream telemetry to the SIEM in real time."
    )
    d.add_paragraph("Supported endpoint platforms:")
    for plat in ["Windows 10 22H2 and later", "Windows 11",
                 "macOS 13 Ventura and later", "Red Hat Enterprise Linux 8/9",
                 "Ubuntu 22.04 LTS"]:
        d.add_paragraph(plat, style="List Bullet")

    d.add_heading("2.4 Capability and Tier Matrix", level=2)
    d.add_paragraph(
        "The following matrix indicates which capabilities must be "
        "included in the proposed solution at each tier:"
    )
    t = d.add_table(rows=6, cols=4)
    t.style = "Table Grid"
    headers = ["Capability", "Standard", "Advanced", "Enterprise"]
    for i, h in enumerate(headers):
        t.rows[0].cells[i].text = h
    data = [
        ["UEBA",            "Native",        "Native",     "Native"],
        ["SOAR Playbooks",  "Native",        "Native",     "Native"],
        ["EDR Integration", "Add-on",        "Native",     "Native"],
        ["Threat Intel",    "Basic feed",    "Premium",    "Premium + custom"],
        ["Multi-tenancy",   "Not required",  "Optional",   "Required"],
    ]
    for ri, row in enumerate(data, start=1):
        for ci, val in enumerate(row):
            t.rows[ri].cells[ci].text = val

    d.add_heading("3. Operational Requirements", level=1)
    d.add_paragraph(
        "The platform shall provide a multi-tenant deployment option "
        "for our subsidiaries."
    )
    d.add_paragraph(
        "Cortex XSIAM shall expose REST and GraphQL APIs for all "
        "user-facing functionality."
    )
    d.add_paragraph(
        "The system shall support FedRAMP Moderate accreditation."
    )

    d.add_heading("4. Commercial Terms", level=1)
    d.add_paragraph(
        "Supplier shall provide 24x7 phone support and a 99.9% "
        "uptime SLA."
    )
    d.add_paragraph(
        "Invoicing shall be quarterly in arrears."
    )
    d.add_paragraph(
        "Warranty shall extend to 3 years from the initial deployment "
        "date."
    )
    d.add_paragraph(
        "Termination for convenience shall require 90 days notice."
    )

    d.add_heading("5. Vendor Information", level=1)
    d.add_paragraph(
        "Vendor shall provide three customer references in the "
        "financial services sector."
    )
    d.add_paragraph(
        "Vendor shall disclose any subcontracting arrangements."
    )

    path = OUT_DIR / "bank_siem_rfp.docx"
    d.save(str(path))
    return path


# ─── Fixture 2: government infosec RFP (DOCX) ─────────────────────


def build_gov_infosec_rfp() -> Path:
    """Public-sector RFP — mixed product references (Cortex + competitor
    names), heavy procurement boilerplate, language designed to stress
    the capability-mismatch gate."""
    d = Document()
    d.add_heading("Solicitation No. CYBER-2026-007", 0)
    d.add_paragraph(
        "Federal Cybersecurity Agency — Acquisition Office.  "
        "Synopsis: Enterprise XDR and SOAR platform."
    )

    d.add_heading("Section A — Statement of Work", level=1)
    d.add_paragraph(
        "The Agency requires an enterprise-grade extended detection "
        "and response (XDR) platform to replace the existing SIEM, "
        "with native SOAR capabilities and integration with our "
        "existing ticketing and IdP systems."
    )

    d.add_heading("Section B — Mandatory Requirements", level=1)

    d.add_heading("B.1 Detection and Response", level=2)
    d.add_paragraph(
        "Offered solution shall provide a unified investigation "
        "workbench combining endpoint, network, and identity telemetry."
    )
    d.add_paragraph(
        "Solution shall support investigation across at least 90 days "
        "of historical data without separate cold-storage retrieval."
    )

    d.add_heading("B.2 Cortex XDR Specifics", level=2)
    d.add_paragraph(
        "Cortex XDR shall provide endpoint isolation capability "
        "triggerable from a SOAR playbook within 30 seconds."
    )
    d.add_paragraph(
        "The agent shall be supported on FIPS 140-2 validated "
        "cryptographic modules."
    )
    d.add_paragraph(
        "Cortex XDR must include behavioural analytics (UEBA) for "
        "endpoint user accounts."
    )

    d.add_heading("B.3 Automation and Orchestration", level=2)
    d.add_paragraph(
        "The platform shall provide visual playbook authoring with "
        "version control."
    )
    d.add_paragraph(
        "Cortex XSOAR shall be the preferred orchestration engine; "
        "alternative engines may be proposed if functionally "
        "equivalent."
    )
    d.add_paragraph(
        "The solution shall support automated case enrichment from "
        "at least 50 commercial threat-intel feeds."
    )

    d.add_heading("B.4 Compliance and Certification", level=2)
    d.add_paragraph(
        "Solution shall be deployed on a FedRAMP High authorized "
        "environment."
    )
    d.add_paragraph(
        "Vendor shall hold a current SOC 2 Type II attestation."
    )
    d.add_paragraph(
        "All cryptographic operations shall use FIPS 140-3 modules "
        "where available."
    )

    d.add_heading("Section C — Pricing", level=1)
    d.add_paragraph(
        "Offeror shall provide firm-fixed pricing for a 3-year period "
        "of performance with two 1-year option periods."
    )
    d.add_paragraph(
        "Pricing shall be expressed on a per-endpoint basis with "
        "volume tiers."
    )
    d.add_paragraph(
        "Travel costs are not separately reimbursable."
    )

    d.add_heading("Section D — Evaluation Criteria", level=1)
    d.add_paragraph(
        "Technical merit (60%), past performance (25%), price (15%)."
    )
    d.add_paragraph(
        "Best-value tradeoff applies."
    )

    path = OUT_DIR / "gov_infosec_rfp.docx"
    d.save(str(path))
    return path


# ─── Fixture 3: midsize endpoint RFP (PDF, ~100 requirements) ─────


def build_midsize_endpoint_pdf() -> Path:
    """Mid-size firm RFP for endpoint protection.

    Volume target: 100+ requirements (item 5 needs this for memory
    profiling). Generated by enumerating realistic endpoint
    requirement templates across sections.
    """
    path = OUT_DIR / "midsize_endpoint.pdf"
    doc = SimpleDocTemplate(str(path), pagesize=letter)
    styles = getSampleStyleSheet()
    story = []

    story.append(Paragraph(
        "RFP — Endpoint Detection and Response Platform",
        styles["Title"],
    ))
    story.append(Paragraph(
        "Acme Manufacturing Co. — IT Security",
        styles["Heading2"],
    ))
    story.append(Spacer(1, 12))

    # Section 1: Platform Coverage (multiple bullet lists)
    story.append(Paragraph("1. Platform Coverage", styles["Heading1"]))
    story.append(Paragraph(
        "The proposed solution shall support agent deployment on the "
        "following operating systems:",
        styles["BodyText"],
    ))
    platforms = [
        "Windows 10 21H2 LTSC", "Windows 10 22H2",
        "Windows 11 21H2", "Windows 11 23H2",
        "Windows Server 2019", "Windows Server 2022",
        "macOS 13 Ventura", "macOS 14 Sonoma",
        "RHEL 8.10", "RHEL 9.4",
        "Ubuntu 20.04 LTS", "Ubuntu 22.04 LTS",
        "Amazon Linux 2", "Amazon Linux 2023",
    ]
    for p in platforms:
        story.append(Paragraph("• " + p, styles["BodyText"]))
    story.append(Spacer(1, 12))

    # Section 2: Cortex XDR Requirements (varied phrasing)
    story.append(Paragraph("2. Cortex XDR Capabilities", styles["Heading1"]))
    xdr_reqs = [
        "The system shall provide real-time process behavioural analysis.",
        "Cortex XDR shall detect fileless malware execution.",
        "The platform shall identify lateral movement attempts within "
        "the corporate network.",
        "The system shall provide automated remediation for known "
        "high-confidence threats.",
        "Cortex XDR must support EDR-style detection across containers "
        "and Kubernetes pods.",
        "The agent shall consume less than 200 MB of resident memory "
        "in steady state.",
        "Cortex XDR shall provide MITRE ATT&CK technique mapping for "
        "every triggered alert.",
        "The platform shall integrate with our SIEM via syslog or HTTPS.",
        "Cortex XDR shall support DLP capabilities for sensitive file "
        "movement.",
        "The system shall provide forensic evidence collection without "
        "requiring re-imaging the endpoint.",
        "Cortex XDR must include UEBA scoring per user account.",
        "The platform shall expose REST APIs for case management.",
        "Cortex XDR shall support custom YARA rule deployment.",
        "The system shall provide network traffic analysis (NTA) for "
        "endpoint-originated flows.",
    ]
    for r in xdr_reqs:
        story.append(Paragraph("- " + r, styles["BodyText"]))
    story.append(Spacer(1, 12))

    story.append(PageBreak())

    # Section 3: Detection content (table)
    story.append(Paragraph("3. Detection Content", styles["Heading1"]))
    story.append(Paragraph(
        "The following minimum coverage of MITRE ATT&CK tactics is "
        "required:",
        styles["BodyText"],
    ))
    tbl = RLTable([
        ["Tactic", "Technique Count", "Native?", "Confidence"],
        ["Initial Access", "12", "Yes", "High"],
        ["Execution", "20", "Yes", "High"],
        ["Persistence", "15", "Yes", "Medium"],
        ["Privilege Escalation", "18", "Yes", "High"],
        ["Defense Evasion", "30", "Partial", "Medium"],
        ["Credential Access", "16", "Yes", "High"],
        ["Discovery", "22", "Yes", "Medium"],
        ["Lateral Movement", "10", "Yes", "High"],
        ["Collection", "8", "Yes", "Medium"],
        ["Exfiltration", "9", "Yes", "Medium"],
        ["Impact", "12", "Partial", "Medium"],
    ])
    tbl.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
    ]))
    story.append(tbl)
    story.append(Spacer(1, 12))

    # Section 4: Integration Requirements (more reqs)
    story.append(Paragraph("4. Integration Requirements", styles["Heading1"]))
    int_reqs = [
        "Cortex XDR shall integrate with Cortex XSOAR via native "
        "bidirectional connector.",
        "The solution shall integrate with our existing Splunk SIEM.",
        "Integration with ServiceNow ITSM shall support automated "
        "ticket creation.",
        "Cortex XDR shall integrate with Okta for endpoint user "
        "context enrichment.",
        "The platform shall support webhook-based outbound notifications.",
        "Integration with AWS GuardDuty shall provide cross-platform "
        "correlation.",
        "Cortex XDR shall integrate with Microsoft Sentinel via "
        "Azure Logic Apps.",
        "The system shall support SAML 2.0 SSO via our IdP.",
        "Cortex XDR shall integrate with our SOAR via standard REST APIs.",
        "Integration with the JIRA ITSM platform is required.",
    ]
    for r in int_reqs:
        story.append(Paragraph("- " + r, styles["BodyText"]))
    story.append(Spacer(1, 12))

    story.append(PageBreak())

    # Section 5: Operations (more reqs)
    story.append(Paragraph("5. Operational Requirements", styles["Heading1"]))
    ops_reqs = [
        "The platform shall provide a multi-tenant deployment option.",
        "Cortex XDR shall support role-based access control with at "
        "least 8 distinct roles.",
        "The system shall log all administrative actions to an "
        "immutable audit trail.",
        "Cortex XDR shall support data residency in EU regions.",
        "The platform shall provide a customer-facing API health "
        "endpoint with 99.9% availability.",
        "The system shall support automatic agent self-update with "
        "rollback capability.",
        "Cortex XDR shall provide a sandbox environment for playbook "
        "testing.",
        "The platform shall support custom dashboard creation with "
        "drag-and-drop widgets.",
        "Cortex XDR shall provide alerting via email, SMS, and Slack.",
        "The system shall support automated case assignment based on "
        "alert metadata.",
        "Cortex XDR shall support investigation graph visualization.",
        "The platform shall provide forensic timeline reconstruction "
        "for the last 90 days.",
        "Cortex XDR shall support automated containment of compromised "
        "endpoints.",
        "The system shall provide threat intelligence enrichment from "
        "premium feeds.",
        "Cortex XDR shall integrate with VirusTotal for file hash "
        "lookups.",
    ]
    for r in ops_reqs:
        story.append(Paragraph("- " + r, styles["BodyText"]))
    story.append(Spacer(1, 12))

    # Section 6: Reporting (more reqs)
    story.append(Paragraph("6. Reporting", styles["Heading1"]))
    rep_reqs = [
        "The platform shall provide pre-built reports for SOC 2 audits.",
        "Cortex XDR shall support custom report scheduling.",
        "The system shall export reports in PDF, XLSX, and CSV formats.",
        "Cortex XDR shall provide executive-summary dashboards.",
        "The platform shall provide MTTR (mean time to respond) "
        "tracking per incident type.",
        "The system shall support compliance reporting for PCI DSS, "
        "HIPAA, and ISO 27001.",
        "Cortex XDR shall provide per-user activity reports.",
        "The platform shall support custom KPI tracking.",
        "Cortex XDR shall integrate with Tableau for advanced analytics.",
        "The system shall provide a weekly threat-landscape summary "
        "report.",
    ]
    for r in rep_reqs:
        story.append(Paragraph("- " + r, styles["BodyText"]))
    story.append(Spacer(1, 12))

    # Section 7: Commercial (mixed in to keep classifier honest)
    story.append(Paragraph("7. Commercial Terms", styles["Heading1"]))
    com = [
        "Pricing shall be expressed per-endpoint with no minimum.",
        "Vendor shall provide 24x7 phone support.",
        "Warranty shall extend 36 months from go-live.",
        "Payment terms shall be net 60 days.",
        "Termination for convenience shall require 60 days notice.",
        "Vendor shall maintain professional liability insurance of "
        "$10M minimum.",
        "Force majeure clauses shall apply per industry standard.",
        "Volume discount tiers shall apply at 1000, 5000, and 10000 "
        "endpoint thresholds.",
    ]
    for r in com:
        story.append(Paragraph("- " + r, styles["BodyText"]))

    doc.build(story)
    return path


# ─── Main ─────────────────────────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    a = build_bank_siem_rfp()
    print(f"  wrote {a}  ({a.stat().st_size // 1024} KB)")
    b = build_gov_infosec_rfp()
    print(f"  wrote {b}  ({b.stat().st_size // 1024} KB)")
    c = build_midsize_endpoint_pdf()
    print(f"  wrote {c}  ({c.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
