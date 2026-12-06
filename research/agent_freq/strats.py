"""후보 → 봇 전략 JSON."""
import copy
import json
import sys

sys.path.insert(0, '/home/user/bitback-signal/research/agent_freq')
from mkcfg import LONG_B, make  # noqa: E402

XI = {0: dict(tp_margin_pct=10, max_hold_hours=24), 1: dict(tp_margin_pct=10, max_hold_hours=12),
      2: dict(tp_margin_pct=10, max_hold_hours=48), 3: dict(tp_margin_pct=10, stop_margin_pct=50, max_hold_hours=24),
      4: dict(tp_margin_pct=20, max_hold_hours=24), 5: dict(tp_margin_pct=10, max_hold_hours=6)}


def to_bot(name, c):
    s = dict(name=name, tf=c['tf'], trigger=c['trig'], level=c['L'] if c['trig'] != 'bb' else 0, trend=c['trend'],
             side='long' if c['side'] > 0 else 'short', vol_cap=1, trade=True)
    if c.get('cg') is not None:
        s['htf_ema_gap_min_pct'] = c['cg']
    if c.get('bg') is not None:
        if c['bg'] == 'sma':
            s['btc_sma_days'] = {'15m': 7, '1h': 20, '4h': 50}[c['tf']]
        else:
            s['btc_ema_gap_min_pct'] = c['bg']
    if c.get('dv') is not None:
        s['min_daily_vol_pct'] = c['dv']
    if c.get('r24') is not None:
        s['min_ret_24h_pct'] = c['r24']
    s.update(XI[int(c['xi'])])
    return s


def combo(cname, adds):
    return make(cname, [copy.deepcopy(LONG_B)] + adds)
