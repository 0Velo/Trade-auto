// VANTA 패치: x64 만 남김. 윈도우 GNU 빌드(리눅스 크로스컴파일)는 WebView2Loader.dll 을
// "지연 로딩"으로 링크 → exe 가 DLL 없이도 켜지고, 프로그램이 처음 창을 띄울 때 내장 DLL 을 풀어서 씀.
// MSVC 빌드(깃허브 액션)는 원래대로 정적 링크.
use std::{env, path::PathBuf, process::Command};

fn main() {
    let manifest = PathBuf::from(env::var("CARGO_MANIFEST_DIR").unwrap());
    let out = PathBuf::from(env::var("OUT_DIR").unwrap());
    let arch = env::var("CARGO_CFG_TARGET_ARCH").unwrap();
    assert_eq!(arch, "x86_64", "VANTA: x64 만 지원");
    let env_ = env::var("CARGO_CFG_TARGET_ENV").unwrap_or_default();
    if env_ == "gnu" {
        let def = out.join("WebView2Loader.def");
        std::fs::write(&def, "LIBRARY WebView2Loader.dll\nEXPORTS\nCompareBrowserVersions\nCreateCoreWebView2Environment\nCreateCoreWebView2EnvironmentWithOptions\nGetAvailableCoreWebView2BrowserVersionString\nGetAvailableCoreWebView2BrowserVersionStringWithOptions\n").unwrap();
        let lib = out.join("libWebView2Loader.dll.dll.a");
        let tool = ["x86_64-w64-mingw32-dlltool", "dlltool"].into_iter().find(|t| Command::new(t).arg("--version").output().is_ok()).expect("dlltool 필요");
        let st = Command::new(tool)
            .args(["-m", "i386:x86-64", "--input-def"]).arg(&def)
            .arg("--output-delaylib").arg(&lib)
            .args(["--dllname", "WebView2Loader.dll"])
            .status().unwrap();
        assert!(st.success(), "dlltool 실패");
        println!("cargo:rustc-link-search=native={}", out.display());
    } else {
        println!("cargo:rustc-link-search=native={}", manifest.join("x64").display());
    }
    println!("cargo:rustc-link-lib=advapi32");
    println!("cargo:rerun-if-changed=build.rs");
}
