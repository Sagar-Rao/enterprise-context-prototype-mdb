# Mortgages End-to-End Journey (HL / LAP) (SIMULATED for PoC)

Owner: Mortgages Business · Last reviewed: 2026-09-30

## Login and verification

Sales Central logs the Mortgages lead in and collects KYC, income and property documents. Legal and technical verification of the property runs in parallel.

## Sanction

Credit Central underwrites. After sanction, CDS publishes SFDC_CREATE_FCU and fcu-service runs LoanGuard, then Prism.

## FCU for Mortgages

* Sampler allocation is branch-mapped: the case goes automatically to the FCU Sampler mapped to the branch.
* Documents tagged Sampled go to the branch Agency for field verification.
* For Mortgages, only Suspect Fraud cases go to FCU Manager review. Negative, Refer and Positive complete without manager review (see fcu_Manager.yaml).

## Disbursement

Ops Central blocks disbursement until FCU is complete (Disbursement Gate in ops_central.yaml).
