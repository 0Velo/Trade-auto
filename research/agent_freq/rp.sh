#!/bin/sh
# rp.sh NAME FROM TO  → cfg_NAME.json 로 리플레이, rp_NAME.log
cd /home/user/bitback-signal/results/agent_freq
/home/user/bitback-signal/bbot/target/release/vanta replay cfg_$1.json --data /home/user/bitback-signal/data --from $2 --to $3 > rp_$1.log 2>&1
python3 /home/user/bitback-signal/research/agent_freq/rpstat.py rp_$1.db $2 $3 >> rp_$1.log
