# FY27 Strategy and Roadmap (SIMULATED for PoC)

Owner: Strategy Office · Horizon: Apr 2026 – Mar 2027

## Where we are

We are an NBFC with six LIVE products (see product_catalogue.md). Fraud loss on secured products is within appetite. Turnaround time for PL and UCL is the main customer complaint.

## Initiatives

### Initiative: Gold Loan launch

Pilot Gold Loan in 20 branches in Q4 FY27, then scale. Sales Central needs a new gold-appraisal journey. Credit Central needs gold-specific underwriting. The FCU route, Sampler allocation and FCU Manager review triggers for Gold Loan are not yet defined. Ops Central needs same-day disbursement.

### Initiative: LoanGuard skip expansion

Extend ENABLE_FCU_LOGUARD_SKIP_FLOW (salaried, OKYC, ACCOUNT_AGGREGATOR statements) from PL to UCL to cut LoanGuard cost and turnaround time. This depends on fcu-service eligibility rules (EligibilityRuleEngine).

### Initiative: FCU Kafka reliability

Close INC-FCU-2026-0915 (Kafka ordering bug corrupting FCUSamplerCaseEntry). CC must add leadId as the partition key on CREDIT_CENTRAL_CREATE_FCUSAMPLER.

### Initiative: Faster FCU for centralised products

Reduce FCU Manager review load for UCL and PL. Under review in the FCU routing review (mom_fcu_routing_review_2026-10-15.txt).
