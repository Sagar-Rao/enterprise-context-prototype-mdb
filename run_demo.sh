#!/usr/bin/env bash
# Full customer demo against a real MongoDB (Atlas Local in Docker, or Atlas via MONGODB_URI).
# Usage: ./run_demo.sh          (pauses between scenarios; press Enter to continue)
#        POC_OFFLINE=1 ./run_demo.sh   same demo on the in-memory stand-in (no MongoDB)
#        NO_PAUSE=1 ./run_demo.sh      no pauses (rehearsal / CI)
set -euo pipefail
PY=${PYTHON:-python3}
cd "$(dirname "$0")"
pause() { echo; echo "==== $1"; [ "${NO_PAUSE:-0}" = "1" ] || read -r -p "[Enter] " _; }

$PY ingest.py --docs docs/v1 --as-of 2026-10-20 --reset | tail -4
[ "${POC_OFFLINE:-0}" = "1" ] || $PY setup_indexes.py
pause "Scenario 1: what breaks if the UCL 'Refer' manager-review rule changes?"
$PY demo.py impact status:refer
pause "Scenario 1b: impact of a Kafka topic change"
$PY demo.py impact SFDC_CREATE_FCU
pause "Scenario 4: CC vs CDS - same event, different producer"
$PY demo.py flows
pause "Scenario 5: integration hops with UNKNOWN transport"
$PY demo.py integration
pause "Scenario 3: Gold Loan gap report (v1)"
$PY demo.py gaps "Gold Loan"
pause "Scenario 2: bi-weekly change drop (v2). Start 'python watch.py' in another terminal first to see change streams"
$PY ingest.py --docs docs/v2 --as-of 2026-11-20
pause "Scenario 2b: what changed + impact"
$PY demo.py whatchanged
pause "Conflicts after v2"
$PY demo.py conflicts
pause "Scenario 3 (v2): Gold Loan is now PILOT - gaps are HIGH"
$PY demo.py gaps "Gold Loan"
pause "Scenario 6: docs vs code drift (topic rename)"
$PY demo.py integration
pause "Time travel: Gold Loan before / after"
$PY demo.py facts "Gold Loan" --as-of 2026-11-01
$PY demo.py facts "Gold Loan"
pause "GraphRAG: context pack for an LLM"
$PY demo.py ask "Which Agency statuses send a UCL case to FCU Manager review?"
