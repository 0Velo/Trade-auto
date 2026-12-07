fn main() {
    // 윈도우 exe 아이콘 (탐색기 · 작업표시줄)
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("windows") {
        embed_resource::compile("assets/vanta.rc", embed_resource::NONE).manifest_optional().unwrap();
    }
    println!("cargo:rerun-if-changed=assets/vanta.rc");
    println!("cargo:rerun-if-changed=assets/vanta.ico");
}
