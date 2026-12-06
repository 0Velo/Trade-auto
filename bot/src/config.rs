use serde::{Deserialize, Serialize};

fn d_true() -> bool {
    true
}
fn d_both() -> String {
    "both".into()
}
fn d_ema() -> String {
    "ema200".into()
}
fn d_one() -> f64 {
    1.0
}

#[derive(Deserialize, Serialize, Clone, Debug)]
pub struct StratCfg {
    pub name: String,
    pub tf: String,
    pub trigger: String,
    #[serde(default)]
    pub level: f64,
    #[serde(default = "d_ema")]
    pub trend: String,
    #[serde(default = "d_both")]
    pub side: String,
    #[serde(default = "d_one")]
    pub vol_cap: f64,
    /// false 면 신호만 기록 (성적표용 관찰 전략)
    #[serde(default = "d_true")]
    pub trade: bool,
    // ----- 추가 필터 (없으면 null) -----
    /// 코인 4시간봉 종가가 EMA200 보다 x% 이상 위 (롱) / 아래 (숏)
    #[serde(default)]
    pub htf_ema_gap_min_pct: Option<f64>,
    /// 비트코인 4시간봉 종가가 EMA200 보다 x% 이상 위 (롱) / 아래 (숏)
    #[serde(default)]
    pub btc_ema_gap_min_pct: Option<f64>,
    /// 코인 하루 변동성(최근 7일, %) 이 x 이상
    #[serde(default)]
    pub min_daily_vol_pct: Option<f64>,
    /// 최근 24시간 등락이 x% 보다 커야 (롱) / -x% 보다 작아야 (숏). 예: -8 → 24시간에 8% 넘게 빠진 코인은 롱 안 함
    #[serde(default)]
    pub min_ret_24h_pct: Option<f64>,
    /// 이 전략 포지션만 따로 적용할 익절 (증거금 %). null 이면 공통 설정
    #[serde(default)]
    pub tp_margin_pct: Option<f64>,
    /// 이 전략 포지션만 따로 적용할 최대 보유시간. null 이면 공통 설정
    #[serde(default)]
    pub max_hold_hours: Option<f64>,
    /// 거래량 돌파(vbrk): 거래량이 직전 20봉 평균의 몇 배 이상
    #[serde(default)]
    pub vol_mult: Option<f64>,
    /// 비트코인이 최근 N일 평균 위면 롱만, 아래면 숏만
    #[serde(default)]
    pub btc_sma_days: Option<f64>,
    /// 이 전략만 따로 적용할 손절 / 트레일링 (증거금 %). null 이면 공통 설정
    #[serde(default)]
    pub stop_margin_pct: Option<f64>,
    #[serde(default)]
    pub trail_start_pct: Option<f64>,
    #[serde(default)]
    pub trail_gap_pct: Option<f64>,
}

/// 청산 규칙. 모든 % 는 증거금 기준 (10배에서 가격 1% = 증거금 10%). 0 = 끔.
#[derive(Deserialize, Serialize, Clone, Debug, Default)]
pub struct Exits {
    pub tp_margin_pct: f64,
    #[serde(default)]
    pub stop_margin_pct: f64,
    #[serde(default)]
    pub breakeven_trigger_pct: f64,
    #[serde(default)]
    pub breakeven_floor_pct: f64,
    #[serde(default)]
    pub trail_start_pct: f64,
    #[serde(default)]
    pub trail_gap_pct: f64,
    #[serde(default)]
    pub max_hold_hours: f64,
}

#[derive(Deserialize, Serialize, Clone, Debug)]
pub struct Config {
    /// binance | bybit | okx | bitget
    #[serde(default = "d_ex")]
    pub exchange: String,
    /// paper | demo | live
    pub mode: String,
    #[serde(default)]
    pub i_understand_live_risk: bool,
    pub leverage: u32,
    pub margin_per_trade_usdt: f64,
    /// 설정하면 거래당 증거금 = 평가금액 × 이 % (복리). null 이면 margin_per_trade_usdt 고정
    #[serde(default)]
    pub margin_pct_of_equity: Option<f64>,
    pub max_positions: usize,
    pub max_new_per_scan: usize,
    pub daily_loss_limit_usdt: f64,
    pub max_liquidations_per_day: u32,
    pub min_quote_volume_24h: f64,
    #[serde(default)]
    pub exclude: Vec<String>,
    /// 이 코인만 거래 (비우면 거래대금 조건에 맞는 전체). 예: ["BTCUSDT","ETHUSDT"]
    #[serde(default)]
    pub only_symbols: Vec<String>,
    pub exits: Exits,
    pub strategies: Vec<StratCfg>,
    #[serde(default)]
    pub paper_start_balance: f64,
    pub dashboard_port: u16,
    pub db_path: String,
    /// 디스코드 웹훅 URL 을 담은 환경변수 이름 (URL 자체는 설정파일에 넣지 않음)
    #[serde(default)]
    pub discord_webhook_env: String,
    #[serde(default = "d_check_tf")]
    pub check_tf: String,
    #[serde(default = "d_kl")]
    pub kline_limit: usize,
    /// 전략 자동 정지: 최근 N건 손익비가 기준 아래면 그 전략만 며칠 쉼
    #[serde(default = "d_true")]
    pub auto_pause: bool,
    #[serde(default = "d_ap_n")]
    pub auto_pause_trades: usize,
    #[serde(default = "d_ap_pf")]
    pub auto_pause_pf: f64,
    #[serde(default = "d_ap_days")]
    pub auto_pause_days: f64,
    // ----- 자동 설정 -----
    /// off | safe | normal | aggressive — 켜면 증거금·포지션 수·하루 한도·거래대금 하한을 평가금액에 맞춰 봇이 정함
    #[serde(default = "d_off")]
    pub auto_risk: String,
    /// 매주 최근 데이터로 진입 기준값·익절을 시험해서, 검증 구간에서도 나을 때만 바꿈
    #[serde(default)]
    pub auto_tune: bool,
    /// 원화 환산: upbit (업비트 USDT 시세, 김프 포함) | fx (달러 환율) | off
    #[serde(default = "d_krw")]
    pub krw_source: String,
    // ----- 시스템 -----
    /// 봇이 켜져 있는 동안 PC 절전 막기
    #[serde(default = "d_true")]
    pub prevent_sleep: bool,
    /// 윈도우 로그인 때 자동 실행
    #[serde(default)]
    pub autostart: bool,
    // ----- 알림 (텔레그램 / 디스코드 주소는 암호화 키 파일에) -----
    #[serde(default = "d_true")]
    pub notify_trades: bool,
    #[serde(default = "d_true")]
    pub notify_errors: bool,
    #[serde(default = "d_true")]
    pub daily_report: bool,
    /// 한국시간 몇 시에 어제 정산을 보낼지
    #[serde(default = "d_report_hour")]
    pub daily_report_hour: u32,
    // ----- 폰 접속 -----
    /// 같은 와이파이의 폰·다른 PC 에서 대시보드 열기 (비밀번호 필수, 재시작 필요)
    #[serde(default)]
    pub remote_access: bool,
    #[serde(default)]
    pub dashboard_password_hash: String,
    #[serde(default)]
    pub dashboard_password_salt: String,
    // ----- 업데이트 -----
    #[serde(default = "d_true")]
    pub check_updates: bool,
    #[serde(default = "d_repo")]
    pub update_repo: String,
}
fn d_krw() -> String {
    "upbit".into()
}
fn d_off() -> String {
    "off".into()
}
fn d_report_hour() -> u32 {
    9
}
fn d_repo() -> String {
    "0Velo/trade-auto".into()
}
fn d_ap_n() -> usize {
    20
}
fn d_ap_pf() -> f64 {
    0.9
}
fn d_ap_days() -> f64 {
    7.0
}
fn d_ex() -> String {
    "binance".into()
}
fn d_check_tf() -> String {
    "1m".into()
}
fn d_kl() -> usize {
    1000
}

/// 위험도별 자동 값: (증거금 % , 최대 포지션, 한 번에 새로, 하루 손실 % , 하루 강제청산)
pub fn risk_preset(r: &str) -> Option<(f64, usize, usize, f64, u32)> {
    match r {
        "safe" => Some((5.0, 4, 2, 10.0, 1)),
        "normal" => Some((10.0, 5, 2, 20.0, 1)),
        "aggressive" => Some((15.0, 8, 3, 30.0, 2)),
        _ => None,
    }
}

impl Config {
    /// 자동 설정이 켜져 있으면 평가금액에 맞춰 값 덮어쓰기 (파일은 안 바꿈)
    pub fn apply_auto(&mut self, equity: f64) {
        let Some((m, maxp, newp, loss_pct, liq)) = risk_preset(&self.auto_risk) else { return };
        self.leverage = 10; // 전략 검증이 10배 기준 (익절 +10% = 가격 +1%)
        self.margin_pct_of_equity = Some(m);
        // 바이낸스 최소 주문(대부분 5달러) 을 넘기게
        self.margin_per_trade_usdt = (equity * m / 100.0).max(6.0 / self.leverage as f64);
        self.max_positions = maxp;
        self.max_new_per_scan = newp;
        self.daily_loss_limit_usdt = (equity * loss_pct / 100.0).max(5.0);
        self.max_liquidations_per_day = liq;
        // 계좌가 클수록 거래가 많은 코인만 (체결 미끄러짐 줄이기)
        self.min_quote_volume_24h = 5_000_000.0 + equity * 1_000.0;
    }

    pub fn load(path: &str) -> Result<Config, String> {
        let s = std::fs::read_to_string(path).map_err(|e| format!("설정파일 {path} 읽기 실패: {e}"))?;
        let c: Config = serde_json::from_str(&s).map_err(|e| format!("설정파일 형식 오류: {e}"))?;
        c.validate()?;
        Ok(c)
    }

    pub fn validate(&self) -> Result<(), String> {
        if !["signal", "paper", "demo", "live"].contains(&self.mode.as_str()) {
            return Err("mode 는 signal / paper / demo / live 중 하나".into());
        }
        if !crate::exchange::EXCHANGES.contains(&self.exchange.as_str()) {
            return Err("exchange 는 binance / bybit / okx / bitget 중 하나".into());
        }
        if self.mode == "demo" && !crate::exchange::supports_demo(&self.exchange) {
            return Err(format!("{}은(는) 데모 모드를 지원하지 않아요 (페이퍼로 먼저 확인)", crate::exchange::label(&self.exchange)));
        }
        if self.mode == "live" && !self.i_understand_live_risk {
            return Err("실전(live) 모드는 설정에 \"i_understand_live_risk\": true 가 있어야 켜져요".into());
        }
        if !(1..=125).contains(&self.leverage) {
            return Err("leverage 1~125".into());
        }
        if self.margin_per_trade_usdt <= 0.0 || self.max_positions == 0 {
            return Err("margin_per_trade_usdt, max_positions 확인".into());
        }
        let liq = (1.0 - 0.005 * self.leverage as f64) * 100.0; // 대략 청산까지 증거금 % (유지증거금률 0.5%)
        if self.exits.stop_margin_pct > 0.0 && self.exits.stop_margin_pct >= liq {
            return Err(format!("stop_margin_pct({}) 가 청산 거리(~{liq:.0}%) 보다 멀어요", self.exits.stop_margin_pct));
        }
        for s in &self.strategies {
            if !["15m", "30m", "1h", "2h", "4h"].contains(&s.tf.as_str()) {
                return Err(format!("전략 {} 의 tf 는 15m/30m/1h/2h/4h", s.name));
            }
            if !["rsi2", "rsi14", "pull", "brk", "vbrk", "bb", "any"].contains(&s.trigger.as_str()) {
                return Err(format!("전략 {} 의 trigger 알 수 없음", s.name));
            }
        }
        for s in &self.strategies {
            if !["long", "short", "both"].contains(&s.side.as_str()) {
                return Err(format!("전략 {} 의 side 는 long / short / both", s.name));
            }
            if let Some(st) = s.stop_margin_pct {
                if st >= liq {
                    return Err(format!("전략 {} 손절({st}%) 이 청산 거리(~{liq:.0}%) 보다 멀어요", s.name));
                }
            }
        }
        if self.remote_access && self.dashboard_password_hash.is_empty() {
            return Err("폰 접속을 켜려면 대시보드 비밀번호를 먼저 정해야 해요".into());
        }
        if !["off", "safe", "normal", "aggressive"].contains(&self.auto_risk.as_str()) {
            return Err("auto_risk 는 off / safe / normal / aggressive".into());
        }
        if !["upbit", "fx", "off"].contains(&self.krw_source.as_str()) {
            return Err("krw_source 는 upbit / fx / off".into());
        }
        if self.daily_report_hour > 23 {
            return Err("daily_report_hour 는 0~23".into());
        }
        if !self.strategies.iter().any(|s| s.trade) {
            return Err("trade: true 인 전략이 하나는 있어야 해요".into());
        }
        Ok(())
    }
}

pub fn tf_ms(tf: &str) -> i64 {
    let (n, u) = tf.split_at(tf.len() - 1);
    let n: i64 = n.parse().unwrap_or(1);
    n * match u {
        "m" => 60_000,
        "h" => 3_600_000,
        "d" => 86_400_000,
        _ => 60_000,
    }
}
