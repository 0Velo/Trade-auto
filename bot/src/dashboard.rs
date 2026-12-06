//! 대시보드: http://127.0.0.1:{port} (내 컴퓨터에서만 접속). DB 를 읽어서 JSON 으로 내보내고 HTML 한 장이 그려줌.
use rusqlite::{params, Connection};
use serde_json::{json, Value};
use std::io::Read;
use tiny_http::{Header, Method, Response, Server};

use crate::config::Config;

const HTML: &str = include_str!("../assets/dashboard.html");
const FONT: &[u8] = include_bytes!("../assets/PretendardVariable.woff2");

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
    })
}

pub fn serve(cfg: Config, cfg_path: String, stop_file: String) {
    let addr = format!("127.0.0.1:{}", cfg.dashboard_port);
    let server = match Server::http(&addr) {
        Ok(s) => s,
        Err(e) => {
            eprintln!("대시보드 시작 실패 ({addr}): {e}");
            return;
        }
    };
    println!("대시보드: http://{addr}");
    let c = Connection::open(&cfg.db_path).expect("DB");
    c.pragma_update(None, "busy_timeout", 5000).ok();
    let json_h = Header::from_bytes("Content-Type", "application/json; charset=utf-8").unwrap();
    let html_h = Header::from_bytes("Content-Type", "text/html; charset=utf-8").unwrap();
    let font_h = Header::from_bytes("Content-Type", "font/woff2").unwrap();
    let cache_h = Header::from_bytes("Cache-Control", "max-age=31536000").unwrap();
    for mut req in server.incoming_requests() {
        let url = req.url().split('?').next().unwrap_or("/").to_string();
        let resp = match (req.method(), url.as_str()) {
            (Method::Get, "/") => Response::from_string(HTML).with_header(html_h.clone()),
            (Method::Get, "/font/pretendard.woff2") => {
                let _ = req.respond(Response::from_data(FONT).with_header(font_h.clone()).with_header(cache_h.clone()));
                continue;
            }
            (Method::Get, "/api/state") => Response::from_string(state(&c, &cfg, &cfg_path, &stop_file).to_string()).with_header(json_h.clone()),
            (Method::Get, "/api/config") => {
                let v = std::fs::read_to_string(&cfg_path).ok().and_then(|s| serde_json::from_str::<Config>(&s).ok()).unwrap_or_else(|| cfg.clone());
                Response::from_string(serde_json::to_string(&v).unwrap()).with_header(json_h.clone())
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
                    Ok(newc) => match newc.validate() {
                        Err(e) => json!({"ok": false, "error": e}),
                        Ok(()) => {
                            let tmp = format!("{cfg_path}.tmp");
                            let text = serde_json::to_string_pretty(&newc).unwrap();
                            match std::fs::write(&tmp, text).and_then(|_| std::fs::rename(&tmp, &cfg_path)) {
                                Ok(()) => {
                                    let restart = newc.mode != cfg.mode || newc.exchange != cfg.exchange || newc.dashboard_port != cfg.dashboard_port || newc.db_path != cfg.db_path;
                                    json!({"ok": true, "restart": restart})
                                }
                                Err(e) => json!({"ok": false, "error": format!("저장 실패: {e}")}),
                            }
                        }
                    },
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
