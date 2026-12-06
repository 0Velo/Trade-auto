//! 대시보드: http://127.0.0.1:{port} (내 컴퓨터에서만 접속). DB 를 읽어서 JSON 으로 내보내고 HTML 한 장이 그려줌.
use rusqlite::{params, Connection};
use serde_json::{json, Value};
use std::io::Read;
use tiny_http::{Header, Method, Response, Server};

use crate::config::Config;
use std::collections::HashSet;
use std::sync::{Arc, Mutex, OnceLock};

const VERSION: &str = env!("CARGO_PKG_VERSION");

/// GitHub 최신 릴리스 (6시간마다 확인): (확인 시각, 최신 태그)
static UPDATE: OnceLock<Mutex<(i64, Option<String>)>> = OnceLock::new();

fn newer(latest: &str, cur: &str) -> bool {
    let p = |v: &str| -> Vec<u64> { v.trim_start_matches('v').split('.').map(|x| x.parse().unwrap_or(0)).collect() };
    p(latest) > p(cur)
}

fn update_info(cfg: &Config) -> Value {
    if !cfg.check_updates || cfg.update_repo.is_empty() {
        return Value::Null;
    }
    let m = UPDATE.get_or_init(|| Mutex::new((0, None)));
    let now = chrono::Utc::now().timestamp_millis();
    let (at, tag) = m.lock().unwrap().clone();
    if now - at > 6 * 3_600_000 {
        m.lock().unwrap().0 = now;
        let repo = cfg.update_repo.clone();
        std::thread::spawn(move || {
            let url = format!("https://api.github.com/repos/{repo}/releases/latest");
            let r = ureq::get(&url).set("User-Agent", "vanta").timeout(std::time::Duration::from_secs(10)).call();
            if let Ok(resp) = r {
                if let Ok(v) = resp.into_json::<Value>() {
                    if let Some(t) = v["tag_name"].as_str() {
                        UPDATE.get().unwrap().lock().unwrap().1 = Some(t.to_string());
                    }
                }
            }
        });
    }
    match tag {
        Some(t) if newer(&t, VERSION) => json!({"latest": t, "url": format!("https://github.com/{}/releases/latest", cfg.update_repo)}),
        _ => Value::Null,
    }
}

fn body(req: &mut tiny_http::Request, max: u64) -> Value {
    let mut b = String::new();
    let _ = std::io::Read::take(req.as_reader(), max).read_to_string(&mut b);
    serde_json::from_str(&b).unwrap_or(Value::Null)
}

fn load_cfg(path: &str, fallback: &Config) -> Config {
    std::fs::read_to_string(path).ok().and_then(|s| serde_json::from_str::<Config>(&s).ok()).unwrap_or_else(|| fallback.clone())
}

fn save_cfg(path: &str, c: &Config) -> Result<(), String> {
    let tmp = format!("{path}.tmp");
    std::fs::write(&tmp, serde_json::to_string_pretty(c).unwrap()).and_then(|_| std::fs::rename(&tmp, path)).map_err(|e| format!("저장 실패: {e}"))
}

const HTML: &str = include_str!("../assets/dashboard.html");
const FONT: &[u8] = include_bytes!("../assets/PretendardVariable.woff2");
const ICON180: &[u8] = include_bytes!("../assets/icon-180.png");
const ICON192: &[u8] = include_bytes!("../assets/icon-192.png");
const ICON512: &[u8] = include_bytes!("../assets/icon-512.png");
const MANIFEST: &str = r##"{"name":"VANTA","short_name":"VANTA","start_url":"/","display":"standalone","background_color":"#f5f6f8","theme_color":"#14161a",
"icons":[{"src":"/icon-192.png","sizes":"192x192","type":"image/png"},{"src":"/icon-512.png","sizes":"512x512","type":"image/png"}]}"##;

fn rows(c: &Connection, sql: &str, p: &[&dyn rusqlite::ToSql]) -> Vec<Value> {
    let mut st = match c.prepare(sql) {
        Ok(s) => s,
        Err(_) => return vec![],
    };
    let names: Vec<String> = st.column_names().iter().map(|s| s.to_string()).collect();
    st.query_map(p, |r| {
        let mut m = serde_json::Map::new();
        for (i, n) in names.iter().enumerate() {
            let v: rusqlite::types::Value = r.get(i)?;
            m.insert(
                n.clone(),
                match v {
                    rusqlite::types::Value::Null => Value::Null,
                    rusqlite::types::Value::Integer(x) => json!(x),
                    rusqlite::types::Value::Real(x) => json!(x),
                    rusqlite::types::Value::Text(x) => json!(x),
                    rusqlite::types::Value::Blob(_) => Value::Null,
                },
            );
        }
        Ok(Value::Object(m))
    })
    .map(|it| it.filter_map(|x| x.ok()).collect())
    .unwrap_or_default()
}

fn state(c: &Connection, boot: &Config, cfg_path: &str, stop_file: &str) -> Value {
    // 화면에 보이는 설정은 파일에서 다시 읽음 (설정 화면에서 바꾼 게 바로 보이게). 모드는 실행 중인 값
    let mut cfg = Config::load(cfg_path).unwrap_or_else(|_| boot.clone());
    cfg.mode = boot.mode.clone();
    cfg.exchange = boot.exchange.clone();
    cfg.dashboard_password_hash = if cfg.dashboard_password_hash.is_empty() { String::new() } else { "set".into() };
    cfg.dashboard_password_salt.clear();
    let cfg = &cfg;
    let mode = cfg.mode.as_str();
    let kv = |k: &str| -> Option<String> { c.query_row("SELECT v FROM kv WHERE k=?", [k], |r| r.get(0)).ok() };
    let summary = rows(
        c,
        "SELECT COUNT(*) n, COALESCE(SUM(pnl),0) pnl, COALESCE(SUM(pnl>0),0) wins, COALESCE(SUM(reason='강제청산'),0) liqs,
                COALESCE(AVG(pct),0) avg_pct, COALESCE(SUM(CASE WHEN pnl>0 THEN pnl END),0) gross_win, COALESCE(-SUM(CASE WHEN pnl<0 THEN pnl END),0) gross_loss
         FROM trades WHERE mode=?",
        &[&mode],
    );
    let kst = 9 * 3_600_000i64;
    let day = 86_400_000i64;
    let now = chrono::Utc::now().timestamp_millis();
    let ds = (now + kst) / day * day - kst;
    let today: f64 = c.query_row("SELECT COALESCE(SUM(pnl),0) FROM trades WHERE mode=? AND close_time>=?", params![mode, ds], |r| r.get(0)).unwrap_or(0.0);
    let score = rows(
        c,
        "SELECT s.strategy, COUNT(s.hit) evaluated, COALESCE(AVG(s.hit),0) hit_rate,
                (SELECT COUNT(*) FROM trades t WHERE t.strategy=s.strategy AND t.mode=?) trades,
                (SELECT COALESCE(AVG(t.pnl>0),0) FROM trades t WHERE t.strategy=s.strategy AND t.mode=?) trade_win,
                (SELECT COALESCE(SUM(t.pnl),0) FROM trades t WHERE t.strategy=s.strategy AND t.mode=?) pnl,
                COUNT(*) signals
         FROM signals s GROUP BY s.strategy ORDER BY signals DESC",
        &[&mode, &mode, &mode],
    );
    json!({
        "mode": mode,
        "now": now,
        "heartbeat": kv("heartbeat").and_then(|s| s.parse::<i64>().ok()),
        "halted": kv("halt").as_deref() == Some("1"),
        "stop_file": std::path::Path::new(stop_file).exists(),
        "config": cfg,
        "summary": summary.first().cloned().unwrap_or(Value::Null),
        "today_pnl": today,
        "positions": rows(c, "SELECT * FROM positions ORDER BY open_time DESC", &[]),
        "trades": rows(c, "SELECT * FROM trades WHERE mode=? ORDER BY close_time DESC LIMIT 300", &[&mode]),
        "equity": rows(c, "SELECT time t, balance v FROM equity ORDER BY time", &[]),
        "score": score,
        "events": rows(c, "SELECT time, level, msg FROM events WHERE level!='debug' ORDER BY id DESC LIMIT 80", &[]),
        "version": VERSION,
        "status": kv("status").and_then(|s| serde_json::from_str::<Value>(&s).ok()),
        "effective": kv("effective").and_then(|s| serde_json::from_str::<Value>(&s).ok()),
        "account": kv("account").and_then(|s| serde_json::from_str::<Value>(&s).ok()),
        "paper_start": cfg.paper_start_balance,
        "update": update_info(cfg),
        "lan": if boot.remote_access { crate::system::lan_ip().map(|ip| format!("http://{ip}:{}", boot.dashboard_port)) } else { None },
    })
}

fn return_err(c: &Connection, msg: &str) {
    c.execute("INSERT INTO events(time,level,msg) VALUES(?,?,?)", params![chrono::Utc::now().timestamp_millis(), "error", msg]).ok();
}

pub fn serve(server: Server, cfg: Config, cfg_path: String, stop_file: String) {
    drop(crate::db::Db::open(&cfg.db_path)); // 기록 파일 표가 없으면 만들기
    let c = Connection::open(&cfg.db_path).expect("DB");
    c.pragma_update(None, "busy_timeout", 5000).ok();
    let json_h = Header::from_bytes("Content-Type", "application/json; charset=utf-8").unwrap();
    let html_h = Header::from_bytes("Content-Type", "text/html; charset=utf-8").unwrap();
    let font_h = Header::from_bytes("Content-Type", "font/woff2").unwrap();
    let cache_h = Header::from_bytes("Cache-Control", "max-age=31536000").unwrap();
    let csv_h = Header::from_bytes("Content-Type", "text/csv; charset=utf-8").unwrap();
    let sessions: Arc<Mutex<HashSet<String>>> = Arc::new(Mutex::new(HashSet::new()));
    let bt: crate::backtest::Shared = Arc::new(Mutex::new(Default::default()));
    let mut fails = 0u32;
    for mut req in server.incoming_requests() {
        let url = req.url().split('?').next().unwrap_or("/").to_string();
        // 내 PC(127.0.0.1) 는 그냥 통과, 폰 등 다른 기기는 로그인 쿠키 필요
        let local = req.remote_addr().map(|a| a.ip().is_loopback()).unwrap_or(false);
        let token = req
            .headers()
            .iter()
            .find(|h| h.field.equiv("Cookie"))
            .and_then(|h| h.value.as_str().split(';').map(str::trim).find_map(|kv| kv.strip_prefix("vanta_session=").map(String::from)));
        let authed = local || token.map(|t| sessions.lock().unwrap().contains(&t)).unwrap_or(false);
        let open_path = matches!(url.as_str(), "/" | "/font/pretendard.woff2" | "/api/login" | "/manifest.json" | "/icon-180.png" | "/icon-192.png" | "/icon-512.png");
        if !authed && !open_path {
            let _ = req.respond(Response::from_string("{\"login\":true}").with_status_code(401).with_header(json_h.clone()));
            continue;
        }
        let resp = match (req.method(), url.as_str()) {
            (Method::Get, "/") => Response::from_string(HTML).with_header(html_h.clone()),
            (Method::Get, "/manifest.json") => Response::from_string(MANIFEST).with_header(Header::from_bytes("Content-Type", "application/manifest+json").unwrap()),
            (Method::Get, "/icon-180.png") | (Method::Get, "/icon-192.png") | (Method::Get, "/icon-512.png") => {
                let b = match url.as_str() { "/icon-180.png" => ICON180, "/icon-192.png" => ICON192, _ => ICON512 };
                let _ = req.respond(Response::from_data(b).with_header(Header::from_bytes("Content-Type", "image/png").unwrap()).with_header(cache_h.clone()));
                continue;
            }
            (Method::Get, "/font/pretendard.woff2") => {
                let _ = req.respond(Response::from_data(FONT).with_header(font_h.clone()).with_header(cache_h.clone()));
                continue;
            }
            (Method::Get, "/api/state") => Response::from_string(state(&c, &cfg, &cfg_path, &stop_file).to_string()).with_header(json_h.clone()),
            (Method::Get, "/api/config") => {
                let mut v = load_cfg(&cfg_path, &cfg);
                v.dashboard_password_hash = if v.dashboard_password_hash.is_empty() { String::new() } else { "set".into() };
                v.dashboard_password_salt.clear();
                Response::from_string(serde_json::to_string(&v).unwrap()).with_header(json_h.clone())
            }
            (Method::Get, "/api/export/trades.csv") => {
                // 엑셀에서 한글이 안 깨지게 BOM
                let rate: f64 = c.query_row("SELECT v FROM kv WHERE k='account'", [], |r| r.get::<_, String>(0)).ok()
                    .and_then(|s| serde_json::from_str::<Value>(&s).ok()).and_then(|v| v["krw"].as_f64()).unwrap_or(0.0);
                let mut out = String::from("\u{feff}청산시간(KST),진입시간(KST),코인,방향,레버리지,증거금,포지션크기,진입가,청산가,손익(USDT),손익(원·현재환율),손익(%),사유,전략,모드\n");
                let fmt = |ms: i64| chrono::DateTime::from_timestamp_millis(ms + 9 * 3_600_000).map(|d| d.format("%Y-%m-%d %H:%M:%S").to_string()).unwrap_or_default();
                for t in rows(&c, "SELECT * FROM trades ORDER BY close_time", &[]) {
                    out.push_str(&format!(
                        "{},{},{},{},{},{:.4},{:.4},{},{},{:.4},{},{:.2},{},{},{}\n",
                        fmt(t["close_time"].as_i64().unwrap_or(0)),
                        fmt(t["open_time"].as_i64().unwrap_or(0)),
                        t["symbol"].as_str().unwrap_or(""),
                        if t["side"].as_i64().unwrap_or(0) > 0 { "LONG" } else { "SHORT" },
                        t["lev"],
                        t["margin"].as_f64().unwrap_or(0.0),
                        t["notional"].as_f64().unwrap_or(0.0),
                        t["entry"],
                        t["exit"],
                        t["pnl"].as_f64().unwrap_or(0.0),
                        if rate > 0.0 { format!("{:.0}", t["pnl"].as_f64().unwrap_or(0.0) * rate) } else { String::new() },
                        t["pct"].as_f64().unwrap_or(0.0),
                        t["reason"].as_str().unwrap_or("").replace(',', " "),
                        t["strategy"].as_str().unwrap_or("").replace(',', " "),
                        t["mode"].as_str().unwrap_or("")
                    ));
                }
                let disp = Header::from_bytes("Content-Disposition", "attachment; filename=\"vanta-trades.csv\"").unwrap();
                Response::from_string(out).with_header(csv_h.clone()).with_header(disp)
            }
            (Method::Get, "/api/trades") => {
                let mode = cfg.mode.clone();
                Response::from_string(Value::Array(rows(&c, "SELECT id,open_time,close_time,symbol,side,lev,margin,notional,entry,exit,pnl,pct,reason,strategy,info FROM trades WHERE mode=? ORDER BY close_time", &[&mode])).to_string()).with_header(json_h.clone())
            }
            (Method::Get, "/api/klines") => {
                // 포지션 차트용 캔들 (공개 시세)
                let q = req.url().split('?').nth(1).unwrap_or("").to_string();
                let get = |k: &str| q.split('&').find_map(|kv| kv.strip_prefix(&format!("{k}="))).unwrap_or("").to_string();
                let sym: String = get("symbol").chars().filter(|c| c.is_ascii_alphanumeric()).collect();
                let tf = match get("tf").as_str() { "1m" => "1m", "5m" => "5m", "1h" => "1h", "4h" => "4h", _ => "15m" };
                let jh = json_h.clone();
                let ex = cfg.exchange.clone();
                std::thread::spawn(move || {
                    let mut m = crate::exchange::make(&ex, false, None);
                    let out = match m.klines(&sym, tf, 200) {
                        Ok(ks) => json!(ks.iter().map(|k| json!([k.open_time, k.open, k.high, k.low, k.close])).collect::<Vec<_>>()),
                        Err(e) => json!({"error": e}),
                    };
                    let _ = req.respond(Response::from_string(out.to_string()).with_header(jh));
                });
                continue;
            }
            (Method::Get, "/api/notify") => {
                let n = crate::notify::Notifier::load(&cfg.discord_webhook_env);
                Response::from_string(json!({"discord": !n.discord.is_empty(), "telegram": !n.tg_token.is_empty() && !n.tg_chat.is_empty()}).to_string()).with_header(json_h.clone())
            }
            (Method::Get, "/api/backtest") => {
                let s = bt.lock().unwrap();
                let res = if !s.running && std::path::Path::new(crate::backtest::DB).exists() { crate::backtest::result() } else { Value::Null };
                Response::from_string(json!({"running": s.running, "phase": s.phase, "progress": s.progress, "error": s.error, "params": s.params, "finished_at": s.finished_at, "result": res}).to_string()).with_header(json_h.clone())
            }
            // 다른 웹사이트가 몰래 보내는 요청 막기: 우리 페이지만 붙이는 헤더가 있어야 함
            (Method::Post, _) if !req.headers().iter().any(|h| h.field.equiv("X-Vanta") && h.value == "1") => {
                Response::from_string("forbidden").with_status_code(403)
            }
            (Method::Post, "/api/config") => {
                let mut body = String::new();
                let _ = std::io::Read::take(req.as_reader(), 1_000_000).read_to_string(&mut body);
                let out = match serde_json::from_str::<Config>(&body) {
                    Err(e) => json!({"ok": false, "error": format!("형식 오류: {e}")}),
                    Ok(mut newc) => {
                        // 비밀번호는 여기서 못 바꿈 (전용 버튼) → 파일에 있던 값 유지
                        let old = load_cfg(&cfg_path, &cfg);
                        newc.dashboard_password_hash = old.dashboard_password_hash.clone();
                        newc.dashboard_password_salt = old.dashboard_password_salt.clone();
                        match newc.validate().and_then(|_| save_cfg(&cfg_path, &newc)) {
                            Err(e) => json!({"ok": false, "error": e}),
                            Ok(()) => {
                                if newc.autostart != old.autostart {
                                    let abs = std::fs::canonicalize(&cfg_path).map(|p| p.to_string_lossy().trim_start_matches(r"\\?\").to_string()).unwrap_or(cfg_path.clone());
                                    if let Err(e) = crate::system::set_autostart(newc.autostart, &abs) {
                                        return_err(&c, &format!("자동 실행 설정 실패: {e}"));
                                    }
                                }
                                let restart = newc.mode != cfg.mode || newc.exchange != cfg.exchange || newc.dashboard_port != cfg.dashboard_port || newc.db_path != cfg.db_path || newc.remote_access != cfg.remote_access;
                                json!({"ok": true, "restart": restart})
                            }
                        }
                    }
                };
                Response::from_string(out.to_string()).with_header(json_h.clone())
            }
            (Method::Get, "/api/keys") => {
                let ex = req.url().split("ex=").nth(1).unwrap_or("binance").split('&').next().unwrap_or("binance").to_string();
                let ex = if crate::exchange::EXCHANGES.contains(&ex.as_str()) { ex } else { "binance".into() };
                Response::from_string(crate::keystore::hint(&ex).to_string()).with_header(json_h.clone())
            }
            (Method::Post, "/api/keys") => {
                let mut body = String::new();
                let _ = std::io::Read::take(req.as_reader(), 10_000).read_to_string(&mut body);
                let v: Value = serde_json::from_str(&body).unwrap_or(Value::Null);
                let ex = v["exchange"].as_str().unwrap_or("");
                let out = if !crate::exchange::EXCHANGES.contains(&ex) {
                    json!({"ok": false, "error": "거래소를 골라주세요"})
                } else {
                    match crate::keystore::save(ex, v["key"].as_str().unwrap_or("").trim(), v["secret"].as_str().unwrap_or("").trim(), v["passphrase"].as_str().unwrap_or("").trim()) {
                        Ok(()) => json!({"ok": true}),
                        Err(e) => json!({"ok": false, "error": e}),
                    }
                };
                Response::from_string(out.to_string()).with_header(json_h.clone())
            }
            (Method::Post, "/api/keys/delete") => {
                let mut body = String::new();
                let _ = std::io::Read::take(req.as_reader(), 10_000).read_to_string(&mut body);
                let v: Value = serde_json::from_str(&body).unwrap_or(Value::Null);
                if let Some(ex) = v["exchange"].as_str().filter(|e| crate::exchange::EXCHANGES.contains(e)) {
                    crate::keystore::delete(ex);
                }
                Response::from_string("{\"ok\":true}").with_header(json_h.clone())
            }
            (Method::Post, "/api/keys/test") => {
                // 거래소 응답이 늦어도 화면이 멈추지 않게 따로 처리
                let mut body = String::new();
                let _ = std::io::Read::take(req.as_reader(), 10_000).read_to_string(&mut body);
                let jh = json_h.clone();
                std::thread::spawn(move || {
                    let v: Value = serde_json::from_str(&body).unwrap_or(Value::Null);
                    let ex = v["exchange"].as_str().unwrap_or("binance").to_string();
                    let demo = v["target"].as_str() != Some("live");
                    let where_ = format!("{} {}", crate::exchange::label(&ex), if demo { "데모 계정" } else { "실전 계정" });
                    let out = if !crate::exchange::EXCHANGES.contains(&ex.as_str()) {
                        json!({"ok": false, "error": "알 수 없는 거래소"})
                    } else if demo && !crate::exchange::supports_demo(&ex) {
                        json!({"ok": false, "error": format!("{}은(는) 데모 트레이딩을 지원하지 않아요", crate::exchange::label(&ex))})
                    } else {
                        match crate::keystore::load(&ex) {
                            None => json!({"ok": false, "error": "저장된 API 키가 없어요"}),
                            Some((c, _)) => {
                                let mut x = crate::exchange::make(&ex, demo, Some(c));
                                match x.sync_time().and_then(|_| x.balance_usdt()) {
                                    Ok(b) => json!({"ok": true, "msg": format!("{where_} 연결 성공 · USDT 사용 가능 {b:.2}")}),
                                    Err(e) => json!({"ok": false, "error": format!("{where_} 연결 실패: {e} (키 종류·선물 권한·IP 제한 확인)")}),
                                }
                            }
                        }
                    };
                    let _ = req.respond(Response::from_string(out.to_string()).with_header(jh));
                });
                continue;
            }
            (Method::Post, "/api/login") => {
                let v = body(&mut req, 2_000);
                let cur = load_cfg(&cfg_path, &cfg);
                let pw = v["password"].as_str().unwrap_or("");
                if !cur.dashboard_password_hash.is_empty() && crate::system::hash_password(&cur.dashboard_password_salt, pw) == cur.dashboard_password_hash {
                    fails = 0;
                    let t = crate::system::random_hex(24);
                    sessions.lock().unwrap().insert(t.clone());
                    let ck = Header::from_bytes("Set-Cookie", format!("vanta_session={t}; HttpOnly; SameSite=Strict; Path=/; Max-Age=2592000")).unwrap();
                    Response::from_string("{\"ok\":true}").with_header(json_h.clone()).with_header(ck)
                } else {
                    fails += 1;
                    std::thread::sleep(std::time::Duration::from_millis(500 * fails.min(10) as u64)); // 비밀번호 마구 넣기 방지
                    Response::from_string("{\"ok\":false,\"error\":\"비밀번호가 틀려요\"}").with_header(json_h.clone())
                }
            }
            (Method::Post, "/api/password") => {
                let v = body(&mut req, 2_000);
                let pw = v["password"].as_str().unwrap_or("");
                let out = if pw.chars().count() < 6 {
                    json!({"ok": false, "error": "비밀번호는 6자 이상"})
                } else {
                    let mut cur = load_cfg(&cfg_path, &cfg);
                    cur.dashboard_password_salt = crate::system::random_hex(16);
                    cur.dashboard_password_hash = crate::system::hash_password(&cur.dashboard_password_salt, pw);
                    sessions.lock().unwrap().clear(); // 바꾸면 다른 기기는 다시 로그인
                    match save_cfg(&cfg_path, &cur) {
                        Ok(()) => json!({"ok": true}),
                        Err(e) => json!({"ok": false, "error": e}),
                    }
                };
                Response::from_string(out.to_string()).with_header(json_h.clone())
            }
            (Method::Post, "/api/closeall") => {
                c.execute("INSERT INTO kv(k,v) VALUES('close_all','1') ON CONFLICT(k) DO UPDATE SET v='1'", []).ok();
                Response::from_string("{\"ok\":true}").with_header(json_h.clone())
            }
            (Method::Post, "/api/notify") => {
                let v = body(&mut req, 5_000);
                let mut errs = vec![];
                if let Some(d) = v["discord"].as_str().map(str::trim).filter(|d| !d.is_empty()) {
                    if let Err(e) = crate::keystore::save("discord", d, "-", "") {
                        errs.push(e);
                    }
                }
                let (tk, ch) = (v["tg_token"].as_str().unwrap_or("").trim(), v["tg_chat"].as_str().unwrap_or("").trim());
                if !tk.is_empty() || !ch.is_empty() {
                    if tk.is_empty() || ch.is_empty() {
                        errs.push("텔레그램은 봇 토큰과 채팅 ID 둘 다 필요해요".into());
                    } else if let Err(e) = crate::keystore::save("telegram", tk, ch, "") {
                        errs.push(e);
                    }
                }
                let out = if errs.is_empty() { json!({"ok": true}) } else { json!({"ok": false, "error": errs.join(" / ")}) };
                Response::from_string(out.to_string()).with_header(json_h.clone())
            }
            (Method::Post, "/api/notify/delete") => {
                let v = body(&mut req, 1_000);
                match v["which"].as_str() {
                    Some("discord") => crate::keystore::delete("discord"),
                    Some("telegram") => crate::keystore::delete("telegram"),
                    _ => {}
                }
                Response::from_string("{\"ok\":true}").with_header(json_h.clone())
            }
            (Method::Post, "/api/notify/test") => {
                let jh = json_h.clone();
                let n = crate::notify::Notifier::load(&cfg.discord_webhook_env);
                std::thread::spawn(move || {
                    let out = match n.send_blocking("✅ VANTA 알림 테스트 — 이 메시지가 보이면 연결 성공이에요") {
                        Ok(()) => json!({"ok": true}),
                        Err(e) => json!({"ok": false, "error": e}),
                    };
                    let _ = req.respond(Response::from_string(out.to_string()).with_header(jh));
                });
                continue;
            }
            (Method::Post, "/api/backtest") => {
                let v = body(&mut req, 2_000);
                let days = v["days"].as_i64().unwrap_or(90).clamp(7, 365);
                let top = v["top"].as_u64().unwrap_or(30).clamp(5, 100) as usize;
                let bal = v["balance"].as_f64().unwrap_or(100.0).max(10.0);
                crate::backtest::start(bt.clone(), load_cfg(&cfg_path, &cfg), days, top, bal);
                Response::from_string("{\"ok\":true}").with_header(json_h.clone())
            }
            (Method::Post, "/api/halt") | (Method::Post, "/api/resume") => {
                let v = if url.ends_with("halt") { "1" } else { "0" };
                c.execute("INSERT INTO kv(k,v) VALUES('halt',?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", [v]).ok();
                c.execute(
                    "INSERT INTO events(time,level,msg) VALUES(?,?,?)",
                    params![chrono::Utc::now().timestamp_millis(), "warn", if v == "1" { "대시보드에서 신규 진입 정지" } else { "대시보드에서 신규 진입 재개" }],
                )
                .ok();
                Response::from_string("{\"ok\":true}").with_header(json_h.clone())
            }
            _ => Response::from_string("not found").with_status_code(404),
        };
        let _ = req.respond(resp);
    }
}
