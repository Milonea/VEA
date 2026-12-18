// GUI-01 spike. The Rust side stays thin on purpose: the webview spawns the
// Python sidecar through tauri-plugin-shell and speaks vea-studio-bridge-v0
// (NDJSON JSON-RPC) itself, so the protocol client is shared with Node tests.
#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .run(tauri::generate_context!())
        .expect("error while running VEA Studio PoC");
}
