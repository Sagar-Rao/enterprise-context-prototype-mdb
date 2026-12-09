# Postmortem: INC-FCU-2026-0915 FCUSamplerCaseEntry status corruption (SIMULATED for PoC)

Severity: SEV-2 · Date: 2026-09-15 · Status: Fix in progress

## Summary

CCOS published CREDIT_CENTRAL_CREATE_FCUSAMPLER and CREDIT_CENTRAL_UPDATES without leadId as the Kafka key. fcu-dashboard-service processed events for the same lead concurrently (CompletableFuture.runAsync). This overwrote FCUSamplerCaseEntry caseStatus. Some PL and UCL cases showed SAMPLER_SUBMITTED while still in the Sampler tray.

## Impact

* 312 cases needed manual correction by the FCU Manager.
* Ops Central disbursement for 41 secured cases was delayed, because the FCU gate read a stale status.

## Fix (4 pillars)

1. P1: CC (ccos-service) adds leadId as the partition key.
2. P2: fcu-dashboard-service removes CompletableFuture.runAsync and adds a DLT, audited in the fcu_kafka_dlt_audit collection.
3. P3: Redisson RLock per leadId.
4. P4: @Version on FCUSamplerCaseEntry plus an idempotency guard.

## Related

fcu_Manager.yaml (integrationHops), credit_central.yaml (FCU initiation), strategy_fy27.md (FCU Kafka reliability initiative).
