# Product Catalogue and Operating Rules (SIMULATED for PoC)

Owner: Product Office · Version: 2026-10 · Status: approved

This catalogue is the business master for product rules. FCU, CC and OC specs must stay consistent with it.
Note: the scheme-code column is a simulated mapping for the PoC. Confirm with the customer.

## Product rules

| Product | Lifecycle | Secured | Scheme codes | FCU route | Sampler allocation | Manager review on |
|---|---|---|---|---|---|---|
| PL | LIVE | No | PLSA | LoanGuard + Prism | Common queue | Suspect Fraud, Negative, Refer |
| UCL | LIVE | No | SCUCL | LoanGuard + Prism | Common queue | Suspect Fraud, Negative, Refer |
| UBL | LIVE | No | - | LoanGuard + Prism | TBD | Suspect Fraud |
| SCUBL | LIVE | Yes | SCUBL | Prism only | Branch-mapped | TBD |
| MSME | LIVE | Yes | - | LoanGuard + Prism | Branch-mapped | TBD |
| Mortgages | LIVE | Yes | LADSSA | LoanGuard + Prism | Branch-mapped | Suspect Fraud |
| Gold Loan | PLANNED | Yes | - | TBD | TBD | TBD |

## Notes

* "TBD" means the rule is not yet decided. The context layer reports these as gaps.
* The LoanGuard skip (ENABLE_FCU_LOGUARD_SKIP_FLOW) is live for PL only. Extending it to UCL is an FY27 initiative.
