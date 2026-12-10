// T22 开机自启: tauri-plugin-autostart 的 Rust 侧薄封装.
// Windows 走 HKCU\...\Run, macOS 走 LaunchAgent, Linux 走 ~/.config/autostart —— 插件全包.
// 只暴露 enable/disable/is_enabled 给 Rust 侧调用方(托盘勾选项 + T62 设置页的窄命令),
// 插件自身的 JS 指令不进 capabilities —— 页面只能经 lib.rs 的 autostart_get/set 触达.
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
