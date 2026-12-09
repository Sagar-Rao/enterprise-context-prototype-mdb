# Company Profile: Who We Are (SIMULATED for PoC)

Owner: Strategy Office · Last reviewed: 2026-10-01

## Who we are

We are an NBFC regulated by the RBI. We lend to retail and small-business customers through a branch network and digital partners. Every loan moves through the same chain of platforms: Sales Central → Credit Central → FCU → Ops Central.

## Business lines

* Retail unsecured: Personal Loan (PL) and UCL. Both run on a centralised operating model.
* Business lending: UBL (unsecured) and SCUBL (secured).
* Secured: Mortgages (HL, LAP) and MSME, run through branches.
* New: Gold Loan is planned and is the top FY27 growth bet (see strategy_fy27.md).

The full product list and the operating rules for each product are in product_catalogue.md.

## Platform map

* Sales Central (SC) sources leads, collects documents and resolves FCU queries.
* Credit Central (CC) underwrites and sanctions. After sanction it initiates FCU through CDS.
* FCU (Fraud Control Unit) runs document screening with LoanGuard, sampling, field verification through Prism and Agencies, and FCU Manager review.
* Ops Central (OC) disburses. For secured products, disbursement is blocked until FCU is complete.

## Principles

* Fraud control is a hard gate for secured lending. We never disburse a secured loan with FCU incomplete.
* Centralised models (PL, UCL) optimise turnaround time. Branch models (Mortgages, SCUBL, MSME) optimise local verification.
