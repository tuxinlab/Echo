// T52 桌宠大小: 窗口尺寸 / 点击穿透分区 / CSS zoom 三处联动的单点真相.
// 设置页四档(75/100/125/150%) → persona.pet_scale → WS config 广播 → pet.js 读到后
// 调本命令: 这里负责窗口 resize + 存 scale 供 hit_test 每轮读取(zones × scale),
// CSS zoom 由 pet.js 自己设(只有 pet 窗需要缩放, 主窗不缩).
// pet.json 没有 set-size 权限是刻意的: 窗口尺寸与穿透必须一起变, 收敛在 Rust 侧.
use std::sync::atomic::{AtomicU32, Ordering};

use tauri::{AppHandle, LogicalSize, Manager, State, WebviewWindow};

pub struct PetScale(pub AtomicU32);

const BASE_W: f64 = 300.0; // tauri.conf.json pet 窗口基准尺寸(100% 档)
const BASE_H: f64 = 420.0;
/// 缩放边界: 太小点不到, 太大盖住半块屏幕
pub const MIN_SCALE: f64 = 0.5;
pub const MAX_SCALE: f64 = 2.0;

fn clamp_scale(s: f64) -> f64 {
    s.clamp(MIN_SCALE, MAX_SCALE)
}

#[tauri::command]
pub fn set_pet_scale(app: AppHandle, state: State<'_, PetScale>, scale: f64) {
    let s = clamp_scale(scale);
    state.0.store((s * 100.0).round() as u32, Ordering::Relaxed);
    let Some(pet) = app.get_webview_window("pet") else { return };
    let _ = pet.set_size(LogicalSize::new(BASE_W * s, BASE_H * s));
    clamp_into_monitor(&pet);
}

/// 窗口放大后可能右下扩出屏幕 —— 无边框无任务栏的窗掉出去没有任何 UI 手段找回.
/// 按 pet.js 位置记忆同款保底边距(露 104/160px)把位置钳回当前显示器.
fn clamp_into_monitor(win: &WebviewWindow) {
    use tauri::PhysicalPosition;
    let Ok(pos) = win.outer_position() else { return };
    let Ok(size) = win.outer_size() else { return };
    let Ok(Some(m)) = win.current_monitor() else { return };
    let mx = m.position().x;
    let my = m.position().y;
    // PhysicalSize 是 u32, 参与带符号混合运算统一转 i32(窗口尺寸远小于 i32 上限, 安全)
    let (ww, wh) = (size.width as i32, size.height as i32);
    let mw = m.size().width as i32;
    let mh = m.size().height as i32;
    // 钳制范围: 至少露出 104px 宽 / 160px 高的角, 且位置点不超出屏幕
    let x = pos.x.clamp(mx - ww + 104, mx + mw - 104);
    let y = pos.y.clamp(my - wh + 160, my + mh - 104);
    if x != pos.x || y != pos.y {
        let _ = win.set_position(PhysicalPosition::new(x, y));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn 缩放钳制在合法区间() {
        assert_eq!(clamp_scale(1.0), 1.0);
        assert_eq!(clamp_scale(0.75), 0.75);
        assert_eq!(clamp_scale(1.5), 1.5);
        assert_eq!(clamp_scale(0.1), MIN_SCALE);   // 太小 → 0.5
        assert_eq!(clamp_scale(9.9), MAX_SCALE);   // 太大 → 2.0
        assert_eq!(clamp_scale(-1.0), MIN_SCALE);  // 负数也拦住
    }

    #[test]
    fn 位置钳制_右下出屏拉回来() {
        // 显示器 1920x1080 @ (0,0), 窗口 375x525(125% 档); pos 是窗口左上角
        let mw = 1920.0_f64;
        let mh = 1080.0_f64;
        let ww = 375.0_f64;
        let wh = 525.0_f64;
        // 左上角整体出右屏(2000 > 1920): 拉回屏内缘留 104px 可抓
        let x = (2000.0_f64).clamp(0.0 - ww + 104.0, mw - 104.0) as i32;
        assert_eq!(x, (mw - 104.0) as i32); // 1816
        // 左上角整体出下屏(1150 > 1080): 拉回
        let y = (1150.0_f64).clamp(0.0 - wh + 160.0, mh - 104.0) as i32;
        assert_eq!(y, (mh - 104.0) as i32); // 976
        // 右缘略出屏但左上角还在屏内(1620+375=1995>1920): 不动 —— 与 pet.js 位置记忆同语义,
        // 透明窗"部分出屏"不可怕, 只防"完全看不见抓不回"
        let x2 = (1620.0_f64).clamp(0.0 - ww + 104.0, mw - 104.0) as i32;
        assert_eq!(x2, 1620);
        // 整体出左屏(-500 < -271): 拉回
        let x3 = (-500.0_f64).clamp(0.0 - ww + 104.0, mw - 104.0) as i32;
        assert_eq!(x3, (0.0 - ww + 104.0) as i32); // -271
    }
}
