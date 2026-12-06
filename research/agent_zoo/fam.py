FAM = [('macd', 'MACD'), ('supertrend', 'Supertrend'), ('ichi', 'Ichimoku'), ('stochrsi', 'StochRSI'), ('stoch', 'Stochastic'),
       ('dmi', 'ADX/DMI'), ('adx', 'ADX/DMI'), ('kelt_brk', 'Keltner break'), ('kelt_rev', 'Keltner rev'), ('psar', 'PSAR'),
       ('cci_rev', 'CCI rev'), ('cci_trend', 'CCI trend'), ('willr', 'Williams %R'), ('mfi', 'MFI'), ('obv', 'OBV'), ('ha_', 'Heikin-Ashi'),
       ('ema_x', 'EMA cross'), ('tema', 'Triple EMA'), ('vwap', 'VWAP rev'), ('nr', 'NR7/NR4'), ('inside', 'Inside bar'),
       ('bbsq', 'BB squeeze'), ('orb', 'Opening range'), ('bigc_cont', 'Big candle cont'), ('bigc_rev', 'Big candle rev'),
       ('rev3bar', '3-bar reversal'), ('engulf', 'Engulfing'), ('grid', 'Grid'), ('dip', 'DCA dip'), ('base', 'Baseline daily')]


def fam(v):
    for p, f in FAM:
        if v.startswith(p):
            return f
    return v
