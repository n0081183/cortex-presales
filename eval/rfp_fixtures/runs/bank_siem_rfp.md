# Batch report: bank_siem_rfp.docx

- Document ID: `doc_b926a1b3f6653ba3`
- Source format: `docx`
- Parsed at: 2026-05-17T15:41:45+00:00
- Batch ID: `batch_1129800282e143c1`
- Status: **verified**
- Page count: —
- OCR fallback used: no

## Summary

| support_kind | count |
|---|---:|
| bundle | 3 |
| inconclusive | 6 |
| **(total verified)** | **9** |

**Requires Cortex Domain Consultant review:** 6 / 9

## Per-requirement verdicts

### 1. Background

#### `req_2dac5dc1e269129f`  ·  `technical`  ·  `inconclusive` conf 0.00

> This RFP seeks consolidation onto a single platform providing native SIEM, native SOAR, and integrated UEBA across our global footprint.

_Source: paragraph index 3 · in section: 1. Background_

**Verdict:** `inconclusive` · confidence 0.000  · reason: `unresolved_terms`  · **DC review required**

> Requirement analyzed: This RFP seeks consolidation onto a single platform providing native SIEM, native SOAR, and integrated UEBA across our global footprint.
> Products in scope: xsiam, xdr, xsoar, xpanse, cortex_cloud, agentix
> Overall verdict: inconclusive (confidence 0.00)
> 
> NOTE: This recommendation requires Cortex Domain Consultant review before customer presentation.
> 
> Per-product findings:
>   xsiam: inconclusive (confidence 0.00)
>     Reason: unresolved domain terms: This RFP, SIEM
>   xdr: inconclusive (confidence 0.00)
>     Reason: unresolved domain terms: This RFP, SIEM
>   xsoar: inconclusive (confidence 0.00)
>     Reason: unresolved domain terms: This RFP, SIEM
>   xpanse: inconclusive (confidence 0.00)
>     Reason: unresolved domain terms: This RFP, SIEM
>   cortex_cloud: inconclusive (confidence 0.00)
>     Reason: unresolved domain terms: This RFP, SIEM
>   agentix: inconclusive (confidence 0.00)
>     Reason: unresolved domain terms: This RFP, SIEM

### 2. Technical Requirements > 2.1 Cortex XSIAM Core Capabilities

#### `req_ce77d37a491da895`  ·  `technical`  ·  `bundle` conf 0.85

> The system shall provide UEBA natively, without requiring a separate license or product.

_Source: paragraph index 6 · in section: 2. Technical Requirements > 2.1 Cortex XSIAM Core Capabilities_

**Verdict:** `bundle` · confidence 0.847

> Requirement analyzed: The system shall provide UEBA natively, without requiring a separate license or product.
> Products in scope: xsiam
> Overall verdict: bundle (confidence 0.85)
> 
> Per-product findings:
>   xsiam: bundle (confidence 0.85)
>     Evidence (2 citations):
>       - Cortex XSIAM natively supports UEBA out of the box. [https://docs-cortex.paloaltonetworks.com/r/xsiam_ueba]
>       - Cortex XSIAM includes SOAR playbooks in the standard subscription bundle. [https://docs-cortex.paloaltonetworks.com/r/xsiam_soar]

Citations:
- [`xsiam_ueba`](https://docs-cortex.paloaltonetworks.com/r/xsiam_ueba) — _Cortex XSIAM natively supports UEBA out of the box._
- [`xsiam_soar`](https://docs-cortex.paloaltonetworks.com/r/xsiam_soar) — _Cortex XSIAM includes SOAR playbooks in the standard subscription bundle._

#### `req_ec7570cac67fed40`  ·  `technical`  ·  `bundle` conf 0.86

> Cortex XSIAM must include SOAR playbooks in the standard subscription bundle.

_Source: paragraph index 7 · in section: 2. Technical Requirements > 2.1 Cortex XSIAM Core Capabilities_

**Verdict:** `bundle` · confidence 0.862

> Requirement analyzed: Cortex XSIAM must include SOAR playbooks in the standard subscription bundle.
> Products in scope: xsiam
> Overall verdict: bundle (confidence 0.86)
> 
> Per-product findings:
>   xsiam: bundle (confidence 0.86)
>     Evidence (2 citations):
>       - Cortex XSIAM includes SOAR playbooks in the standard subscription bundle. [https://docs-cortex.paloaltonetworks.com/r/xsiam_soar]
>       - Cortex XSIAM natively supports UEBA out of the box. [https://docs-cortex.paloaltonetworks.com/r/xsiam_ueba]

Citations:
- [`xsiam_soar`](https://docs-cortex.paloaltonetworks.com/r/xsiam_soar) — _Cortex XSIAM includes SOAR playbooks in the standard subscription bundle._
- [`xsiam_ueba`](https://docs-cortex.paloaltonetworks.com/r/xsiam_ueba) — _Cortex XSIAM natively supports UEBA out of the box._

### 2. Technical Requirements > 2.2 Detection Coverage

#### `req_8dc640fefe873fe6`  ·  `technical`  ·  `bundle` conf 0.86

> Cortex XSIAM shall support custom correlation rules expressible in a vendor-neutral query language.

_Source: paragraph index 12 · in section: 2. Technical Requirements > 2.2 Detection Coverage_

**Verdict:** `bundle` · confidence 0.857

> Requirement analyzed: Cortex XSIAM shall support custom correlation rules expressible in a vendor-neutral query language.
> Products in scope: xsiam
> Overall verdict: bundle (confidence 0.86)
> 
> Per-product findings:
>   xsiam: bundle (confidence 0.86)
>     Evidence (2 citations):
>       - Cortex XSIAM natively supports UEBA out of the box. [https://docs-cortex.paloaltonetworks.com/r/xsiam_ueba]
>       - Cortex XSIAM includes SOAR playbooks in the standard subscription bundle. [https://docs-cortex.paloaltonetworks.com/r/xsiam_soar]

Citations:
- [`xsiam_ueba`](https://docs-cortex.paloaltonetworks.com/r/xsiam_ueba) — _Cortex XSIAM natively supports UEBA out of the box._
- [`xsiam_soar`](https://docs-cortex.paloaltonetworks.com/r/xsiam_soar) — _Cortex XSIAM includes SOAR playbooks in the standard subscription bundle._

### 2. Technical Requirements > 2.3 Endpoint Integration

#### `req_8adcf8f482b3dc47`  ·  `technical`  ·  `inconclusive` conf 0.00

> The vendor's EDR product (Cortex XDR or equivalent) shall stream telemetry to the SIEM in real time.

_Source: paragraph index 15 · in section: 2. Technical Requirements > 2.3 Endpoint Integration_

**Verdict:** `inconclusive` · confidence 0.000  · reason: `unresolved_terms`  · **DC review required**

> Requirement analyzed: The vendor's EDR product (Cortex XDR or equivalent) shall stream telemetry to the SIEM in real time.
> Products in scope: xdr
> Overall verdict: inconclusive (confidence 0.00)
> 
> NOTE: This recommendation requires Cortex Domain Consultant review before customer presentation.
> 
> Per-product findings:
>   xdr: inconclusive (confidence 0.00)
>     Reason: unresolved domain terms: SIEM

### 2. Technical Requirements > 2.4 Capability and Tier Matrix

#### `req_276a0bf785bcc11f`  ·  `technical`  ·  `inconclusive` conf 0.00

> UEBA | Native | Native | Native

_Source: paragraph index 25 · in section: 2. Technical Requirements > 2.4 Capability and Tier Matrix_

**Verdict:** `inconclusive` · confidence 0.000  · reason: `unresolved_terms`  · **DC review required**

> Requirement analyzed: UEBA | Native | Native | Native
> Products in scope: xsiam, xdr, xsoar, xpanse, cortex_cloud, agentix
> Overall verdict: inconclusive (confidence 0.00)
> 
> NOTE: This recommendation requires Cortex Domain Consultant review before customer presentation.
> 
> Per-product findings:
>   xsiam: inconclusive (confidence 0.00)
>     Reason: unresolved domain terms: Native
>   xdr: inconclusive (confidence 0.00)
>     Reason: unresolved domain terms: Native
>   xsoar: inconclusive (confidence 0.00)
>     Reason: unresolved domain terms: Native
>   xpanse: inconclusive (confidence 0.00)
>     Reason: unresolved domain terms: Native
>   cortex_cloud: inconclusive (confidence 0.00)
>     Reason: unresolved domain terms: Native
>   agentix: inconclusive (confidence 0.00)
>     Reason: unresolved domain terms: Native

#### `req_a129a1fc0c479d92`  ·  `technical`  ·  `inconclusive` conf 0.00

> SOAR Playbooks | Native | Native | Native

_Source: paragraph index 26 · in section: 2. Technical Requirements > 2.4 Capability and Tier Matrix_

**Verdict:** `inconclusive` · confidence 0.000  · reason: `unresolved_terms`  · **DC review required**

> Requirement analyzed: SOAR Playbooks | Native | Native | Native
> Products in scope: xsiam, xdr, xsoar, xpanse, cortex_cloud, agentix
> Overall verdict: inconclusive (confidence 0.00)
> 
> NOTE: This recommendation requires Cortex Domain Consultant review before customer presentation.
> 
> Per-product findings:
>   xsiam: inconclusive (confidence 0.00)
>     Reason: unresolved domain terms: Playbooks, Native
>   xdr: inconclusive (confidence 0.00)
>     Reason: unresolved domain terms: Playbooks, Native
>   xsoar: inconclusive (confidence 0.00)
>     Reason: unresolved domain terms: Playbooks, Native
>   xpanse: inconclusive (confidence 0.00)
>     Reason: unresolved domain terms: Playbooks, Native
>   cortex_cloud: inconclusive (confidence 0.00)
>     Reason: unresolved domain terms: Playbooks, Native
>   agentix: inconclusive (confidence 0.00)
>     Reason: unresolved domain terms: Playbooks, Native

#### `req_374029e4a2ebc106`  ·  `technical`  ·  `inconclusive` conf 0.00

> EDR Integration | Add-on | Native | Native

_Source: paragraph index 27 · in section: 2. Technical Requirements > 2.4 Capability and Tier Matrix_

**Verdict:** `inconclusive` · confidence 0.000  · reason: `unresolved_terms`  · **DC review required**

> Requirement analyzed: EDR Integration | Add-on | Native | Native
> Products in scope: xsiam, xdr, xsoar, xpanse, cortex_cloud, agentix
> Overall verdict: inconclusive (confidence 0.00)
> 
> NOTE: This recommendation requires Cortex Domain Consultant review before customer presentation.
> 
> Per-product findings:
>   xsiam: inconclusive (confidence 0.00)
>     Reason: unresolved domain terms: Integration, Native
>   xdr: inconclusive (confidence 0.00)
>     Reason: unresolved domain terms: Integration, Native
>   xsoar: inconclusive (confidence 0.00)
>     Reason: unresolved domain terms: Integration, Native
>   xpanse: inconclusive (confidence 0.00)
>     Reason: unresolved domain terms: Integration, Native
>   cortex_cloud: inconclusive (confidence 0.00)
>     Reason: unresolved domain terms: Integration, Native
>   agentix: inconclusive (confidence 0.00)
>     Reason: unresolved domain terms: Integration, Native

### 3. Operational Requirements

#### `req_d9724e79713c55e2`  ·  `technical`  ·  `inconclusive` conf 0.00

> Cortex XSIAM shall expose REST and GraphQL APIs for all user-facing functionality.

_Source: paragraph index 27 · in section: 3. Operational Requirements_

**Verdict:** `inconclusive` · confidence 0.000  · reason: `unresolved_terms`  · **DC review required**

> Requirement analyzed: Cortex XSIAM shall expose REST and GraphQL APIs for all user-facing functionality.
> Products in scope: xsiam
> Overall verdict: inconclusive (confidence 0.00)
> 
> NOTE: This recommendation requires Cortex Domain Consultant review before customer presentation.
> 
> Per-product findings:
>   xsiam: inconclusive (confidence 0.00)
>     Reason: unresolved domain terms: REST


---
_Generated at 2026-05-17T15:41:45+00:00 by Cortex Presales BATCH mode._
