//! 봇 본체: 신호 스캔 → 진입 → 익절/손절/본절/트레일링/시간청산 관리 → 기록.
use std::collections::HashMap;

use crate::broker::Broker;
use crate::config::{tf_ms, Config};
use crate::db::{Db, PosExits, Position};
use crate::config::StratCfg;
use crate::indicators::{daily_vol_pct, ema_gap_pct, ret_24h_pct, signal_last, sma_regime, Bars};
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
    notifier: crate::notify::Notifier,
    notifier_at: i64,
    /// 원화 환율 (0 = 모름)
    krw: f64,
    krw_at: i64,
    account_at: i64,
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
        volume: ks.iter().map(|k| k.volume).collect(),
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
        let notifier = crate::notify::Notifier::load(&cfg.discord_webhook_env);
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
            notifier,
            notifier_at: 0,
            krw: 0.0,
            krw_at: 0,
            account_at: 0,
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
        let want = match level {
            "open" | "win" | "loss" => self.cfg.notify_trades || self.b.mode() == "signal",
            "error" | "warn" => self.cfg.notify_errors,
            "report" => self.cfg.daily_report,
            _ => false,
        };
        if want && !self.quiet {
            let icon = match level { "open" => "🔵", "win" => "🟢", "loss" => "🔴", "error" => "⚠️", "warn" => "🟡", _ => "📊" };
            let mode = match self.b.mode() { "live" => "실전", "demo" => "데모", "signal" => "신호", _ => "페이퍼" };
            self.notifier.send(&format!("{icon} [VANTA {mode}] {msg}"));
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
            .filter(|s| self.cfg.only_symbols.is_empty() || self.cfg.only_symbols.contains(s))
            .filter_map(|s| qv.get(s).map(|q| (*q, s.clone())))
            .filter(|(q, _)| *q >= self.cfg.min_quote_volume_24h)
            .collect();
        v.sort_by(|a, b| b.0.total_cmp(&a.0));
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
        self.check_auto_pause(&p.strategy, t);
        self.log(
            t,
            if pnl >= 0.0 { "win" } else { "loss" },
            &format!("{}{} {} {} → {} {:+.2} USDT{} ({:+.1}%) [{}]", if self.b.mode() == "signal" { "📣 신호 종료 · " } else { "" }, reason, p.symbol, if p.side > 0 { "LONG" } else { "SHORT" }, fmt_px(exit), pnl, self.krw_s(pnl), pct, p.strategy),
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
        // 이미 갱신된 값(페이퍼 체결 확인이 peak 를 올렸을 수 있음) 다시 읽기
        let fresh: HashMap<String, Position> = self.db.positions().into_iter().map(|p| (p.symbol.clone(), p)).collect();
        for p in pos.iter().filter(|p| !closed.iter().any(|c| c.symbol == p.symbol)) {
            let Some(&mark) = marks.get(&p.symbol) else { continue };
            let mut p = fresh.get(&p.symbol).cloned().unwrap_or_else(|| p.clone());
            let pct = p.margin_pct(mark);
            let age_h = (now - p.open_time) as f64 / 3_600_000.0;
            // 진입 때 정해진 청산 규칙 (손절 · 트레일링 · 본절) — 이전 최고점 기준으로 먼저 판단
            let reason = match p.exit_floor() {
                Some((lvl, why)) if pct <= lvl => Some(why),
                _ if p.ex.max_hold_h > 0.0 && age_h >= p.ex.max_hold_h => Some("보유시간 초과"),
                _ => None,
            };
            p.peak = p.peak.max(pct);
            let p = &p;
            if let Some(r) = reason {
                match self.b.close(p, mark, now) {
                    Ok((px, pnl)) => self.record_close(p, now, px, pnl, r),
                    Err(e) => self.log(now, "error", &format!("{} 청산 실패: {e}", p.symbol)),
                }
                continue;
            }
            let mut q = p.clone();
            q.mark = mark;
            // 익절 주문이 빠졌으면 다시 걸기 (실거래)
            if q.tp > 0.0 && q.tp_order.is_empty() && !["paper", "signal"].contains(&self.b.mode()) {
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

    fn try_open(&mut self, sym: &str, side: i32, price: f64, strat: &str, now: i64, why: &str) -> bool {
        let Some(info) = self.infos.get(sym).cloned() else { return false };
        let lev = self.cfg.leverage;
        // 증거금: 고정 금액, 또는 '평가금액의 %' (수익이 나면 커지고 잃으면 작아짐)
        let equity = self.db.c.query_row("SELECT balance FROM equity ORDER BY time DESC LIMIT 1", [], |r| r.get::<_, f64>(0)).ok();
        let margin = match (self.cfg.margin_pct_of_equity, equity) {
            (Some(pct), Some(eq)) if pct > 0.0 => (eq * pct / 100.0).max(1.0),
            _ => self.cfg.margin_per_trade_usdt,
        };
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
            Ok(None) => {
                self.log(now, "info", &format!("{sym} 진입 건너뜀: 주문 금액 {:.2} USDT 가 거래소 최소 주문({:.0} USDT)보다 작아요 — 증거금을 늘리거나 이 코인 제외", margin * lev as f64, info.min_notional));
                return false;
            }
            Err(e) => {
                self.log(now, "error", &format!("{sym} 진입 실패: {e}"));
                return false;
            }
        };
        let sc = self.strat(strat).cloned();
        let g = &self.cfg.exits;
        let pick = |o: Option<f64>, d: f64| o.unwrap_or(d);
        let ex = PosExits {
            stop: pick(sc.as_ref().and_then(|s| s.stop_margin_pct), g.stop_margin_pct),
            trail_start: pick(sc.as_ref().and_then(|s| s.trail_start_pct), g.trail_start_pct),
            trail_gap: pick(sc.as_ref().and_then(|s| s.trail_gap_pct), g.trail_gap_pct),
            be_trig: g.breakeven_trigger_pct,
            be_floor: g.breakeven_floor_pct,
            max_hold_h: pick(sc.as_ref().and_then(|s| s.max_hold_hours), g.max_hold_hours),
        };
        let tp_pct = sc.as_ref().and_then(|s| s.tp_margin_pct).unwrap_or(g.tp_margin_pct);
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
            ex,
            info: why.to_string(),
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
            &if self.b.mode() == "signal" {
                let stop = if p.ex.stop > 0.0 { format!("손절 {}", fmt_px(p.price_at(-p.ex.stop))) } else { format!("손절 없음 (청산가 {})", fmt_px(fill.liq)) };
                format!(
                    "📣 신호 {sym} {} · 진입가 {} · 익절 {} · {stop}{} · 추천 {}배 증거금 {:.2} USDT{} [{strat}]",
                    if side > 0 { "롱(LONG)" } else { "숏(SHORT)" },
                    fmt_px(fill.entry),
                    if tp > 0.0 { fmt_px(tp) } else { "트레일링".into() },
                    if p.ex.max_hold_h > 0.0 { format!(" · 최대 {}시간 보유", p.ex.max_hold_h) } else { String::new() },
                    lev,
                    p.margin,
                    self.krw_s(p.margin)
                )
            } else {
                format!("진입 {sym} {} {}배 증거금 {:.2} @ {} · 익절 {} · 청산가 {} [{strat}]", if side > 0 { "LONG" } else { "SHORT" }, lev, p.margin, fmt_px(fill.entry), fmt_px(tp), fmt_px(fill.liq))
            },
        );
        true
    }

    /// 마감된 봉 (봉이 새로 마감될 때만 새로 받음)
    fn tf_bars(&mut self, sym: &str, tf: &str, now: i64) -> Option<Bars> {
        let step = tf_ms(tf);
        let cur = now / step * step;
        let key = format!("{sym}@{tf}");
        if let Some((t, ks)) = self.htf_cache.get(&key) {
            if *t == cur {
                return Some(to_bars(ks));
            }
        }
        let ks: Vec<Kline> = self.m.klines(sym, tf, 1000).ok()?.into_iter().filter(|k| k.close_time < now).collect();
        let b = to_bars(&ks);
        self.htf_cache.insert(key, (cur, ks));
        Some(b)
    }
    fn htf_bars(&mut self, sym: &str, now: i64) -> Option<Bars> {
        self.tf_bars(sym, "4h", now)
    }

    /// 비트코인 조건 (판정용)
    fn global_checks(&mut self, s: &StratCfg, side: i32, now: i64) -> Vec<crate::diag::Check> {
        let mut out = vec![];
        let sd = side as f64;
        if let Some(x) = s.btc_ema_gap_min_pct {
            if let Some(b) = self.htf_bars("BTCUSDT", now) {
                let g = ema_gap_pct(&b);
                out.push(crate::diag::Check { name: "비트 추세".into(), ok: sd * g >= x, detail: if x == 0.0 { format!("비트 4시간 EMA200 대비 {g:+.1}% ({} 있어야 함)", if side > 0 { "위에" } else { "아래에" }) } else { format!("비트 4시간 EMA200 대비 {g:+.1}% ({}{x}% 필요)", if side > 0 { "+" } else { "-" }) }, gap: (x - sd * g).max(0.0) });
            }
        }
        if let Some(days) = s.btc_sma_days {
            let n = (days * 86_400_000.0 / tf_ms(&s.tf) as f64).round() as usize;
            if let Some(b) = self.tf_bars("BTCUSDT", &s.tf, now) {
                let r = sma_regime(&b, n);
                out.push(crate::diag::Check { name: "비트 방향".into(), ok: r == side, detail: format!("비트가 {days}일 평균 {}", if r > 0 { "위 (롱 장)" } else if r < 0 { "아래 (숏 장)" } else { "?" }), gap: if r == side { 0.0 } else { 1.0 } });
            }
        }
        out
    }

    /// 코인 4시간 추세 (판정용, 필요할 때만 받음)
    fn htf_checks(&mut self, sym: &str, s: &StratCfg, side: i32, now: i64) -> Vec<crate::diag::Check> {
        let mut out = vec![];
        if let Some(x) = s.htf_ema_gap_min_pct {
            if let Some(b) = self.htf_bars(sym, now) {
                let g = ema_gap_pct(&b);
                out.push(crate::diag::Check { name: "코인 추세".into(), ok: side as f64 * g >= x, detail: format!("4시간 EMA200 대비 {g:+.1}%"), gap: (x - side as f64 * g).max(0.0) });
            }
        }
        out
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
        if let Some(days) = s.btc_sma_days {
            // 비트코인이 N일 평균 위 → 롱만, 아래 → 숏만
            let n = (days * 86_400_000.0 / bar_ms as f64).round() as usize;
            match self.tf_bars("BTCUSDT", &s.tf, now) {
                Some(b) if sma_regime(&b, n) == side => {}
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

    /// 최근 N건 손익비(PF)가 기준 아래면 그 전략 신규 진입을 며칠 멈춤
    fn check_auto_pause(&mut self, strat: &str, now: i64) {
        if !self.cfg.auto_pause || self.paused_until(strat, now).is_some() {
            return;
        }
        let n = self.cfg.auto_pause_trades.max(5);
        let mode = self.b.mode().to_string();
        let since = self.db.get(&format!("resume:{strat}")).and_then(|v| v.parse::<i64>().ok()).unwrap_or(0);
        let pnls: Vec<f64> = {
            let mut st = self.db.c.prepare("SELECT pnl FROM trades WHERE strategy=? AND mode=? AND close_time>=? ORDER BY close_time DESC LIMIT ?").unwrap();
            st.query_map(rusqlite::params![strat, mode, since, n as i64], |r| r.get(0)).unwrap().filter_map(|x| x.ok()).collect()
        };
        if pnls.len() < n {
            return;
        }
        let win: f64 = pnls.iter().filter(|x| **x > 0.0).sum();
        let loss: f64 = -pnls.iter().filter(|x| **x < 0.0).sum::<f64>();
        let pf = if loss > 0.0 { win / loss } else { f64::INFINITY };
        if pf < self.cfg.auto_pause_pf {
            let until = now + (self.cfg.auto_pause_days * 86_400_000.0) as i64;
            self.db.set(&format!("pause:{strat}"), &until.to_string());
            self.db.set(&format!("resume:{strat}"), &until.to_string());
            self.log(now, "warn", &format!("[{strat}] 최근 {n}건 손익비 {pf:.2} < {} → {}일 동안 이 전략 신규 진입 쉼 (신호 기록은 계속)", self.cfg.auto_pause_pf, self.cfg.auto_pause_days));
        }
    }

    fn paused_until(&self, strat: &str, now: i64) -> Option<i64> {
        self.db.get(&format!("pause:{strat}")).and_then(|v| v.parse::<i64>().ok()).filter(|u| *u > now)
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
        let mut cands: Vec<(usize, String, i32, f64, String, i64, String)> = vec![];
        // 상태판: 전략별 비트 조건 · 가까운 후보 · 신호 수
        let mut st_strats: HashMap<String, serde_json::Value> = self.db.get("status").and_then(|s| serde_json::from_str::<serde_json::Value>(&s).ok())
            .and_then(|v| v["strategies"].as_array().cloned())
            .map(|a| a.into_iter().filter_map(|x| Some((x["name"].as_str()?.to_string(), x))).collect()).unwrap_or_default();
        for tf in &due {
            let strats: Vec<_> = self.cfg.strategies.iter().filter(|s| &s.tf == tf).cloned().collect();
            // 비트코인 조건 (전략마다 한 번)
            let mut glob: HashMap<String, Vec<(i32, Vec<crate::diag::Check>)>> = HashMap::new();
            for s in &strats {
                let sides: Vec<i32> = match s.side.as_str() { "both" => vec![1, -1], "short" => vec![-1], _ => vec![1] };
                let mut v = vec![];
                for sd in sides {
                    v.push((sd, self.global_checks(s, sd, now)));
                }
                glob.insert(s.name.clone(), v);
            }
            let mut near: HashMap<String, Vec<(f64, serde_json::Value)>> = HashMap::new();
            let mut n_sig: HashMap<String, usize> = HashMap::new();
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
                    // 조건별 판정 (진입 근거 · 가까운 후보)
                    for (sd, g) in glob.get(&s.name).cloned().unwrap_or_default() {
                        let mut ch = crate::diag::base_checks(&bars, s, sd);
                        ch.extend(g.clone());
                        if ch.iter().filter(|c| !c.ok).count() == 0 || sig == sd {
                            ch.extend(self.htf_checks(sym, s, sd, now));
                        }
                        let fails = ch.iter().filter(|c| !c.ok).count();
                        // 가까운 후보: 하나만 모자라고, 조건이 3개 이상이거나 진입 신호 자체는 이미 맞은 것
                        let trig_ok = ch.first().map(|c| c.ok).unwrap_or(false);
                        if sig == sd || (fails == 1 && (ch.len() >= 3 || trig_ok)) {
                            let gap: f64 = ch.iter().map(|c| if c.gap.is_finite() { c.gap } else { 0.0 }).sum();
                            let item = serde_json::json!({"symbol": sym, "side": sd, "passed": ch.len() - fails, "total": ch.len(), "checks": ch});
                            near.entry(s.name.clone()).or_default().push((if sig == sd { -1.0 } else { fails as f64 * 1000.0 + gap }, item));
                        }
                        if sig == sd {
                            let info = crate::diag::summary(&ch);
                            *n_sig.entry(s.name.clone()).or_default() += 1;
                            let id = self.db.add_signal(now, sym, &s.name, sig, px, false, &info);
                            if s.trade && self.paused_until(&s.name, now).is_none() {
                                cands.push((rank, sym.clone(), sig, px, s.name.clone(), id, info));
                            }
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
            for s in &strats {
                let mut v = near.remove(&s.name).unwrap_or_default();
                v.sort_by(|a, b| a.0.total_cmp(&b.0));
                let g: Vec<serde_json::Value> = glob.get(&s.name).cloned().unwrap_or_default().into_iter()
                    .map(|(sd, ch)| serde_json::json!({"side": sd, "checks": ch})).collect();
                st_strats.insert(s.name.clone(), serde_json::json!({
                    "name": s.name, "tf": s.tf, "trade": s.trade, "scanned_at": now,
                    "paused_until": self.paused_until(&s.name, now),
                    "signals": n_sig.get(&s.name).copied().unwrap_or(0),
                    "global": g,
                    "candidates": v.into_iter().take(8).map(|x| x.1).collect::<Vec<_>>(),
                }));
            }
        }
        // 설정에서 지운 전략은 상태판에서도 빼기
        st_strats.retain(|k, _| self.cfg.strategies.iter().any(|s| &s.name == k));
        let order: Vec<serde_json::Value> = self.cfg.strategies.iter().filter_map(|s| st_strats.get(&s.name).cloned()).collect();
        let tfs: Vec<String> = { let mut t: Vec<String> = self.cfg.strategies.iter().map(|s| s.tf.clone()).collect(); t.sort(); t.dedup(); t };
        self.db.set("status", &serde_json::json!({"time": now, "universe": universe.len(), "tfs": tfs, "strategies": order}).to_string());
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
        for (_, sym, side, px, strat, id, info) in cands {
            if opened >= self.cfg.max_new_per_scan || open_syms.len() >= self.cfg.max_positions {
                break;
            }
            if open_syms.contains(&sym) {
                continue;
            }
            let now = self.m.now_ms();
            if self.try_open(&sym, side, px, &strat, now, &info) {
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

    /// 대시보드 '긴급 전체 청산' 버튼: 봇이 연 포지션 전부 시장가로 정리 + 신규 진입 정지
    fn close_all_if_requested(&mut self) {
        if self.db.get("close_all").as_deref() != Some("1") {
            return;
        }
        self.db.set("close_all", "0");
        self.db.set("halt", "1");
        let now = self.m.now_ms();
        let pos = self.db.positions();
        self.log(now, "warn", &format!("긴급 전체 청산 요청 → 포지션 {}개 정리 + 신규 진입 정지", pos.len()));
        for p in pos {
            let px = if p.mark > 0.0 { p.mark } else { p.entry };
            match self.b.close(&p, px, now) {
                Ok((exit, pnl)) => self.record_close(&p, now, exit, pnl, "긴급 청산"),
                Err(e) => self.log(now, "error", &format!("{} 긴급 청산 실패: {e} — 거래소에서 직접 정리하세요", p.symbol)),
            }
        }
    }

    /// " (≈1,234원)" — 환율 모르면 빈 문자열
    fn krw_s(&self, usdt: f64) -> String {
        if self.krw > 0.0 && self.cfg.krw_source != "off" {
            format!(" (≈{})", crate::krw::won(usdt, self.krw))
        } else {
            String::new()
        }
    }

    /// 잔액 · 미실현 손익 · 평가금액 + 원화 환율 (대시보드용)
    fn update_account(&mut self, now: i64) {
        if self.cfg.krw_source != "off" && now - self.krw_at > 300_000 && !self.quiet {
            self.krw_at = now;
            if let Some(r) = crate::krw::fetch(&self.cfg.krw_source) {
                self.krw = r;
            }
        }
        if now - self.account_at < 15_000 {
            return;
        }
        self.account_at = now;
        let Ok(avail) = self.b.balance(&self.db) else { return };
        let pos = self.db.positions();
        let margin: f64 = pos.iter().map(|p| p.margin).sum();
        let upnl: f64 = pos.iter().map(|p| p.margin * p.margin_pct(p.mark) / 100.0).sum();
        self.db.set(
            "account",
            &serde_json::json!({"available": avail, "margin": margin, "upnl": upnl, "equity": avail + margin + upnl, "time": now,
                "krw": if self.cfg.krw_source != "off" && self.krw > 0.0 { Some(self.krw) } else { None }, "krw_source": self.cfg.krw_source}).to_string(),
        );
    }

    /// 매일 정해진 시각(한국시간)에 어제 정산 보내기
    fn daily_report(&mut self, now: i64) {
        if !self.cfg.daily_report {
            return;
        }
        let kst_hour = ((now + KST) % DAY) / 3_600_000;
        let today = Self::day_start(now);
        if kst_hour < self.cfg.daily_report_hour as i64 || self.db.get("report_day").and_then(|v| v.parse::<i64>().ok()) == Some(today) {
            return;
        }
        self.db.set("report_day", &today.to_string());
        let y = today - DAY;
        let mode = self.b.mode().to_string();
        let (n, pnl, wins, liqs): (i64, f64, i64, i64) = self
            .db
            .c
            .query_row(
                "SELECT COUNT(*), COALESCE(SUM(pnl),0), COALESCE(SUM(pnl>0),0), COALESCE(SUM(reason='강제청산'),0) FROM trades WHERE mode=? AND close_time>=? AND close_time<?",
                rusqlite::params![mode, y, today],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
            )
            .unwrap_or((0, 0.0, 0, 0));
        let eq: Option<f64> = self.db.c.query_row("SELECT balance FROM equity ORDER BY time DESC LIMIT 1", [], |r| r.get(0)).ok();
        let total: f64 = self.db.sum_pnl_since(0, &mode);
        let open = self.db.positions();
        let d = chrono::DateTime::from_timestamp_millis(y + KST).map(|d| d.format("%m월 %d일").to_string()).unwrap_or_default();
        let mut msg = format!(
            "{d} 정산 · 거래 {n}건 · 승률 {} · 손익 {pnl:+.2} USDT{} · 강제청산 {liqs}회\n평가금액 {} USDT{} · 누적 손익 {total:+.2}{} · 열린 포지션 {}개",
            if n > 0 { format!("{:.0}%", wins as f64 / n as f64 * 100.0) } else { "-".into() },
            self.krw_s(pnl),
            eq.map(|e| format!("{e:.2}")).unwrap_or("-".into()),
            eq.map(|e| self.krw_s(e)).unwrap_or_default(),
            self.krw_s(total),
            open.len()
        );
        for p in open.iter().take(5) {
            msg.push_str(&format!("\n · {} {} {:+.1}%", p.symbol, if p.side > 0 { "LONG" } else { "SHORT" }, p.margin_pct(p.mark)));
        }
        self.log(now, "report", &msg);
    }

    /// 매주 자동 조정 (별도 스레드)
    fn maybe_tune(&mut self, now: i64) {
        static RUNNING: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);
        if !self.cfg.auto_tune || self.quiet || self.cfg_path.is_empty() || RUNNING.load(std::sync::atomic::Ordering::SeqCst) {
            return;
        }
        let last = self.db.get("tune_at").and_then(|v| v.parse::<i64>().ok()).unwrap_or(0);
        if now - last < 7 * DAY {
            return;
        }
        self.db.set("tune_at", &now.to_string());
        RUNNING.store(true, std::sync::atomic::Ordering::SeqCst);
        self.log(now, "info", "자동 조정 시작 (최근 150일 데이터로 9가지 시험 · 몇 분 걸림)");
        let (cfg, path, n, dbp) = (self.cfg.clone(), self.cfg_path.clone(), self.notifier.clone(), self.cfg.db_path.clone());
        std::thread::spawn(move || {
            let msg = match crate::backtest::tune(&cfg) {
                Ok(Some(m)) if m.starts_with("APPLY|") => {
                    let p: Vec<&str> = m.splitn(5, '|').collect();
                    let (idx, lv, tp) = (p[1].parse::<usize>().unwrap_or(0), p[2].parse::<f64>().unwrap_or(0.0), p[3].parse::<f64>().unwrap_or(0.0));
                    match Config::load(&path) {
                        Ok(mut c) if idx < c.strategies.len() => {
                            c.strategies[idx].level = lv;
                            c.strategies[idx].tp_margin_pct = Some(tp);
                            let _ = std::fs::write(&path, serde_json::to_string_pretty(&c).unwrap());
                            format!("자동 조정 적용: {}", p[4])
                        }
                        _ => "자동 조정: 설정파일을 못 읽어서 적용 못 함".into(),
                    }
                }
                Ok(Some(m)) => format!("자동 조정: {m}"),
                Ok(None) => "자동 조정: 조정할 전략이 없음 (실제 진입하는 RSI 전략만 조정)".into(),
                Err(e) => format!("자동 조정 실패: {e}"),
            };
            if let Ok(c) = rusqlite::Connection::open(&dbp) {
                let _ = c.execute("INSERT INTO events(time,level,msg) VALUES(?,?,?)", rusqlite::params![crate::binance::now_ms(), "warn", msg]);
            }
            n.send(&format!("🛠 [VANTA] {msg}"));
            RUNNING.store(false, std::sync::atomic::Ordering::SeqCst);
        });
    }

    pub fn tick(&mut self) {
        self.reload_config();
        // 자동 설정: 평가금액에 맞춰 증거금·포지션 수·한도 (파일은 그대로)
        if self.cfg.auto_risk != "off" {
            let eq = self.db.c.query_row("SELECT balance FROM equity ORDER BY time DESC LIMIT 1", [], |r| r.get::<_, f64>(0)).unwrap_or(self.cfg.paper_start_balance.max(10.0));
            let before = self.cfg.min_quote_volume_24h;
            self.cfg.apply_auto(eq);
            if (before - self.cfg.min_quote_volume_24h).abs() > 1_000_000.0 {
                self.universe_at = 0;
            }
            let c = &self.cfg;
            self.db.set("effective", &serde_json::json!({"leverage": c.leverage, "margin": c.margin_per_trade_usdt, "margin_pct": c.margin_pct_of_equity, "max_positions": c.max_positions,
                "max_new": c.max_new_per_scan, "daily_loss": c.daily_loss_limit_usdt, "max_liq": c.max_liquidations_per_day, "min_qv": c.min_quote_volume_24h, "equity": eq}).to_string());
        } else {
            self.db.set("effective", "null");
        }
        self.maybe_tune(self.m.now_ms());
        let now = self.m.now_ms();
        if now - self.notifier_at > 60_000 {
            self.notifier_at = now;
            self.notifier = crate::notify::Notifier::load(&self.cfg.discord_webhook_env); // 설정 화면에서 바꾼 알림 주소 반영
        }
        self.update_account(now);
        for w in self.b.maintain(&self.db, now) {
            self.log(now, "warn", &w);
        }
        self.close_all_if_requested();
        self.daily_report(now);
        for (name, r) in [("포지션 관리", self.manage()), ("스캔", self.scan()), ("기록", self.housekeeping())] {
            if let Err(e) = r {
                self.log(now, "error", &format!("{name} 오류: {e}"));
            }
        }
    }
}
