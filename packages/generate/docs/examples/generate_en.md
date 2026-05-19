# Generated RFP Requirements

## Functional description

> SOC modernization for a mid-size bank. The customer is consolidating SIEM, SOAR and endpoint protection onto a single platform with UEBA and behavioral risk scoring. Roughly 5000 endpoints, three-region cloud footprint.

## Resolved products

`xsiam`, `xdr`

## Proposed categories

`siem_capabilities`, `soar_automation`, `analytics_ueba`, `endpoint_protection`

## Summary

8 total — 0 strong, 6 moderate, 2 weak, 0 unverifiable

## Requirements

### gen_6b6b3c997e3fc88d  (🟡 moderate)

- **Category**: `analytics_ueba` — **Capability**: `xdr_pro`
- **Text**: The system shall apply XDR Pro to detect anomalous user behavior.
- **Rationale**: Drawn from category 'analytics_ueba', anchored on capability 'xdr_pro'. VERIFY returned 'inconclusive' — DC review required.
- **Product mapping**: xsiam: native, xdr: missing
- **VERIFY**: `inconclusive` @ 0.44
- **Grounding note**: verify hedged (inconclusive at 0.44) but citations were retrieved — DC review can decide
- **Citations**:
   - [xsiam_overview/t3](https://docs-cortex.paloaltonetworks.com/r/xsiam_overview) — “Cortex XSIAM provides XDR Pro analytics natively, built in to the platform.”
   - [xsiam_overview/t4](https://docs-cortex.paloaltonetworks.com/r/xsiam_overview) — “Cortex XSIAM endpoint security supports XDR Pro out of the box.”
   - [xsiam_overview/t1](https://docs-cortex.paloaltonetworks.com/r/xsiam_overview) — “The XSIAM platform includes SOAR module playbooks bundled in the standard subscription.”
   - [xsiam_overview/t0](https://docs-cortex.paloaltonetworks.com/r/xsiam_overview) — “Cortex XSIAM natively provides UEBA out of the box.”

### gen_a96493513cdf750b  (🟡 moderate)

- **Category**: `endpoint_protection` — **Capability**: `xdr_pro`
- **Text**: Endpoint security shall include XDR Pro without separate licensing.
- **Rationale**: Drawn from category 'endpoint_protection', anchored on capability 'xdr_pro'. VERIFY returned 'inconclusive' — DC review required.
- **Product mapping**: xsiam: native, xdr: missing
- **VERIFY**: `inconclusive` @ 0.47
- **Grounding note**: verify hedged (inconclusive at 0.47) but citations were retrieved — DC review can decide
- **Citations**:
   - [xsiam_overview/t4](https://docs-cortex.paloaltonetworks.com/r/xsiam_overview) — “Cortex XSIAM endpoint security supports XDR Pro out of the box.”
   - [xsiam_overview/t3](https://docs-cortex.paloaltonetworks.com/r/xsiam_overview) — “Cortex XSIAM provides XDR Pro analytics natively, built in to the platform.”

### gen_92e3438e0f19f6fb  (🟡 moderate)

- **Category**: `siem_capabilities` — **Capability**: `xdr_pro`
- **Text**: The platform shall include XDR Pro as a core feature.
- **Rationale**: Drawn from category 'siem_capabilities', anchored on capability 'xdr_pro'. VERIFY returned 'inconclusive' — DC review required.
- **Product mapping**: xsiam: native, xdr: missing
- **VERIFY**: `inconclusive` @ 0.44
- **Grounding note**: verify hedged (inconclusive at 0.44) but citations were retrieved — DC review can decide
- **Citations**:
   - [xsiam_overview/t3](https://docs-cortex.paloaltonetworks.com/r/xsiam_overview) — “Cortex XSIAM provides XDR Pro analytics natively, built in to the platform.”
   - [xsiam_overview/t4](https://docs-cortex.paloaltonetworks.com/r/xsiam_overview) — “Cortex XSIAM endpoint security supports XDR Pro out of the box.”
   - [xsiam_overview/t1](https://docs-cortex.paloaltonetworks.com/r/xsiam_overview) — “The XSIAM platform includes SOAR module playbooks bundled in the standard subscription.”
   - [xsiam_overview/t0](https://docs-cortex.paloaltonetworks.com/r/xsiam_overview) — “Cortex XSIAM natively provides UEBA out of the box.”

### gen_65d32c77540727bb  (🟡 moderate)

- **Category**: `soar_automation` — **Capability**: `soar_module`
- **Text**: The solution shall provide SOAR module for incident response automation.
- **Rationale**: Drawn from category 'soar_automation', anchored on capability 'soar_module'. VERIFY returned 'inconclusive' — DC review required.
- **Product mapping**: xsiam: native, xdr: missing
- **VERIFY**: `inconclusive` @ 0.44
- **Grounding note**: verify hedged (inconclusive at 0.44) but citations were retrieved — DC review can decide
- **Citations**:
   - [xsiam_overview/t1](https://docs-cortex.paloaltonetworks.com/r/xsiam_overview) — “The XSIAM platform includes SOAR module playbooks bundled in the standard subscription.”
   - [xsiam_overview/t0](https://docs-cortex.paloaltonetworks.com/r/xsiam_overview) — “Cortex XSIAM natively provides UEBA out of the box.”
   - [xsiam_overview/t4](https://docs-cortex.paloaltonetworks.com/r/xsiam_overview) — “Cortex XSIAM endpoint security supports XDR Pro out of the box.”
   - [xsiam_overview/t3](https://docs-cortex.paloaltonetworks.com/r/xsiam_overview) — “Cortex XSIAM provides XDR Pro analytics natively, built in to the platform.”

### gen_a4789f335bb8a0ca  (🟡 moderate)

- **Category**: `siem_capabilities` — **Capability**: `xdr_pro`
- **Text**: XDR Pro shall be available without requiring third-party add-ons.
- **Rationale**: Drawn from category 'siem_capabilities', anchored on capability 'xdr_pro'. VERIFY returned 'inconclusive' — DC review required.
- **Product mapping**: xsiam: native, xdr: missing
- **VERIFY**: `inconclusive` @ 0.47
- **Grounding note**: verify hedged (inconclusive at 0.47) but citations were retrieved — DC review can decide
- **Citations**:
   - [xsiam_overview/t4](https://docs-cortex.paloaltonetworks.com/r/xsiam_overview) — “Cortex XSIAM endpoint security supports XDR Pro out of the box.”
   - [xsiam_overview/t3](https://docs-cortex.paloaltonetworks.com/r/xsiam_overview) — “Cortex XSIAM provides XDR Pro analytics natively, built in to the platform.”

### gen_df85f7d4ab7ed71a  (🟡 moderate)

- **Category**: `siem_capabilities` — **Capability**: `xdr_pro`
- **Text**: The system shall provide XDR Pro natively.
- **Rationale**: Drawn from category 'siem_capabilities', anchored on capability 'xdr_pro'. VERIFY returned 'inconclusive' — DC review required.
- **Product mapping**: xsiam: native, xdr: missing
- **VERIFY**: `inconclusive` @ 0.45
- **Grounding note**: verify hedged (inconclusive at 0.45) but citations were retrieved — DC review can decide
- **Citations**:
   - [xsiam_overview/t3](https://docs-cortex.paloaltonetworks.com/r/xsiam_overview) — “Cortex XSIAM provides XDR Pro analytics natively, built in to the platform.”
   - [xsiam_overview/t4](https://docs-cortex.paloaltonetworks.com/r/xsiam_overview) — “Cortex XSIAM endpoint security supports XDR Pro out of the box.”
   - [xsiam_overview/t0](https://docs-cortex.paloaltonetworks.com/r/xsiam_overview) — “Cortex XSIAM natively provides UEBA out of the box.”
   - [xsiam_overview/t1](https://docs-cortex.paloaltonetworks.com/r/xsiam_overview) — “The XSIAM platform includes SOAR module playbooks bundled in the standard subscription.”

### gen_e67099bb22992521  (🟠 weak)

- **Category**: `custom:multi-tenant deployment` — **Capability**: `custom_unmapped`
- **Text**: The solution shall support the following area: multi-tenant deployment.
- **Rationale**: User-supplied free-text category ('multi-tenant deployment'). No matching ontology capability — DC must verify and refine.
- **Product mapping**: —
- **VERIFY**: —
- **Grounding note**: user-supplied custom category, no catalog match
- **Citations**: (no citations — weakly grounded)

### gen_77b134985f09e15d  (🟠 weak)

- **Category**: `custom:FedRAMP compliance` — **Capability**: `custom_unmapped`
- **Text**: The solution shall support the following area: FedRAMP compliance.
- **Rationale**: User-supplied free-text category ('FedRAMP compliance'). No matching ontology capability — DC must verify and refine.
- **Product mapping**: —
- **VERIFY**: —
- **Grounding note**: user-supplied custom category, no catalog match
- **Citations**: (no citations — weakly grounded)


## Alternative options — comparison

| Option | Coverage | Gap | Confidence | Notes |
| --- | ---: | ---: | ---: | --- |
| XSIAM standalone ⭐ | 100% | 0% | 0.91 | 6/6 requirements covered by this option. |
| XDR + XSOAR bundle | 0% | 100% | 0.00 | 0/6 requirements covered by this option. |

**Recommendation**: Option 'XSIAM standalone' covers 100% of requirements at mean confidence 0.91. Alternative 'XDR + XSOAR bundle' achieves 0% coverage at 0.00. Final choice requires Cortex DC validation.


## ⚠️ Requires Cortex Domain Consultant validation

> This output was generated automatically and MUST be reviewed by a Cortex Domain Consultant before delivery to a customer.

_Run `caab85a72a1b4b62ac5f6fe875e6fce6` · 2026-05-17T16:39:31.922287+00:00_
