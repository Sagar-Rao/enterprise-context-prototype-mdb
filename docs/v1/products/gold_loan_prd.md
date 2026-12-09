# PRD: Gold Loan (SIMULATED for PoC)

Owner: Product Office, New Products · Status: Draft v0.3 · Initiative: Gold Loan launch (strategy_fy27.md)

## Problem

Customers want quick, small-ticket secured credit. Today we have no Gold Loan product. Competitor NBFCs disburse gold loans within the same day.

## Scope of the pilot

* 20 branches, ticket size 25k to 5L, tenure up to 12 months.
* Gold Loan is a secured product, so the Ops Central disbursement gate applies: FCU must be complete before disbursement.

## Journey (draft)

1. Sales Central: new gold-appraisal step. The appraiser records purity and weight and uploads the appraisal certificate and photos.
2. Credit Central: gold-specific policy (LTV of 75% or less). Sanction through CDS as usual. FCU is then initiated with SFDC_CREATE_FCU.
3. FCU: route to be decided. LoanGuard does not screen gold appraisal certificates today. Sampler allocation and FCU Manager review triggers are not defined.
4. Ops Central: same-day disbursement once the FCU status is complete.

## Dependencies

* LEO: gold-specific triggers (purity and weight anomalies) are not built.
* Prism: branch Agencies need a gold re-verification checklist.

## Open questions

* Which FCU route: LoanGuard + Prism, or Prism only?
* Branch-mapped Sampler, or common queue?
* Which Agency statuses send a Gold Loan case to FCU Manager review?
