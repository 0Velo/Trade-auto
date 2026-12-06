//! 대시보드 백테스트: 바이낸스 공개 시세로 최근 N일을 받아서 지금 설정 그대로 봇을 돌려봄 (페이퍼 체결).
use std::cell::Cell;
use std::collections::HashMap;
use std::rc::Rc;
use std::sync::{Arc, Mutex};

use serde_json::{json, Value};

use crate::binance::{now_ms, Futures, LIVE};
use crate::bot::Bot;
use crate::broker::Paper;
use crate::config::{tf_ms, Config};
use crate::db::Db;
use crate::market::Market;

#[derive(Default)]
pub struct State {
    pub running: bool,
    pub phase: String,
    pub progress: f64,
    pub error: String,
    pub params: Value,
    pub finished_at: i64,
}

pub type Shared = Arc<Mutex<State>>;

pub const DB: &str = "backtest.db";

pub fn start(st: Shared, mut cfg: Config, days: i64, top: usize, balance: f64) {
    {
        let mut s = st.lock().unwrap();
        if s.running {
            return;
        }
        *s = State { running: true, phase: "준비 중".into(), params: json!({"days": days, "top": top, "balance": balance}), ..Default::default() };
    }
    std::thread::spawn(move || {
        let r = run(&st, &mut cfg, days, top, balance);
        let mut s = st.lock().unwrap();
        s.running = false;
        s.finished_at = now_ms();
        match r {
            Ok(()) => {
                s.phase = "끝".into();
                s.progress = 1.0;
            }
            Err(e) => {
                s.phase = "실패".into();
                s.error = e;
            }
        }
    });
}

fn set(st: &Shared, phase: String, p: f64) {
    let mut s = st.lock().unwrap();
    s.phase = phase;
    s.progress = p;
}

fn run(st: &Shared, cfg: &mut Config, days: i64, top: usize, balance: f64) -> Result<(), String> {
    // 개발용: VANTA_BT_DATA=폴더 면 내려받은 CSV 로 (인터넷 없이 시험)
    if let Ok(dir) = std::env::var("VANTA_BT_DATA") {
        let end: i64 = std::env::var("VANTA_BT_END").ok().and_then(|v| v.parse().ok()).unwrap_or(now_ms());
        let start = end - days * 86_400_000;
        let coins: Vec<String> = std::fs::read_dir(&dir).map_err(|e| e.to_string())?
            .filter_map(|e| e.ok()?.file_name().into_string().ok())
            .filter_map(|n| n.strip_suffix("USDT_15m.csv.gz").map(String::from)).take(top).collect();
        let tfs = vec!["15m".to_string(), "4h".to_string()];
        set(st, "로컬 데이터 읽는 중".into(), 0.1);
        let clock = Rc::new(Cell::new(start));
        let mk = crate::replay::Replay::load(&dir, &coins, &tfs, clock.clone());
        return simulate(st, cfg, balance, Box::new(mk), clock, start, end, DB);
    }
    let end = now_ms();
    let start = end - days * 86_400_000;
    let data = fetch(st, cfg, top, start, end)?;
    let clock = Rc::new(Cell::new(start));
    let mk = crate::replay::Replay::from_data(data, clock.clone());
    simulate(st, cfg, balance, Box::new(mk), clock, start, end, DB)
}

#[allow(clippy::too_many_arguments)]
fn simulate(st: &Shared, cfg: &mut Config, balance: f64, mk: Box<dyn Market>, clock: Rc<Cell<i64>>, start: i64, end: i64, dbp: &str) -> Result<(), String> {
    // 봇 그대로 돌리기
    cfg.mode = "paper".into();
    cfg.check_tf = "15m".into();
    cfg.paper_start_balance = balance;
    cfg.db_path = dbp.into();
    cfg.auto_tune = false;
    let _ = std::fs::remove_file(dbp);
    let _ = std::fs::remove_file(format!("{dbp}-wal"));
    let _ = std::fs::remove_file(format!("{dbp}-shm"));
    let db = Db::open(dbp);
    let ex = cfg.exchange.clone();
    let mut bot = Bot::new(cfg.clone(), db, mk, Box::new(Paper { start_balance: balance, check_tf: "15m".into(), exchange: ex, label: "paper" }), "STOP_BACKTEST_UNUSED".into());
    bot.quiet = true;
    let step = tf_ms("15m");
    let mut t = start / step * step;
    let steps = ((end - t) / step).max(1) as f64;
    let mut k = 0.0;
    while t < end - step {
        clock.set(t + 5_000);
        bot.tick();
        t += step;
        k += 1.0;
        if (k as i64) % 96 == 0 {
            set(st, "돌리는 중".into(), 0.6 + 0.4 * k / steps);
        }
    }
    Ok(())
}

/// 바이낸스 공개 시세로 거래대금 상위 top 개 (+비트) 받기
fn fetch(st: &Shared, cfg: &Config, top: usize, start: i64, end: i64) -> Result<HashMap<(String, String), Vec<crate::market::Kline>>, String> {
    if let Ok(dir) = std::env::var("VANTA_BT_DATA") {
        // 개발용: 내려받은 CSV
        let coins: Vec<String> = std::fs::read_dir(&dir).map_err(|e| e.to_string())?
            .filter_map(|e| e.ok()?.file_name().into_string().ok())
            .filter_map(|n| n.strip_suffix("USDT_15m.csv.gz").map(String::from)).take(top).collect();
        let r = crate::replay::Replay::load(&dir, &coins, &["15m".to_string(), "4h".to_string()], Rc::new(Cell::new(0)));
        let _ = st;
        return Ok(r.into_data().into_iter().map(|(k, v)| {
            let w = 1000 * tf_ms(&k.1);
            (k, v.into_iter().filter(|x| x.open_time >= start - w && x.open_time <= end).collect())
        }).collect());
    }
    let mut f = Futures::new(LIVE, None);
    let infos = f.perps()?;
    let qv = f.quote_volumes()?;
    let mut syms: Vec<(f64, String)> = infos
        .iter()
        .filter(|i| !cfg.exclude.contains(&i.symbol))
        .filter_map(|i| qv.get(&i.symbol).map(|q| (*q, i.symbol.clone())))
        .collect();
    syms.sort_by(|a, b| b.0.total_cmp(&a.0));
    let mut list: Vec<String> = syms.into_iter().take(top).map(|x| x.1).collect();
    if !list.contains(&"BTCUSDT".to_string()) {
        list.push("BTCUSDT".into());
    }
    let mut tfs: Vec<String> = cfg.strategies.iter().map(|s| s.tf.clone()).collect();
    tfs.push("15m".into());
    if cfg.strategies.iter().any(|s| s.htf_ema_gap_min_pct.is_some() || s.btc_ema_gap_min_pct.is_some()) {
        tfs.push("4h".into());
    }
    tfs.sort();
    tfs.dedup();
    let total = (list.len() * tfs.len()) as f64;
    let mut data = HashMap::new();
    let mut i = 0.0;
    for sym in &list {
        for tf in &tfs {
            set(st, format!("시세 받는 중 {sym} {tf}"), 0.6 * i / total);
            let warm = cfg.kline_limit.max(300) as i64 * tf_ms(tf); // 지표 계산용 앞쪽 여유
            match f.klines_range(sym, tf, start - warm, end) {
                Ok(k) if !k.is_empty() => {
                    data.insert((sym.clone(), tf.clone()), k);
                }
                Ok(_) => {}
                Err(e) => return Err(format!("{sym} {tf} 시세 받기 실패: {e}")),
            }
            i += 1.0;
        }
    }
    Ok(data)
}

/// 매주 자동 조정: 실제 진입하는 RSI 계열 전략 하나의 기준값 × 익절 을 9가지 시험.
/// 앞 120일(학습)에서 손익비 가장 좋은 것 → 뒤 30일(검증)에서 지금 값보다 나으면 그때만 바꿈.
pub fn tune(cfg: &Config) -> Result<Option<String>, String> {
    let Some(idx) = cfg.strategies.iter().position(|s| s.trade && (s.trigger == "rsi14" || s.trigger == "rsi2")) else { return Ok(None) };
    let st: Shared = Arc::new(Mutex::new(State::default()));
    let end = now_ms();
    let split = end - 30 * 86_400_000;
    let start = end - 150 * 86_400_000;
    let data = fetch(&st, cfg, 30, start, end)?;
    let base = &cfg.strategies[idx];
    let cur = (base.level, base.tp_margin_pct.unwrap_or(cfg.exits.tp_margin_pct));
    let mut grid: Vec<(f64, f64)> = vec![];
    for l in [base.level - 5.0, base.level, base.level + 5.0] {
        for t in [8.0, 10.0, 15.0] {
            if l > 5.0 && l < 50.0 {
                grid.push((l, t));
            }
        }
    }
    if !grid.contains(&cur) {
        grid.push(cur);
    }
    let run = |lv: f64, tp: f64, a: i64, b: i64| -> Result<(usize, f64, f64), String> {
        let mut c = cfg.clone();
        c.strategies = vec![c.strategies[idx].clone()];
        c.strategies[0].level = lv;
        c.strategies[0].tp_margin_pct = Some(tp);
        c.strategies[0].trade = true;
        c.auto_pause = false;
        let clock = Rc::new(Cell::new(a));
        let mk = crate::replay::Replay::from_data(data.clone(), clock.clone());
        let dbp = "tune.db";
        simulate(&st, &mut c, 1000.0, Box::new(mk), clock, a, b, dbp)?;
        let conn = rusqlite::Connection::open(dbp).map_err(|e| e.to_string())?;
        let (n, w, l): (i64, f64, f64) = conn
            .query_row("SELECT COUNT(*), COALESCE(SUM(CASE WHEN pnl>0 THEN pnl END),0), COALESCE(-SUM(CASE WHEN pnl<0 THEN pnl END),0) FROM trades", [], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))
            .map_err(|e| e.to_string())?;
        drop(conn);
        let _ = std::fs::remove_file(dbp);
        Ok((n as usize, w - l, if l > 0.0 { w / l } else if w > 0.0 { 9.9 } else { 0.0 }))
    };
    // 학습 구간
    let mut best: Option<(f64, f64, f64)> = None;
    for &(lv, tp) in &grid {
        let (n, _, pf) = run(lv, tp, start, split)?;
        if n >= 10 && best.map(|b| pf > b.2).unwrap_or(true) {
            best = Some((lv, tp, pf));
        }
    }
    let Some((lv, tp, pf_tr)) = best else { return Ok(Some("거래가 너무 적어서 이번 주는 그대로 둠".into())) };
    if (lv, tp) == cur {
        return Ok(Some(format!("지금 값(기준 {lv}, 익절 +{tp}%)이 가장 좋아서 그대로 둠")));
    }
    // 검증 구간: 새 값 vs 지금 값
    let (_, pnl_new, pf_new) = run(lv, tp, split, end)?;
    let (_, pnl_cur, _) = run(cur.0, cur.1, split, end)?;
    if pnl_new > 0.0 && pnl_new > pnl_cur {
        // 설정파일에 반영
        Ok(Some(format!("APPLY|{idx}|{lv}|{tp}|기준 {} → {lv}, 익절 +{}% → +{tp}% (학습 손익비 {pf_tr:.2}, 검증 손익비 {pf_new:.2}, 검증 손익 {pnl_new:+.1} vs 지금 {pnl_cur:+.1})", cur.0, cur.1)))
    } else {
        Ok(Some(format!("후보(기준 {lv}, 익절 +{tp}%)가 검증 구간에서 지금보다 못해서 그대로 둠 (검증 손익 {pnl_new:+.1} vs 지금 {pnl_cur:+.1})")))
    }
}

/// 결과 (기록 파일에서)
pub fn result() -> Value {
    let Ok(c) = rusqlite::Connection::open_with_flags(DB, rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY) else { return Value::Null };
    let q = |sql: &str| -> Vec<Value> {
        let Ok(mut st) = c.prepare(sql) else { return vec![] };
        let names: Vec<String> = st.column_names().iter().map(|s| s.to_string()).collect();
        st.query_map([], |r| {
            let mut m = serde_json::Map::new();
            for (i, n) in names.iter().enumerate() {
                let v: rusqlite::types::Value = r.get(i)?;
                m.insert(n.clone(), match v {
                    rusqlite::types::Value::Integer(x) => json!(x),
                    rusqlite::types::Value::Real(x) => json!(x),
                    rusqlite::types::Value::Text(x) => json!(x),
                    _ => Value::Null,
                });
            }
            Ok(Value::Object(m))
        })
        .map(|it| it.filter_map(|x| x.ok()).collect())
        .unwrap_or_default()
    };
    json!({
        "summary": q("SELECT COUNT(*) n, COALESCE(SUM(pnl),0) pnl, COALESCE(SUM(pnl>0),0) wins, COALESCE(SUM(reason='강제청산'),0) liqs, COALESCE(AVG(pct),0) avg_pct,
                      COALESCE(SUM(CASE WHEN pnl>0 THEN pnl END),0) gross_win, COALESCE(-SUM(CASE WHEN pnl<0 THEN pnl END),0) gross_loss FROM trades").first().cloned(),
        "by_strategy": q("SELECT strategy, COUNT(*) n, COALESCE(SUM(pnl),0) pnl, COALESCE(AVG(pnl>0),0) win, COALESCE(AVG(pct),0) avg_pct FROM trades GROUP BY strategy"),
        "equity": q("SELECT time t, balance v FROM equity ORDER BY time"),
        "trades": q("SELECT * FROM trades ORDER BY close_time DESC LIMIT 500"),
    })
}
