#![cfg_attr(windows, windows_subsystem = "windows")]
mod backtest;
mod binance;
mod bitget;
mod bybit;
mod exchange;
#[cfg(windows)]
mod gui;
mod okx;
mod bot;
mod broker;
mod config;
mod dashboard;
mod db;
mod diag;
mod indicators;
mod keystore;
mod krw;
mod market;
mod notify;
mod replay;
mod system;

use std::cell::Cell;
use std::rc::Rc;
use std::time::Duration;

use bot::Bot;
use broker::{Live, Paper};
use config::{tf_ms, Config};
use db::Db;

const HELP: &str = "VANTA — 코인 선물 자동매매

사용법:
  vanta run [설정파일]                     봇 실행 (기본 설정파일: config.json)
  vanta replay [설정파일] --data 폴더 --from 2025-07-01 --to 2025-08-01 [--coins BTC,ETH,...] [--serve]
                                          과거 데이터로 봇 전체를 돌려보기 (페이퍼 체결)
  vanta check [설정파일]                   설정 검사 + (demo/live 면) API 키·잔고 확인만
  vanta serve [설정파일]                   봇 없이 대시보드만 (기록 보기)

API 키: 대시보드 → 설정 → API 키 (윈도우는 암호화 저장) 또는 환경변수 BINANCE_API_KEY, BINANCE_API_SECRET
긴급 정지: 실행 폴더에 STOP 파일을 만들면 신규 진입 중단 (열린 포지션 관리는 계속)";

/// 더블클릭으로 켰을 때 오류 창이 바로 닫히지 않게
fn pause_exit(code: i32) -> ! {
    if cfg!(windows) {
        eprintln!("\n엔터를 누르면 닫혀요");
        let mut s = String::new();
        let _ = std::io::stdin().read_line(&mut s);
    }
    std::process::exit(code)
}

/// 주소창 없는 "프로그램 창"으로 대시보드 열기.
/// 윈도우: Edge(모든 윈10/11 기본 탑재) → 크롬 순서로 --app 모드, 없으면 기본 브라우저.
fn open_browser(url: &str) {
    #[cfg(windows)]
    {
        let mut cands: Vec<String> = Vec::new();
        for var in ["ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"] {
            if let Ok(base) = std::env::var(var) {
                cands.push(format!(r"{base}\Microsoft\Edge\Application\msedge.exe"));
                cands.push(format!(r"{base}\Google\Chrome\Application\chrome.exe"));
            }
        }
        // 창 전용 프로필 → 평소 브라우저랑 섞이지 않고 작업표시줄에 따로 뜸, 창 크기도 기억
        let profile = std::env::var("LOCALAPPDATA").map(|b| format!(r"{b}\VANTA\window")).unwrap_or_default();
        for c in cands {
            if std::path::Path::new(&c).exists() {
                let mut cmd = std::process::Command::new(&c);
                cmd.arg(format!("--app={url}")).arg("--window-size=1400,900").arg("--no-first-run").arg("--no-default-browser-check");
                if !profile.is_empty() {
                    cmd.arg(format!("--user-data-dir={profile}"));
                }
                if cmd.spawn().is_ok() {
                    return;
                }
            }
        }
        use std::os::windows::process::CommandExt;
        let _ = std::process::Command::new("cmd").args(["/C", "start", "", url]).creation_flags(0x0800_0000).spawn();
    }
    #[cfg(target_os = "macos")]
    let _ = std::process::Command::new("open").arg(url).spawn();
    #[cfg(all(unix, not(target_os = "macos")))]
    let _ = std::process::Command::new("xdg-open").arg(url).stdout(std::process::Stdio::null()).stderr(std::process::Stdio::null()).spawn();
}

/// 이미 VANTA 가 이 포트에서 돌고 있는지 (두 번 더블클릭한 경우)
fn vanta_running(port: u16) -> bool {
    ureq::get(&format!("http://127.0.0.1:{port}/manifest.json"))
        .timeout(Duration::from_secs(2))
        .call()
        .ok()
        .and_then(|r| r.into_string().ok())
        .map(|b| b.contains("VANTA"))
        .unwrap_or(false)
}

fn supervise(args: &[String]) {
    let exe = std::env::current_exe().expect("exe 경로");
    let mut extra: Vec<String> = args[1..].to_vec();
    if extra.is_empty() {
        extra.push("run".into());
    }
    let mut fails = 0u32;
    let mut first = true;
    loop {
        let mut a = extra.clone();
        if !first && !a.iter().any(|x| x == "--no-browser") {
            a.push("--no-browser".into()); // 다시 켤 때는 브라우저 또 안 열기
        }
        let started = std::time::Instant::now();
        let a: Vec<String> = a.into_iter().filter(|x| x != "--console").collect();
        let st = std::process::Command::new(&exe).args(&a).env("VANTA_CHILD", "1").status();
        first = false;
        let code = st.as_ref().ok().and_then(|s| s.code());
        match code {
            Some(0) => return,
            Some(2) | Some(3) => {
                // 설정 오류 / 이미 실행 중 → 다시 켜도 소용없음
                pause_exit(code.unwrap());
            }
            _ => {
                fails = if started.elapsed().as_secs() > 600 { 1 } else { fails + 1 };
                let wait = (10 * fails as u64).min(120);
                eprintln!("\n⚠ 봇이 멈췄어요 (코드 {code:?}). {wait}초 뒤 자동으로 다시 켜요. 열린 포지션은 기록에 있어서 이어서 관리해요.\n");
                std::thread::sleep(Duration::from_secs(wait));
            }
        }
    }
}

fn arg_val(args: &[String], k: &str) -> Option<String> {
    args.iter().position(|a| a == k).and_then(|i| args.get(i + 1).cloned())
}

fn day_ms(s: &str) -> i64 {
    chrono::NaiveDate::parse_from_str(s, "%Y-%m-%d").map(|d| d.and_hms_opt(0, 0, 0).unwrap().and_utc().timestamp_millis()).unwrap_or_else(|_| panic!("날짜 형식 YYYY-MM-DD: {s}"))
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    // 더블클릭(인자 없음) = run
    let cmd = args.get(1).map(String::as_str).unwrap_or("run");
    let mut cfg_path = args.get(2).filter(|a| !a.starts_with("--")).cloned().unwrap_or_else(|| "config.json".into());
    if cmd == "help" || cmd == "-h" || cmd == "--help" {
        println!("{HELP}");
        return;
    }
    // 설정파일을 절대경로로 주면 (자동 실행) 그 폴더에서 일함
    let pth = std::path::Path::new(&cfg_path);
    if pth.is_absolute() {
        if let (Some(dir), Some(name)) = (pth.parent(), pth.file_name()) {
            let _ = std::env::set_current_dir(dir);
            cfg_path = name.to_string_lossy().into_owned();
        }
    }
    let is_child = std::env::var("VANTA_CHILD").is_ok();
    let console = args.iter().any(|a| a == "--console");
    #[cfg(not(windows))]
    let _ = console;
    // 윈도우: exe 는 창 프로그램이라 콘솔이 없음 → 명령줄에서 쓸 때(replay 등)는 부른 콘솔에 붙음
    #[cfg(windows)]
    if !is_child && (cmd != "run" || console) {
        use windows_sys::Win32::System::Console::{AllocConsole, AttachConsole, ATTACH_PARENT_PROCESS};
        unsafe {
            if AttachConsole(ATTACH_PARENT_PROCESS) == 0 && console {
                AllocConsole();
            }
        }
    }
    if !std::path::Path::new(&cfg_path).exists() && (cmd == "run" || cmd == "serve") {
        std::fs::write(&cfg_path, include_str!("../config.example.json")).expect("기본 설정파일 만들기 실패");
        println!("{cfg_path} 가 없어서 기본 설정(페이퍼 모드)으로 만들었어요. 대시보드 → 설정에서 바꿀 수 있어요.");
    }
    // 자동 복구: 실행(run) 은 감시 프로세스가 봇 프로세스를 띄우고, 봇이 비정상으로 꺼지면 다시 켬
    if cmd == "run" && !is_child {
        #[cfg(windows)]
        if !console {
            // 프로그램 창 + 트레이 (자동 실행으로 켜졌으면 트레이에만)
            let port = match Config::load(&cfg_path) {
                Ok(c) => c.dashboard_port,
                Err(e) => {
                    gui::msg(&format!("설정 파일 오류\n\n{e}\n\nconfig.json 을 지우고 다시 켜면 기본값으로 만들어져요."), windows_sys::Win32::UI::WindowsAndMessaging::MB_ICONERROR);
                    std::process::exit(2);
                }
            };
            gui::main(cfg_path, port, args.iter().any(|a| a == "--no-browser"));
            return;
        }
        supervise(&args);
        return;
    }
    // 키 파일은 설정파일과 같은 폴더
    keystore::init(std::path::Path::new(&cfg_path).with_file_name("vanta.keys").to_string_lossy().into_owned());
    let mut cfg = match Config::load(&cfg_path) {
        Ok(c) => c,
        Err(e) => {
            eprintln!("{e}");
            pause_exit(2);
        }
    };
    let stop_file = "STOP".to_string();
    match cmd {
        "run" | "check" => run(cfg, cfg_path, stop_file, cmd == "check"),
        "replay" => {
            let data = arg_val(&args, "--data").unwrap_or_else(|| "data".into());
            let from = day_ms(&arg_val(&args, "--from").expect("--from 필요"));
            let to = day_ms(&arg_val(&args, "--to").expect("--to 필요"));
            let coins: Vec<String> = arg_val(&args, "--coins")
                .map(|s| s.split(',').map(|x| x.trim().to_uppercase()).collect())
                .unwrap_or_else(|| {
                    let mut v: Vec<String> = std::fs::read_dir(&data)
                        .map(|rd| rd.filter_map(|e| e.ok()?.file_name().into_string().ok()).filter_map(|n| n.strip_suffix("USDT_15m.csv.gz").map(String::from)).collect())
                        .unwrap_or_default();
                    v.sort();
                    v
                });
            cfg.mode = "paper".into();
            cfg.check_tf = "15m".into();
            if cfg.db_path == "vanta.db" {
                cfg.db_path = "replay.db".into();
            }
            let _ = std::fs::remove_file(&cfg.db_path);
            replay_run(cfg.clone(), &data, &coins, from, to);
            if args.iter().any(|a| a == "--serve") {
                let srv = tiny_http::Server::http(format!("127.0.0.1:{}", cfg.dashboard_port)).expect("포트");
                println!("대시보드: http://127.0.0.1:{}", cfg.dashboard_port);
                dashboard::serve(srv, cfg, cfg_path, stop_file);
            }
        }
        "serve" => {
            let srv = tiny_http::Server::http(format!("127.0.0.1:{}", cfg.dashboard_port)).unwrap_or_else(|e| panic!("포트 {}: {e}", cfg.dashboard_port));
            println!("대시보드: http://127.0.0.1:{}", cfg.dashboard_port);
            dashboard::serve(srv, cfg, cfg_path, stop_file)
        }
        "tune" => {
            // 개발용: 자동 조정 한 번 돌려보기
            println!("{:?}", backtest::tune(&cfg));
        }
        "sigdump" => {
            // 개발용: 파이썬 엔진과 신호 일치 확인. vanta sigdump cfg --data d --coin BTC --from .. --to ..
            let data = arg_val(&args, "--data").unwrap_or_else(|| "data".into());
            let coin = arg_val(&args, "--coin").expect("--coin");
            let (from, to) = (day_ms(&arg_val(&args, "--from").unwrap()), day_ms(&arg_val(&args, "--to").unwrap()));
            let clock = Rc::new(Cell::new(from));
            let s = cfg.strategies[0].clone();
            let mut mk = replay::Replay::load(&data, &[coin], &[s.tf.clone()], clock.clone());
            use market::Market;
            let step = tf_ms(&s.tf);
            let mut t = from;
            while t < to {
                clock.set(t + 5_000);
                let ks: Vec<_> = mk.klines(&format!("{}USDT", arg_val(&args, "--coin").unwrap()), &s.tf, cfg.kline_limit).unwrap().into_iter().filter(|k| k.close_time < t).collect();
                let b = indicators::Bars {
                    open_time: ks.iter().map(|k| k.open_time).collect(),
                    open: ks.iter().map(|k| k.open).collect(),
                    high: ks.iter().map(|k| k.high).collect(),
                    low: ks.iter().map(|k| k.low).collect(),
                    close: ks.iter().map(|k| k.close).collect(),
                    volume: ks.iter().map(|k| k.volume).collect(),
                };
                let sig = indicators::signal_last(&b, &s);
                if sig != 0 {
                    println!("{} {}", b.open_time.last().unwrap(), sig);
                }
                t += step;
            }
        }
        _ => {
            eprintln!("알 수 없는 명령: {cmd}\n\n{HELP}");
            pause_exit(2);
        }
    }
}

fn run(cfg: Config, cfg_path: String, stop_file: String, check_only: bool) {
    let ex = cfg.exchange.clone();
    println!(
        "거래소: {}  모드: {}  레버리지 {}배  증거금 {} USDT/거래  최대 {}포지션",
        exchange::label(&ex), cfg.mode, cfg.leverage, cfg.margin_per_trade_usdt, cfg.max_positions
    );
    let (market, broker): (Box<dyn market::Market>, Box<dyn broker::Broker>) = match cfg.mode.as_str() {
        "paper" | "signal" => (
            exchange::make(&ex, false, None),
            Box::new(Paper { start_balance: cfg.paper_start_balance, check_tf: cfg.check_tf.clone(), exchange: ex.clone(), label: if cfg.mode == "signal" { "signal" } else { "paper" } }),
        ),
        m => {
            let demo = m == "demo";
            let Some((creds, _)) = keystore::load(&ex) else {
                eprintln!("{} API 키가 없어요. 페이퍼 모드로 켜서 대시보드 → 설정 → API 키에 넣어 주세요", exchange::label(&ex));
                pause_exit(2);
            };
            let mut x = exchange::make(&ex, demo, Some(creds));
            if let Err(e) = x.sync_time() {
                eprintln!("{} 접속 실패: {e}", exchange::label(&ex));
                pause_exit(2);
            }
            match x.balance_usdt() {
                Ok(b) => println!("USDT 사용 가능 잔고: {b:.2}"),
                Err(e) => {
                    eprintln!("잔고 조회 실패 (키 권한·IP 제한·데모/실전 키 구분 확인): {e}");
                    pause_exit(2);
                }
            }
            let mut mk = exchange::make(&ex, demo, None);
            mk.sync_time().ok();
            (mk, Box::new(Live { x, mode: m.to_string(), synced_at: binance::now_ms(), orphan_at: 0 }))
        }
    };
    if check_only {
        println!("설정 OK");
        return;
    }
    if cfg.mode == "live" {
        println!("⚠ 실전 모드: 실제 돈으로 주문합니다. 10초 안에 Ctrl+C 로 취소할 수 있어요.");
        std::thread::sleep(Duration::from_secs(10));
    }
    // 대시보드 주소를 먼저 잡기 → 이미 켜져 있으면 두 번 매매하지 않게 여기서 멈춤
    let host = if cfg.remote_access { "0.0.0.0" } else { "127.0.0.1" };
    let server = match tiny_http::Server::http(format!("{host}:{}", cfg.dashboard_port)) {
        Ok(s) => s,
        Err(e) => {
            if vanta_running(cfg.dashboard_port) {
                // 이미 켜져 있음 → 새로 돌리지 않고 창만 다시 띄움
                println!("VANTA 가 이미 실행 중이에요. 창을 다시 열어요.");
                open_browser(&format!("http://127.0.0.1:{}", cfg.dashboard_port));
                std::process::exit(0);
            }
            eprintln!("대시보드 포트 {} 를 쓸 수 없어요: {e}\n이미 VANTA 가 켜져 있거나 다른 프로그램이 쓰는 중이에요. (설정의 dashboard_port 변경)", cfg.dashboard_port);
            pause_exit(3);
        }
    };
    println!("대시보드: http://127.0.0.1:{}", cfg.dashboard_port);
    if cfg.remote_access {
        if let Some(ip) = system::lan_ip() {
            println!("폰 (같은 와이파이): http://{ip}:{}", cfg.dashboard_port);
        }
    }
    let abs_cfg = std::fs::canonicalize(&cfg_path).map(|p| p.to_string_lossy().trim_start_matches(r"\\?\").to_string()).unwrap_or(cfg_path.clone());
    if let Err(e) = system::set_autostart(cfg.autostart, &abs_cfg) {
        eprintln!("자동 실행 설정 실패: {e}");
    }
    let db = Db::open(&cfg.db_path);
    {
        let (c, p, s) = (cfg.clone(), cfg_path.clone(), stop_file.clone());
        std::thread::spawn(move || dashboard::serve(server, c, p, s));
    }
    if !std::env::args().any(|a| a == "--no-browser") {
        std::thread::sleep(Duration::from_millis(400));
        open_browser(&format!("http://127.0.0.1:{}", cfg.dashboard_port));
    }
    let mut bot = Bot::new(cfg, db, market, broker, stop_file);
    bot.cfg_path = cfg_path;
    loop {
        system::prevent_sleep(bot.cfg.prevent_sleep);
        bot.tick();
        std::thread::sleep(Duration::from_secs(5));
    }
}

fn replay_run(cfg: Config, data: &str, coins: &[String], from: i64, to: i64) {
    let clock = Rc::new(Cell::new(from));
    let mut tfs: Vec<String> = cfg.strategies.iter().map(|s| s.tf.clone()).collect();
    tfs.push("15m".into());
    if cfg.strategies.iter().any(|s| s.htf_ema_gap_min_pct.is_some() || s.btc_ema_gap_min_pct.is_some()) {
        tfs.push("4h".into());
    }
    tfs.sort();
    tfs.dedup();
    println!("데이터 읽는 중... ({}개 코인, {:?})", coins.len(), tfs);
    let mk = replay::Replay::load(data, coins, &tfs, clock.clone());
    let db = Db::open(&cfg.db_path);
    let mut bot = Bot::new(cfg.clone(), db, Box::new(mk), Box::new(Paper { start_balance: cfg.paper_start_balance, check_tf: "15m".into(), exchange: cfg.exchange.clone(), label: "paper" }), "STOP_REPLAY_UNUSED".into());
    bot.quiet = true;
    let step = tf_ms("15m");
    let mut t = from / step * step;
    let started = std::time::Instant::now();
    while t < to {
        clock.set(t + 5_000);
        bot.tick();
        t += step;
    }
    let c = &bot.db.c;
    let (n, pnl, wins, liqs): (i64, f64, i64, i64) = c
        .query_row("SELECT COUNT(*), COALESCE(SUM(pnl),0), COALESCE(SUM(pnl>0),0), COALESCE(SUM(reason='강제청산'),0) FROM trades", [], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)))
        .unwrap();
    let open = bot.db.positions().len();
    println!(
        "리플레이 끝 ({:.1}초): 거래 {n}건 · 승률 {:.1}% · 강제청산 {liqs}건 · 손익 {pnl:+.2} USDT (시작 {} USDT) · 미청산 {open}개",
        started.elapsed().as_secs_f64(),
        if n > 0 { wins as f64 / n as f64 * 100.0 } else { 0.0 },
        cfg.paper_start_balance
    );
}
