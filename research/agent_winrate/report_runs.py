"""최종 후보(final_selected.json) 상세 집계. --final 플래그 없이 돌리면 학습/검증만 (최종 구간은 딱 한 번만 --final 로).
- 기간별 · 전체/학습8코인/나머지 · 롱/숏 분리
- 동시보유 반영 포트폴리오 시뮬: 진입 시점 계좌(현금+묶인 증거금)의 5% 를 증거금, 청산 때 정산
- 익절 0.5%/0.7% 비교 (학습/검증만)
"""
import json
import sys
sys.path.insert(0, '/home/user/bitback-signal/research/agent_winrate')
import numpy as np
import pandas as pd
import validate as V
import wrlib as W

OUTD = V.OUTD
FINAL = '--final' in sys.argv
sel = json.load(open(f'{OUTD}/final_selected.json'))


def port(t):
    ev = []
    for j, x in enumerate(t.itertuples()):
        ev.append((x.t + pd.Timedelta(minutes=15), 1, j))
        ev.append((x.exit_t, 0, j))
    ev.sort(key=lambda e: (e[0], e[1]))   # 같은 시각이면 청산 먼저
    cash, locked, held, mx = 1.0, {}, 0, 0
    eqs = []
    m = t.m.to_numpy()
    for _, typ, j in ev:
        if typ == 1:
            eq = cash + sum(locked.values())
            mg = 0.05 * eq
            if cash >= mg:
                cash -= mg; locked[j] = mg
                mx = max(mx, len(locked))
        elif j in locked:
            mg = locked.pop(j)
            cash += mg * (1 + m[j])
            eqs.append(cash + sum(locked.values()))
    e = np.array(eqs) if eqs else np.array([1.0])
    return dict(port=float(e[-1] - 1), port_mdd=float((1 - e / np.maximum.accumulate(e)).max()), maxpos=mx)


def block(t):
    s = W.summ(t)
    s.update(port(t.sort_values('t')))
    s['t'] = V.tstat(t)
    if len(t):
        d = t[t.reason == 1].exit_t.dt.date.value_counts()
        s['max_liq_1day'] = int(d.max()) if len(d) else 0
    return s


rows = []
periods = ['train', 'val'] + (['final'] if FINAL else [])
for c in sel:
    for p in periods:
        t = V.run(c, p)
        for grp, tt in [('전체', t), ('학습8', t[t.coin.isin(W.TRAIN8)]), ('나머지', t[~t.coin.isin(W.TRAIN8)]),
                        ('롱', t[t.side == 1]), ('숏', t[t.side == -1])]:
            if grp in ('롱', '숏') and c['side'] != 'both':
                continue
            rows.append(dict(id=c['id'], period=p, grp=grp, tp='1%', **block(tt)))
        if p != 'final':
            for tp, lab in [(0, '0.5%'), (1, '0.7%')]:
                rows.append(dict(id=c['id'], period=p, grp='전체', tp=lab, **block(V.run(c, p, tp=tp))))
res = pd.DataFrame(rows)
fn = 'final_report_runs.csv' if FINAL else 'trainval_report_runs.csv'
res.to_csv(f'{OUTD}/{fn}', index=False)
pd.set_option('display.width', 300); pd.set_option('display.max_columns', 40)
cols = ['id', 'period', 'grp', 'tp', 'n', 'win', 'liq', 'stp', 'tout', 'avg', 'pf', 'coins_pos', 'acct', 'mdd', 'port', 'port_mdd', 'maxpos', 'max_liq_1day', 'hold_h', 't']
print(res[cols].round(4).to_string(index=False))
