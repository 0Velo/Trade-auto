"""정보용 (선정에 안 씀): 같은 청산을 무작위 진입에 적용한 기준선. 트레일링 시뮬 편향 크기 확인용."""
import sys
sys.path.insert(0, '/home/user/bitback-signal/research/agent_short')
from lib import Data, PERIODS, run_trades, tstats
D = Data()
EX = {'F1/F2 trail15/5 stop50 168h': dict(ts=15, tg=5, stop=50, mh=168), 'F3 tp15 stop70 24h': dict(tp=15, stop=70, mh=24)}
out = []
for name, ex in EX.items():
    for per in PERIODS:
        r = {}
        for lab, cfg in [('short_btcweak_4h', dict(tf='4h', trig='any', side=-1, bf=('gap', 0))),
                         ('long_all_4h', dict(tf='4h', trig='any', side=1)), ('short_all_4h', dict(tf='4h', trig='any', side=-1))]:
            s = tstats(run_trades(D, cfg, ex, per))
            r[lab] = (s['n'], round(s['avg'], 4))
        line = f"{name} {per} {r}  양방향평균(편향추정, 이상값≈-1.5%)={(r['long_all_4h'][1] + r['short_all_4h'][1]) / 2:.4f}"
        print(line); out.append(line)
open('/home/user/bitback-signal/results/agent_short/baseline_random.txt', 'w').write('\n'.join(out))
