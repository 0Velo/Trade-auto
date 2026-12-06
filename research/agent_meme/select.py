"""grid_stats.npy → 학습 통과/순위 → 검증 → 최종 후보 (grid.py 상단에 적은 사전 고정 절차 그대로).
최종 구간은 여기서 안 봄. 결과: results/agent_meme/{train_top.csv, val_check.csv, finalists.json, grid_summary.txt}"""
import json

import numpy as np
import pandas as pd

OUT = '/home/user/bitback-signal/results/agent_meme'
st = np.load(f'{OUT}/grid_stats.npy')
meta = json.load(open(f'{OUT}/grid_meta.json'))
E, X, cs = meta['entries'], meta['exits'], meta['coins']


def agg(p):
    s = st[:, :, :, p, :]                      # entry, exit, coin, field
    n = s[..., 0].sum(-1)
    sm = s[..., 1].sum(-1)
    sq = s[..., 2].sum(-1)
    mean = np.where(n > 0, sm / np.maximum(n, 1), np.nan)
    var = np.where(n > 1, (sq - n * mean ** 2) / np.maximum(n - 1, 1), np.nan)
    t = mean / np.sqrt(var) * np.sqrt(n)
    traded = (s[..., 0] > 0).sum(-1)
    plus = (s[..., 1] > 0).sum(-1)
    pf = s[..., 5].sum(-1) / np.maximum(s[..., 6].sum(-1), 1e-12)
    return dict(n=n, avg=mean, t=t, coins=traded, plus=plus, pf=pf, win=s[..., 3].sum(-1) / np.maximum(n, 1),
                liq=s[..., 4].sum(-1), hold=s[..., 7].sum(-1) / np.maximum(n, 1))


tr, va = agg(0), agg(1)
rows = []
for ei, e in enumerate(E):
    for xi, x in enumerate(X):
        d = dict(kind=e[0], side='short' if e[1] == -1 else 'long', n=e[2], thr=e[3], vol=e[4], conf=e[5],
                 tp=x[0], sl=x[1], hold=x[2])
        for pre, a in (('tr_', tr), ('va_', va)):
            for k, v in a.items():
                d[pre + k] = v[ei, xi]
        rows.append(d)
df = pd.DataFrame(rows)
df.to_csv(f'{OUT}/grid_all.csv.gz', index=False)
N = len(df)
ok = (df.tr_n >= 150) & (df.tr_coins >= 10) & (df.tr_avg > 0) & (df.tr_pf > 1.1) & (df.tr_plus >= 0.5 * df.tr_coins)
lines = [f'총 조합 {N}개 (진입 {len(E)} × 청산 {len(X)})', f'학습 통과 {int(ok.sum())}개',
         f'학습 평균 증거금수익 >0 인 조합 비율: {(df.tr_avg > 0).mean():.1%} (거래 ≥150 중: {(df[df.tr_n >= 150].tr_avg > 0).mean():.1%})']
for side in ('short', 'long'):
    for tp in (0.01, 0.02, 0.03, 0.05):
        m = (df.side == side) & (df.tp == tp) & (df.tr_n >= 150)
        lines.append(f'  {side} 익절 {tp:.0%}: 거래≥150 조합 {int(m.sum())}개, 학습 평균>0 {(df[m].tr_avg > 0).mean():.1%}, '
                     f'학습 평균의 중앙값 {df[m].tr_avg.median():+.2%}, 검증 평균의 중앙값 {df[m].va_avg.median():+.2%}')
m = (df.tp == 0.01) & (df.sl == 0.095)
lines.append(f'사용자 선호(익절 1% + 청산까지 버팀) {int(m.sum())}개: 학습 평균>0 비율 {(df[m & (df.tr_n >= 150)].tr_avg > 0).mean():.1%}, '
             f'학습 평균 중앙값 {df[m & (df.tr_n >= 150)].tr_avg.median():+.2%}')
top = df[ok].sort_values('tr_t', ascending=False).head(20)
top1 = df[ok & (df.tp == 0.01)].sort_values('tr_t', ascending=False).head(10)
cand = pd.concat([top, top1]).drop_duplicates(subset=['kind', 'side', 'n', 'thr', 'vol', 'conf', 'tp', 'sl', 'hold'])
cand.to_csv(f'{OUT}/train_top.csv', index=False)
vok = (cand.va_n >= 100) & (cand.va_avg > 0) & (cand.va_pf > 1.1) & (cand.va_plus >= 0.5 * cand.va_coins)
cand = cand.assign(va_pass=vok)
cand.to_csv(f'{OUT}/val_check.csv', index=False)
fin = cand[vok].sort_values('va_t', ascending=False)
pick = fin.head(2)
one = fin[(fin.tp == 0.01) & ~fin.index.isin(pick.index)].head(1)
pick = pd.concat([pick, one])
lines.append(f'검증 대상 {len(cand)}개, 검증 통과 {int(vok.sum())}개, 최종 후보 {len(pick)}개')
keys = ['kind', 'side', 'n', 'thr', 'vol', 'conf', 'tp', 'sl', 'hold']
json.dump([{k: (v.item() if hasattr(v, 'item') else v) for k, v in r[keys].items()} for _, r in pick.iterrows()],
          open(f'{OUT}/finalists.json', 'w'), ensure_ascii=False, indent=1)
open(f'{OUT}/grid_summary.txt', 'w').write('\n'.join(lines) + '\n')
print('\n'.join(lines))
pd.set_option('display.width', 250)
cols = keys + ['tr_n', 'tr_avg', 'tr_pf', 'tr_t', 'tr_plus', 'tr_coins', 'tr_liq', 'va_n', 'va_avg', 'va_pf', 'va_t', 'va_plus', 'va_coins', 'va_liq', 'va_pass']
print(cand[cols].to_string())
print(pick[keys])
