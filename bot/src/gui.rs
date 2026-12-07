//! 윈도우 전용 "프로그램" 모드.
//! - exe 를 켜면 VANTA 창 하나만 뜸 (검은 창 없음). 화면은 exe 안의 WebView2 로 그림.
//! - 실제 매매는 자식 프로세스(같은 exe, VANTA_CHILD=1)가 하고, 죽으면 자동으로 다시 켬.
//! - 창을 닫으면 트레이(시계 옆)로 내려가고 매매는 계속. 트레이 우클릭 → 종료.
#![cfg(windows)]

use std::io::{Read, Seek, SeekFrom};
use std::os::windows::process::CommandExt;
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use tao::dpi::LogicalSize;
use tao::event::{Event, WindowEvent};
use tao::event_loop::{ControlFlow, EventLoopBuilder};
use tao::window::{Icon, WindowBuilder};
use tray_icon::menu::{Menu, MenuEvent, MenuItem, PredefinedMenuItem};
use tray_icon::{MouseButton, TrayIconBuilder, TrayIconEvent};
use windows_sys::Win32::Foundation::{GetLastError, ERROR_ALREADY_EXISTS};
use windows_sys::Win32::System::Threading::CreateMutexW;
use windows_sys::Win32::UI::WindowsAndMessaging::{
    FindWindowW, MessageBoxW, SetForegroundWindow, ShowWindow, IDYES, MB_ICONERROR, MB_ICONINFORMATION, MB_ICONWARNING, MB_YESNO, SW_RESTORE, SW_SHOW,
};

pub const NO_WINDOW: u32 = 0x0800_0000; // CREATE_NO_WINDOW
const TITLE: &str = "VANTA";
const ICON64: &[u8] = include_bytes!("../assets/icon64.rgba");
const ICON32: &[u8] = include_bytes!("../assets/icon32.rgba");

enum Ev {
    Fatal(String),
    Notice(String),
    Show,
    Quit,
}

fn w(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

pub fn msg(text: &str, flags: u32) -> i32 {
    unsafe { MessageBoxW(0, w(text).as_ptr(), w(TITLE).as_ptr(), flags) }
}

fn app_dir() -> std::path::PathBuf {
    let base = std::env::var("LOCALAPPDATA").unwrap_or_else(|_| ".".into());
    let d = std::path::Path::new(&base).join("VANTA");
    let _ = std::fs::create_dir_all(&d);
    d
}

/// 리눅스에서 크로스컴파일한 exe 는 WebView2Loader.dll 을 지연 로딩 → 내장본을 풀어서 먼저 올려 둠
fn load_webview_loader() {
    #[cfg(target_env = "gnu")]
    {
        use windows_sys::Win32::System::LibraryLoader::LoadLibraryW;
        const DLL: &[u8] = include_bytes!("../vendor/webview2-com-sys/x64/WebView2Loader.dll");
        let p = app_dir().join("WebView2Loader.dll");
        if std::fs::read(&p).map(|b| b != DLL).unwrap_or(true) {
            let _ = std::fs::write(&p, DLL);
        }
        unsafe { LoadLibraryW(w(&p.to_string_lossy()).as_ptr()) };
    }
}

fn tail(path: &str, lines: usize) -> String {
    let mut f = match std::fs::File::open(path) {
        Ok(f) => f,
        Err(_) => return String::new(),
    };
    let len = f.metadata().map(|m| m.len()).unwrap_or(0);
    let _ = f.seek(SeekFrom::Start(len.saturating_sub(4000)));
    let mut s = String::new();
    let _ = f.read_to_string(&mut s);
    let v: Vec<&str> = s.lines().filter(|l| !l.trim().is_empty()).collect();
    v[v.len().saturating_sub(lines)..].join("\n")
}

fn loading_html(port: u16) -> String {
    format!(
        r##"<!doctype html><html><head><meta charset="utf-8"><style>
html,body{{margin:0;height:100%;background:#ffffff;color:#111111;font-family:"Pretendard","Malgun Gothic",sans-serif}}
@media (prefers-color-scheme:dark){{html,body{{background:#0a0a0a;color:#f5f5f5}}}}
.c{{height:100%;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:14px}}
b{{font-size:26px;letter-spacing:.18em}} p{{margin:0;opacity:.6;font-size:14px}}
.s{{width:28px;height:28px;border:3px solid currentColor;border-right-color:transparent;border-radius:50%;animation:r 0.9s linear infinite;opacity:.5}}
@keyframes r{{to{{transform:rotate(360deg)}}}}
</style></head><body><div class="c"><b>VANTA</b><div class="s"></div><p id="m">봇을 켜는 중이에요…</p></div>
<script>
const u="http://127.0.0.1:{port}/";let n=0;
async function go(){{try{{await fetch(u+"manifest.json",{{mode:"no-cors",cache:"no-store"}});location.replace(u)}}catch(e){{if(++n>40)document.getElementById("m").textContent="아직 켜지는 중이에요. 오래 걸리면 트레이 아이콘 우클릭 → 종료 후 다시 켜 주세요";setTimeout(go,500)}}}}
go();
</script></body></html>"##
    )
}

fn open_external(url: &str) {
    let _ = Command::new("rundll32").args(["url.dll,FileProtocolHandler", url]).creation_flags(NO_WINDOW).spawn();
}

/// 매매 봇(자식 프로세스) 감시: 꺼지면 다시 켬. 설정 오류면 창에 알림.
fn supervise(cfg_path: String, child: Arc<Mutex<Option<Child>>>, proxy: tao::event_loop::EventLoopProxy<Ev>) {
    let exe = std::env::current_exe().expect("exe 경로");
    let log = "vanta.log";
    if std::fs::metadata(log).map(|m| m.len() > 5_000_000).unwrap_or(false) {
        let _ = std::fs::rename(log, "vanta.old.log");
    }
    let mut fails = 0u32;
    let mut serve_only = false;
    loop {
        let out = std::fs::OpenOptions::new().create(true).append(true).open(log);
        let (o, e) = match out.and_then(|f| Ok((f.try_clone()?, f))) {
            Ok((a, b)) => (Stdio::from(a), Stdio::from(b)),
            Err(_) => (Stdio::null(), Stdio::null()),
        };
        let started = Instant::now();
        let sp = Command::new(&exe)
            .args([if serve_only { "serve" } else { "run" }, &cfg_path, "--no-browser"])
            .env("VANTA_CHILD", "1")
            .stdin(Stdio::null())
            .stdout(o)
            .stderr(e)
            .creation_flags(NO_WINDOW)
            .spawn();
        let c = match sp {
            Ok(c) => c,
            Err(err) => {
                let _ = proxy.send_event(Ev::Fatal(format!("봇을 켜지 못했어요: {err}")));
                return;
            }
        };
        *child.lock().unwrap() = Some(c);
        // 끝날 때까지 기다림 (종료 버튼은 다른 스레드에서 kill)
        let code = loop {
            std::thread::sleep(Duration::from_millis(500));
            let mut g = child.lock().unwrap();
            match g.as_mut() {
                None => return, // 종료 중
                Some(c) => {
                    if let Ok(Some(st)) = c.try_wait() {
                        *g = None;
                        break st.code();
                    }
                }
            }
        };
        match code {
            Some(0) => return,
            Some(2) if !serve_only => {
                // 설정 · API 키 문제 → 매매 없이 대시보드만 켜서 화면에서 고칠 수 있게
                let _ = proxy.send_event(Ev::Notice(tail(log, 4)));
                serve_only = true;
                continue;
            }
            Some(_) if serve_only => {
                let _ = proxy.send_event(Ev::Fatal(tail(log, 6)));
                return;
            }
            Some(2) | Some(3) => {
                let _ = proxy.send_event(Ev::Fatal(tail(log, 6)));
                return;
            }
            _ => {
                fails = if started.elapsed().as_secs() > 600 { 1 } else { fails + 1 };
                std::thread::sleep(Duration::from_secs((10 * fails as u64).min(120)));
            }
        }
    }
}

pub fn main(cfg_path: String, port: u16, start_hidden: bool) {
    // 하나만 실행: 이미 켜져 있으면 그 창을 앞으로
    unsafe {
        CreateMutexW(std::ptr::null(), 0, w(&format!("Local\\VANTA_{port}")).as_ptr());
        if GetLastError() == ERROR_ALREADY_EXISTS {
            let h = FindWindowW(std::ptr::null(), w(TITLE).as_ptr());
            if h != 0 {
                ShowWindow(h, SW_SHOW);
                ShowWindow(h, SW_RESTORE);
                SetForegroundWindow(h);
            }
            return;
        }
    }
    let url = format!("http://127.0.0.1:{port}/");
    let el = EventLoopBuilder::<Ev>::with_user_event().build();
    let proxy = el.create_proxy();

    let child: Arc<Mutex<Option<Child>>> = Arc::new(Mutex::new(None));
    {
        let (c, p, pr) = (child.clone(), cfg_path.clone(), proxy.clone());
        std::thread::spawn(move || supervise(p, c, pr));
    }

    let window = WindowBuilder::new()
        .with_title(TITLE)
        .with_inner_size(LogicalSize::new(1400.0, 900.0))
        .with_min_inner_size(LogicalSize::new(760.0, 560.0))
        .with_window_icon(Icon::from_rgba(ICON64.to_vec(), 64, 64).ok())
        .with_visible(false)
        .build(&el)
        .expect("창 만들기 실패");

    load_webview_loader();
    let mut ctx = wry::WebContext::new(Some(app_dir().join("webview")));
    let local = url.clone();
    let webview = wry::WebViewBuilder::new_with_web_context(&mut ctx)
        .with_html(loading_html(port))
        .with_background_color((255, 255, 255, 255))
        .with_devtools(false)
        .with_navigation_handler(move |u| {
            // 대시보드 안은 그대로, 바깥 링크는 기본 브라우저로
            if u.starts_with(&local) || u.starts_with("about:") || u.starts_with("data:") || u.starts_with("http://127.0.0.1") {
                true
            } else {
                open_external(&u);
                false
            }
        })
        .with_new_window_req_handler(|u, _| {
            open_external(&u);
            wry::NewWindowResponse::Deny
        })
        .build(&window);
    let webview = match webview {
        Ok(v) => Some(v),
        Err(e) => {
            // WebView2 런타임이 없는 PC → 브라우저 창으로라도
            msg(&format!("화면 엔진(WebView2)을 못 찾아서 브라우저로 열게요.\n없으면 'Microsoft Edge WebView2 런타임'을 설치해 주세요.\n\n({e})"), MB_ICONWARNING);
            crate::open_browser(&url);
            None
        }
    };
    if !start_hidden && webview.is_some() {
        window.set_visible(true);
    }

    // 트레이
    let menu = Menu::new();
    let open_i = MenuItem::new("VANTA 열기", true, None);
    let quit_i = MenuItem::new("종료 (자동매매 멈춤)", true, None);
    let _ = menu.append_items(&[&open_i, &PredefinedMenuItem::separator(), &quit_i]);
    let (open_id, quit_id) = (open_i.id().clone(), quit_i.id().clone());
    {
        let p = proxy.clone();
        MenuEvent::set_event_handler(Some(std::sync::Arc::new(move |e: MenuEvent| {
            if e.id == open_id {
                let _ = p.send_event(Ev::Show);
            } else if e.id == quit_id {
                let _ = p.send_event(Ev::Quit);
            }
        })));
        let p = proxy.clone();
        TrayIconEvent::set_event_handler(Some(move |e: TrayIconEvent| {
            if let TrayIconEvent::Click { button: MouseButton::Left, button_state: tray_icon::MouseButtonState::Up, .. } | TrayIconEvent::DoubleClick { .. } = e {
                let _ = p.send_event(Ev::Show);
            }
        }));
    }
    let _tray = TrayIconBuilder::new()
        .with_menu(Box::new(menu))
        .with_tooltip("VANTA — 자동매매 실행 중")
        .with_icon(tray_icon::Icon::from_rgba(ICON32.to_vec(), 32, 32).expect("아이콘"))
        .build()
        .ok();

    let told = app_dir().join("tray_notice");
    let mut ctx_keep = Some(ctx);
    el.run(move |event, _, cf| {
        *cf = ControlFlow::Wait;
        let _ = (&webview, &ctx_keep);
        match event {
            Event::WindowEvent { event: WindowEvent::CloseRequested, .. } => {
                window.set_visible(false);
                if !told.exists() {
                    let _ = std::fs::write(&told, "1");
                    msg("창을 닫아도 VANTA 는 계속 매매해요.\n\n다시 열기: 시계 옆 트레이의 VANTA 아이콘 클릭\n완전히 끄기: 트레이 아이콘 우클릭 → 종료", MB_ICONINFORMATION);
                }
            }
            Event::UserEvent(Ev::Show) => {
                if webview.is_some() {
                    window.set_visible(true);
                    window.set_minimized(false);
                    window.set_focus();
                } else {
                    crate::open_browser(&url);
                }
            }
            Event::UserEvent(Ev::Quit) => {
                if msg("VANTA 를 끌까요?\n\n자동매매가 멈춰요. 이미 걸어 둔 익절 주문은 거래소에 그대로 남아 있어요.", MB_YESNO | MB_ICONWARNING) == IDYES {
                    if let Some(mut c) = child.lock().unwrap().take() {
                        let _ = c.kill();
                    }
                    ctx_keep = None;
                    *cf = ControlFlow::Exit;
                }
            }
            Event::UserEvent(Ev::Notice(t)) => {
                msg(&format!("설정 문제로 자동매매를 시작하지 못했어요.\n\n{t}\n\n대시보드는 열어 둘게요. 설정을 고친 뒤 트레이 아이콘 우클릭 → 종료 → 다시 켜 주세요."), MB_ICONWARNING);
            }
            Event::UserEvent(Ev::Fatal(t)) => {
                window.set_visible(false);
                msg(&format!("봇이 시작하지 못했어요.\n\n{t}\n\n설정 파일(config.json)을 확인하거나 지우고 다시 켜 주세요. 전체 기록: vanta.log"), MB_ICONERROR);
                *cf = ControlFlow::Exit;
            }
            _ => {}
        }
    });
}
