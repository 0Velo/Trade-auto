//! 봇 본체: 신호 스캔 → 진입 → 익절/손절/본절/트레일링/시간청산 관리 → 기록.
use std::collections::HashMap;

use crate::broker::Broker;
use crate::config::{tf_ms, Config};
use crate::db::{Db, Position};
use crate::config::StratCfg;
use crate::indicators::{daily_vol_pct, ema_gap_pct, ret_24h_pct, signal_last, Bars};
use crate::market::Kline;
use crate::market::{Market, SymInfo};

const KST: i64 = 9 * 3_600_000;
const DAY: i64 = 86_400_000;

pub struct Bot {
    pub cfg: Config,
    pub db: Db,
    pub m: Box<dyn Market>,
    pub b: Box<dyn Broker>,
    pub stop_file: String,
    infos: HashMap<String, SymInfo>,
    universe: Vec<String>,
    universe_at: i64,
    last_scan: HashMap<String, i64>,
    last_equity: i64,
    last_eval: i64,
    paused_day: i64,
    webhook: String,
    pub quiet: bool,
    htf_cache: HashMap<String, (i64, Vec<Kline>)>,
    pub cfg_path: String,
    cfg_mtime: Option<std::time::SystemTime>,
}

fn to_bars(ks: &[Kline]) -> Bars {
    Bars {
        open_time: ks.iter().map(|k| k.open_time).collect(),
        open: ks.iter().map(|k| k.open).collect(),
        high: ks.iter().map(|k| k.high).collect(),
        low: ks.iter().map(|k| k.low).collect(),
        close: ks.iter().map(|k| k.close).collect(),
    }
}

fn fmt_px(x: f64) -> String {
    if x >= 100.0 {
        format!("{x:.2}")
    } else if x >= 1.0 {
        format!("{x:.4}")
    } else {
        format!("{x:.8}").trim_end_matches('0').to_string()
    }
}

impl Bot {
    pub fn new(cfg: Config, db: Db, m: Box<dyn Market>, b: Box<dyn Broker>, stop_file: String) -> Bot {
        let webhook = if cfg.discord_webhook_env.is_empty() { String::new() } else { std::env::var(&cfg.discord_webhook_env).unwrap_or_default() };
        Bot {
            cfg,
            db,
            m,
            b,
            stop_file,
            infos: HashMap::new(),
            universe: vec![],
            universe_at: 0,
            last_scan: HashMap::new(),
            last_equity: 0,
            last_eval: 0,
            paused_day: -1,
            webhook,
            quiet: false,
            htf_cache: HashMap::new(),
            cfg_path: String::new(),
            cfg_mtime: None,
        }
    }

    fn log(&self, now: i64, level: &str, msg: &str) {
        self.db.event(now, level, msg);
        if !self.quiet {
            let t = chrono::DateTime::from_timestamp_millis(now + KST).map(|d| d.format("%m-%d %H:%M:%S").to_string()).unwrap_or_default();
            println!("[{t}] {level} {msg}");
        }
        if !self.webhook.is_empty() && level != "debug" {
            let _ = ureq::post(&self.webhook).timeout(std::time::Duration::from_secs(5)).send_json(serde_json::json!({ "content": format!("[{}] {}", self.b.mode(), msg) }));
        }
    }

    fn day_start(now: i64) -> i64 {
        (now + KST) / DAY * DAY - KST
    }

    fn refresh_universe(&mut self, now: i64) -> Result<(), String> {
        if now - self.universe_at < 3_600_000 && !self.universe.is_empty() {
            return Ok(());
        }
        let perps = self.m.perps()?;
        let qv = self.m.quote_volumes()?;
        self.infos = perps.into_iter().map(|i| (i.symbol.clone(), i)).collect();
        let mut v: Vec<(f64, String)> = self
            .infos
            .keys()
            .filter(|s| !self.cfg.exclude.contains(s))
            .filter_map(|s| qv.get(s).map(|q| (*q, s.clone())))
            .filter(|(q, _)| *q >= self.cfg.min_quote_volume_24h)
            .collect();
        v.sort_by(|a, b| b.0.partial_cmp(&a.0).unwrap());
        self.universe = v.into_iter().map(|x| x.1).collect();
        self.universe_at = now;
        self.log(now, "info", &format!("감시 종목 {}개 (24시간 거래대금 {:.0}만 USDT 이상)", self.universe.len(), self.cfg.min_quote_volume_24h / 1e4));
        Ok(())
    }

    /// 새 진입을 막아야 하는 이유 (없으면 None)
    fn entry_block(&mut self, now: i64) -> Option<String> {
        if std::path::Path::new(&self.stop_file).exists() {
            return Some(format!("{} 파일 있음 (킬스위치)", self.stop_file));
        }
        if self.db.get("halt").as_deref() == Some("1") {
            return Some("대시보드에서 정지됨".into());
        }
        let ds = Self::day_start(now);
        let mode = self.b.mode().to_string();
        let pnl = self.db.sum_pnl_since(ds, &mode);
        let liqs = self.db.count_reason_since(ds, "강제청산", &mode);
        let why = if pnl <= -self.cfg.daily_loss_limit_usdt {
            Some(format!("오늘 손실 {pnl:.2} USDT ≥ 한도 {}", self.cfg.daily_loss_limit_usdt))
        } else if liqs >= self.cfg.max_liquidations_per_day as i64 {
            Some(format!("오늘 강제청산 {liqs}회 ≥ 한도 {}", self.cfg.max_liquidations_per_day))
        } else {
            None
        };
        if why.is_some() && self.paused_day != ds {
            self.paused_day = ds;
            self.log(now, "warn", &format!("오늘(한국시간) 신규 진입 중단: {}", why.as_ref().unwrap()));
        }
        why
    }

    fn record_close(&mut self, p: &Position, t: i64, exit: f64, pnl: f64, reason: &str) {
        let mode = self.b.mode().to_string();
        self.db.add_trade(p, t, exit, pnl, reason, &mode);
        self.db.del_position(&p.symbol);
        let pct = pnl / p.margin * 100.0;
        self.log(
            t,
            if pnl >= 0.0 { "win" } else { "loss" },
            &format!("{} {} {} → {} {:+.2} USDT ({:+.1}%) [{}]", reason, p.symbol, if p.side > 0 { "LONG" } else { "SHORT" }, fmt_px(exit), pnl, pct, p.strategy),
        );
    }

    /// 열린 포지션 확인 + 청산 규칙 적용
    pub fn manage(&mut self) -> Result<(), String> {
        let now = self.m.now_ms();
        let pos = self.db.positions();
        if pos.is_empty() {
            return Ok(());
        }
        let (closed, marks) = self.b.sync(self.m.as_mut(), &self.db, &pos, now)?;
        for c in &closed {
            if let Some(p) = pos.iter().find(|p| p.symbol == c.symbol) {
                self.record_close(p, c.time, c.exit, c.pnl, &c.reason);
            }
        }
        let ex = self.cfg.exits.clone();
        for p in pos.iter().filter(|p| !closed.iter().any(|c| c.symbol == p.symbol)) {
            let Some(&mark) = marks.get(&p.symbol) else { continue };
            let pct = p.margin_pct(mark);
            let peak = p.peak.max(pct);
            let age_h = (now - p.open_time) as f64 / 3_600_000.0;
            let mh = self.strat(&p.strategy).and_then(|s| s.max_hold_hours).unwrap_or(ex.max_hold_hours);
            let reason = if ex.stop_margin_pct > 0.0 && pct <= -ex.stop_margin_pct {
                Some("손절")
            } else if ex.trail_start_pct > 0.0 && peak >= ex.trail_start_pct && pct <= peak - ex.trail_gap_pct {
                Some("트레일링 익절")
            } else if ex.breakeven_trigger_pct > 0.0 && peak >= ex.breakeven_trigger_pct && pct <= ex.breakeven_floor_pct {
                Some("본절")
            } else if mh > 0.0 && age_h >= mh {
                Some("보유시간 초과")
            } else {
                None
            };
            if let Some(r) = reason {
                match self.b.close(p, mark, now) {
                    Ok((px, pnl)) => self.record_close(p, now, px, pnl, r),
                    Err(e) => self.log(now, "error", &format!("{} 청산 실패: {e}", p.symbol)),
                }
                continue;
            }
            let mut q = p.clone();
            q.peak = peak;
            q.mark = mark;
            // 익절 주문이 빠졌으면 다시 걸기 (실거래)
            if q.tp > 0.0 && q.tp_order.is_empty() && self.b.mode() != "paper" {
                if let Some(info) = self.infos.get(&q.symbol).cloned() {
                    match self.b.set_tp(&info, q.side, &q.qty_str, q.tp) {
                        Ok(id) => q.tp_order = id,
                        Err(e) => self.log(now, "error", &format!("{} 익절 주문 재등록 실패: {e}", q.symbol)),
                    }
                }
            }
            self.db.put_position(&q);
        }
        Ok(())
    }

    fn try_open(&mut self, sym: &str, side: i32, price: f64, strat: &str, now: i64) -> bool {
        let Some(info) = self.infos.get(sym).cloned() else { return false };
        let lev = self.cfg.leverage;
        let margin = self.cfg.margin_per_trade_usdt;
        match self.b.balance(&self.db) {
            Ok(bal) if bal < margin * 1.05 => {
                self.log(now, "warn", &format!("잔고 부족 ({bal:.2} USDT) — {sym} 진입 건너뜀"));
                return false;
            }
            Err(e) => {
                self.log(now, "error", &format!("잔고 조회 실패: {e}"));
                return false;
            }
            _ => {}
        }
        let fill = match self.b.open(&info, side, margin, lev, price) {
            Ok(Some(f)) => f,
            Ok(None) => return false,
            Err(e) => {
                self.log(now, "error", &format!("{sym} 진입 실패: {e}"));
                return false;
            }
        };
        let tp_pct = self.strat(strat).and_then(|s| s.tp_margin_pct).unwrap_or(self.cfg.exits.tp_margin_pct);
        let tp = if tp_pct > 0.0 { fill.entry * (1.0 + side as f64 * tp_pct / 100.0 / lev as f64) } else { 0.0 };
        let mut p = Position {
            symbol: sym.into(),
            side,
            qty: fill.qty,
            qty_str: fill.qty_str.clone(),
            entry: fill.entry,
            lev,
            margin: fill.qty * fill.entry / lev as f64,
            open_time: now,
            strategy: strat.into(),
            tp,
            liq: fill.liq,
            peak: 0.0,
            tp_order: String::new(),
            last_check: now,
            fees: fill.fees,
            mark: fill.entry,
        };
        self.db.put_position(&p); // 익절 주문 전에 먼저 기록 (중간에 죽어도 포지션을 잃지 않게)
        if tp > 0.0 {
            match self.b.set_tp(&info, side, &fill.qty_str, tp) {
                Ok(id) => {
                    p.tp_order = id;
                    self.db.put_position(&p);
                }
                Err(e) => self.log(now, "error", &format!("{sym} 익절 주문 실패 (다음 확인 때 재시도): {e}")),
            }
        }
        self.log(
            now,
            "open",
            &format!("진입 {sym} {} {}배 증거금 {:.2} @ {} · 익절 {} · 청산가 {} [{strat}]", if side > 0 { "LONG" } else { "SHORT" }, lev, p.margin, fmt_px(fill.entry), fmt_px(tp), fmt_px(fill.liq)),
        );
        true
    }

    /// 4시간봉 (마감된 것만). 4시간에 한 번만 새로 받음
    fn htf_bars(&mut self, sym: &str, now: i64) -> Option<Bars> {
        let step = tf_ms("4h");
        let cur = now / step * step;
        if let Some((t, ks)) = self.htf_cache.get(sym) {
            if *t == cur {
                return Some(to_bars(ks));
            }
        }
        let ks: Vec<Kline> = self.m.klines(sym, "4h", 1000).ok()?.into_iter().filter(|k| k.close_time < now).collect();
        let b = to_bars(&ks);
        self.htf_cache.insert(sym.to_string(), (cur, ks));
        Some(b)
    }

    /// 전략의 추가 필터 통과 여부
    fn filters_ok(&mut self, sym: &str, s: &StratCfg, side: i32, bars: &Bars, now: i64) -> bool {
        let sd = side as f64;
        let bar_ms = tf_ms(&s.tf);
        if let Some(x) = s.min_daily_vol_pct {
            let v = daily_vol_pct(bars, bar_ms);
            if !(v >= x) {
                return false;
            }
        }
        if let Some(x) = s.min_ret_24h_pct {
            let r = ret_24h_pct(bars, bar_ms);
            if !(sd * r > sd * x) {
                return false;
            }
        }
        if let Some(x) = s.htf_ema_gap_min_pct {
            match self.htf_bars(sym, now) {
                Some(b) if sd * ema_gap_pct(&b) >= x => {}
                _ => return false,
            }
        }
        if let Some(x) = s.btc_ema_gap_min_pct {
            match self.htf_bars("BTCUSDT", now) {
                Some(b) if sd * ema_gap_pct(&b) >= x => {}
                _ => return false,
            }
        }
        true
    }

    fn strat(&self, name: &str) -> Option<&StratCfg> {
        self.cfg.strategies.iter().find(|s| s.name == name)
    }

    /// 설정파일이 바뀌었으면 다시 읽기 (모드·DB·포트는 재시작해야 바뀜)
    pub fn reload_config(&mut self) {
        if self.cfg_path.is_empty() {
            return;
        }
        let Ok(mt) = std::fs::metadata(&self.cfg_path).and_then(|m| m.modified()) else { return };
        if self.cfg_mtime.is_none() {
            self.cfg_mtime = Some(mt);
            return;
        }
        if self.cfg_mtime == Some(mt) {
            return;
        }
        self.cfg_mtime = Some(mt);
        let now = self.m.now_ms();
        match Config::load(&self.cfg_path) {
            Ok(mut c) => {
                let mut note = String::new();
                if c.mode != self.cfg.mode || c.exchange != self.cfg.exchange || c.db_path != self.cfg.db_path || c.dashboard_port != self.cfg.dashboard_port {
                    note = " (거래소·모드·DB·포트 변경은 봇을 다시 켜야 적용)".into();
                    c.mode = self.cfg.mode.clone();
                    c.exchange = self.cfg.exchange.clone();
                    c.db_path = self.cfg.db_path.clone();
                    c.dashboard_port = self.cfg.dashboard_port;
                    c.i_understand_live_risk = self.cfg.i_understand_live_risk;
                }
                if c.min_quote_volume_24h != self.cfg.min_quote_volume_24h || c.exclude != self.cfg.exclude {
                    self.universe_at = 0; // 종목 목록 다시 만들기
                }
                self.cfg = c;
                self.log(now, "warn", &format!("설정 다시 읽음{note}"));
            }
            Err(e) => self.log(now, "error", &format!("새 설정 적용 안 함 (기존 설정 유지): {e}")),
        }
    }

    /// 새로 마감된 봉이 있는 전략만 스캔
    pub fn scan(&mut self) -> Result<(), String> {
        let now = self.m.now_ms();
        let due: Vec<String> = {
            let mut tfs: Vec<String> = self.cfg.strategies.iter().map(|s| s.tf.clone()).collect();
            tfs.sort();
            tfs.dedup();
            tfs.into_iter()
                .filter(|tf| {
                    let bar = now / tf_ms(tf) * tf_ms(tf);
                    now - bar >= 3_000 && self.last_scan.get(tf).copied().unwrap_or(0) < bar
                })
                .collect()
        };
        if due.is_empty() {
            return Ok(());
        }
        self.refresh_universe(now)?;
        let universe = self.universe.clone();
        let mut cands: Vec<(usize, String, i32, f64, String, i64)> = vec![];
        for tf in &due {
            let strats: Vec<_> = self.cfg.strategies.iter().filter(|s| &s.tf == tf).cloned().collect();
            let mut n_done = 0;
            for (rank, sym) in universe.iter().enumerate() {
                let ks = match self.m.klines(sym, tf, self.cfg.kline_limit) {
                    Ok(k) => k,
                    Err(e) => {
                        self.log(now, "debug", &format!("{sym} {tf} 봉 조회 실패: {e}"));
                        continue;
                    }
                };
                let ks: Vec<_> = ks.into_iter().filter(|k| k.close_time < now).collect();
                if ks.len() < 210 {
                    continue;
                }
                let bars = to_bars(&ks);
                let px = *bars.close.last().unwrap();
                for s in &strats {
                    let mut sig = signal_last(&bars, s);
                    if sig != 0 && !self.filters_ok(sym, s, sig, &bars, now) {
                        sig = 0;
                    }
                    if sig != 0 {
                        let id = self.db.add_signal(now, sym, &s.name, sig, px, false);
                        if s.trade {
                            cands.push((rank, sym.clone(), sig, px, s.name.clone(), id));
                        }
                    }
                }
                n_done += 1;
                // 스캔이 길어지면 중간중간 포지션 관리
                if n_done % 60 == 0 {
                    self.manage().ok();
                }
            }
            self.last_scan.insert(tf.clone(), now / tf_ms(tf) * tf_ms(tf));
        }
        if cands.is_empty() {
            return Ok(());
        }
        if let Some(why) = self.entry_block(now) {
            self.log(now, "debug", &format!("신호 {}개 있었지만 진입 안 함: {why}", cands.len()));
            return Ok(());
        }
        cands.sort_by_key(|c| c.0); // 거래대금 큰 코인 먼저
        let mut opened = 0;
        let mut open_syms: Vec<String> = self.db.positions().into_iter().map(|p| p.symbol).collect();
        for (_, sym, side, px, strat, id) in cands {
            if opened >= self.cfg.max_new_per_scan || open_syms.len() >= self.cfg.max_positions {
                break;
            }
            if open_syms.contains(&sym) {
                continue;
            }
            let now = self.m.now_ms();
            if self.try_open(&sym, side, px, &strat, now) {
                self.db.mark_traded(id);
                open_syms.push(sym);
                opened += 1;
            }
        }
        Ok(())
    }

    pub fn housekeeping(&mut self) -> Result<(), String> {
        let now = self.m.now_ms();
        if now - self.last_eval >= 60_000 {
            self.last_eval = now;
            let prices = self.m.prices()?;
            self.db.eval_signals(now, &prices);
        }
        if now - self.last_equity >= 300_000 {
            self.last_equity = now;
            let bal = self.b.balance(&self.db)?;
            // 평가금액 = 사용 가능 잔고 + 포지션별 (증거금 + 미실현손익)
            let upnl: f64 = self.db.positions().iter().map(|p| p.margin * (1.0 + p.margin_pct(p.mark) / 100.0)).sum();
            self.db.equity(now, bal + upnl);
        }
        self.db.set("heartbeat", &now.to_string());
        Ok(())
    }

    pub fn tick(&mut self) {
        self.reload_config();
        let now = self.m.now_ms();
        for (name, r) in [("포지션 관리", self.manage()), ("스캔", self.scan()), ("기록", self.housekeeping())] {
            if let Err(e) = r {
                self.log(now, "error", &format!("{name} 오류: {e}"));
            }
        }
    }
}
