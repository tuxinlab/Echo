// web/pet-zones.js 纯函数的 node 断言: 分区净化/外扩/去抖.
// web/ 是零构建 ESM(ADR-007), node 直接 import —— 核心逻辑不进浏览器也能测.
// 用法(仓库根): node tools/test_pet_zones.mjs
import assert from "node:assert/strict";
import { collectZones, zonesChanged, ZONE_PAD, MAX_ZONES } from "../web/pet-zones.js";

/* ---- collectZones: 外扩容差 + 净化 ---- */
assert.deepEqual(
  collectZones([{ x: 100, y: 200, w: 50, h: 40 }]),
  [[100 - ZONE_PAD, 200 - ZONE_PAD, 50 + 2 * ZONE_PAD, 40 + 2 * ZONE_PAD]],
  "正常矩形按 ZONE_PAD 外扩",
);

const ok = [100 - ZONE_PAD, 100 - ZONE_PAD, 50 + 2 * ZONE_PAD, 40 + 2 * ZONE_PAD];
assert.deepEqual(
  collectZones([
    { x: 100, y: 100, w: 50, h: 40 },  // 正常: 保留
    { x: 0, y: 0, w: 0, h: 0 },        // 全零: 丢
    { x: 10, y: 10, w: -5, h: 20 },    // 负宽: 丢
    { x: NaN, y: 10, w: 10, h: 10 },   // NaN: 丢
    { x: 10, y: Infinity, w: 10, h: 10 }, // 无穷: 丢
  ]),
  [ok],
  "退化与非有限矩形被丢弃",
);

assert.deepEqual(collectZones([]), [], "空输入 → 空分区(= 全穿透)");

const many = Array.from({ length: 30 }, (_, i) => ({ x: i, y: 0, w: 10, h: 10 }));
assert.equal(collectZones(many).length, MAX_ZONES, "数量截断到上限(与 Rust MAX_ZONES 对齐)");

/* ---- zonesChanged: 亚像素去抖, 变化才下发 invoke ---- */
const a = [[100, 200, 50, 40]];
assert.equal(zonesChanged(a, [[100, 200, 50, 40]]), false, "相同分区不算变化");
assert.equal(zonesChanged(a, [[100.3, 200.4, 50.4, 40.3]]), false, "亚像素中间态不算变化(CSS transition)");
assert.equal(zonesChanged(a, [[105, 200, 50, 40]]), true, "位置实质变化");
assert.equal(zonesChanged(a, [[100, 200, 50, 41]]), true, "尺寸实质变化");
assert.equal(zonesChanged(a, []), true, "数量变化(元素显隐)");
assert.equal(zonesChanged([], []), false, "双双为空不算变化");

console.log(`tools/test_pet_zones.mjs: 全部断言通过 (ZONE_PAD=${ZONE_PAD}, MAX_ZONES=${MAX_ZONES})`);
