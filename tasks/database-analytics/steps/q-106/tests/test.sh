#!/bin/bash
set -euo pipefail
python3 /opt/f1/f1.py claim-step 106
rewardkit /tests
python3 /opt/f1/f1.py costs
