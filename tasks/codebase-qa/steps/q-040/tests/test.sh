#!/bin/bash
set -euo pipefail
python3 /opt/qa/qa.py write-reference 40
if [ -s /app/answer.json ]; then
    rewardkit /tests
else
    echo "no /app/answer.json; reward 0 without calling the judge"
    printf '{"correctness": 0.0, "reward": 0.0}\n' > /logs/verifier/reward.json
fi
python3 /opt/qa/qa.py costs
