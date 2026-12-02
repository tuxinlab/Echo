// T22 开机自启: tauri-plugin-autostart 的 Rust 侧薄封装.
// Windows 走 HKCU\...\Run, macOS 走 LaunchAgent, Linux 走 ~/.config/autostart —— 插件全包.
// 只暴露 enable/disable/is_enabled 给托盘勾选项, 不进 capabilities(不下放 JS).
use tauri::AppHandle;
use tauri_plugin_autostart::ManagerExt;

pub fn is_enabled(app: &AppHandle) -> bool {
    app.autolaunch().is_enabled().unwrap_or(false)
}

pub fn set_enabled(app: &AppHandle, on: bool) -> Result<(), String> {
    let al = app.autolaunch();
    if on {
        al.enable().map_err(|e| e.to_string())
    } else {
        al.disable().map_err(|e| e.to_string())
    }
}
