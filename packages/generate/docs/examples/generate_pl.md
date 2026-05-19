# Wygenerowane wymagania RFP

## Opis funkcjonalny

> Modernizacja SOC w średnim banku. Klient konsoliduje SIEM, SOAR i ochronę stacji końcowych na jednej platformie z UEBA. Ok. 3000 stacji, trzy regiony chmurowe.

## Rozpoznane produkty

`xsiam`, `cortex_cloud`

## Zaproponowane kategorie

`siem_capabilities`, `soar_automation`

## Podsumowanie

4 łącznie — 0 silne, 1 średnie, 3 słabe, 0 niezweryfikowane

## Wymagania

### gen_d82e0d99c10c8433  (🟡 moderate)

- **Kategoria**: `siem_capabilities` — **Funkcja**: `xdr_pro`
- **Treść**: System musi natywnie zapewniać XDR Pro.
- **Uzasadnienie**: Pochodzi z kategorii „siem_capabilities”, oparta na funkcji „xdr_pro”. VERIFY zwrócił 'inconclusive' — wymagana weryfikacja DC.
- **Mapowanie produktowe**: xsiam: native, cortex_cloud: missing
- **VERIFY**: `inconclusive` @ 0.47
- **Uwaga o ugruntowaniu**: verify hedged (inconclusive at 0.47) but citations were retrieved — DC review can decide
- **Cytaty**:
   - [xsiam_overview_pl/t8](https://docs-cortex.paloaltonetworks.com/r/xsiam_overview_pl) — “Cortex XSIAM natywnie zapewnia analitykę XDR Pro, wbudowaną w platformę.”
   - [xsiam_overview_pl/t5](https://docs-cortex.paloaltonetworks.com/r/xsiam_overview_pl) — “Cortex XSIAM natywnie zapewnia UEBA gotową do użycia.”

### gen_8f750c48c8fc155e  (🟠 weak)

- **Kategoria**: `siem_capabilities` — **Funkcja**: `xdr_pro`
- **Treść**: XDR Pro musi być dostępna bez konieczności doposażenia w produkty firm trzecich.
- **Uzasadnienie**: Pochodzi z kategorii „siem_capabilities”, oparta na funkcji „xdr_pro”. VERIFY zwrócił 'inconclusive' — wymagana weryfikacja DC.
- **Mapowanie produktowe**: xsiam: native, cortex_cloud: missing
- **VERIFY**: `inconclusive` @ 0.33
- **Uwaga o ugruntowaniu**: verify returned inconclusive
- **Cytaty**:
   - [xsiam_overview_pl/t8](https://docs-cortex.paloaltonetworks.com/r/xsiam_overview_pl) — “Cortex XSIAM natywnie zapewnia analitykę XDR Pro, wbudowaną w platformę.”

### gen_4b77e7c1b4505445  (🟠 weak)

- **Kategoria**: `soar_automation` — **Funkcja**: `soar_module`
- **Treść**: Rozwiązanie musi zapewniać Moduł SOAR do automatyzacji odpowiedzi na incydenty.
- **Uzasadnienie**: Pochodzi z kategorii „soar_automation”, oparta na funkcji „soar_module”. VERIFY zwrócił 'inconclusive' — wymagana weryfikacja DC.
- **Mapowanie produktowe**: xsiam: missing, cortex_cloud: missing
- **VERIFY**: `inconclusive` @ 0.05
- **Uwaga o ugruntowaniu**: verify returned inconclusive
- **Cytaty**:
   - [xsiam_overview_pl/t5](https://docs-cortex.paloaltonetworks.com/r/xsiam_overview_pl) — “Cortex XSIAM natywnie zapewnia UEBA gotową do użycia.”

### gen_5d938abbd5af9a80  (🟠 weak)

- **Kategoria**: `siem_capabilities` — **Funkcja**: `xdr_pro`
- **Treść**: Platforma musi obejmować XDR Pro jako funkcję rdzeniową.
- **Uzasadnienie**: Pochodzi z kategorii „siem_capabilities”, oparta na funkcji „xdr_pro”. VERIFY zwrócił 'inconclusive' — wymagana weryfikacja DC.
- **Mapowanie produktowe**: xsiam: native, cortex_cloud: missing
- **VERIFY**: `inconclusive` @ 0.34
- **Uwaga o ugruntowaniu**: verify returned inconclusive
- **Cytaty**:
   - [xsiam_overview_pl/t8](https://docs-cortex.paloaltonetworks.com/r/xsiam_overview_pl) — “Cortex XSIAM natywnie zapewnia analitykę XDR Pro, wbudowaną w platformę.”


## ⚠️ Wymaga walidacji przez Cortex DC

> This output was generated automatically and MUST be reviewed by a Cortex Domain Consultant before delivery to a customer.

_Run `0e1af2db814544db92a858037d648cff` · 2026-05-17T16:39:32.501761+00:00_
