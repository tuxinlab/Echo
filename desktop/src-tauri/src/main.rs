// 薄入口: 全部壳逻辑在 lib.rs(拆模块后 main 只剩挂靠 Windows 子系统属性这一件事)
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    echo_desktop::run();
}
