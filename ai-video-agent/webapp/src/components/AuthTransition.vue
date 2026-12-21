<script setup lang="ts">
/**
 * 授权 / 启动过渡层 · ADR-0024。
 * 纯视觉覆盖层：进度条 + 分步阶段提示，盖住「校验授权 → 进入授权页 /
 * 激活 → 进入工作台」等切换瞬间的白屏。pointer-events:none，不拦截交互，
 * 不影响自动化验收与桌面窗口性能。6 主题全部走 CSS 变量。
 */
import { BRAND } from '../brand';

withDefaults(defineProps<{
  title?: string;
  label: string;
  progress: number;
  steps: string[];
  active: number;
  note?: string;
}>(), {
  title: '正在为你准备本地视频工作台',
  note: '本地运行 · 数据不出本机',
});
</script>

<template>
  <div class="tr-wrap" role="status" aria-live="polite">
    <div class="tr-card">
      <div class="tr-brand">
        <img class="tr-logo" :src="BRAND.logo" :alt="BRAND.name" />
        <span class="tr-name">{{ BRAND.name }}</span>
        <span class="tr-latin">{{ BRAND.latin }}</span>
      </div>

      <h3 class="tr-title">{{ title }}</h3>
      <p class="tr-label">{{ label }}</p>

      <div class="tr-bar"><i :style="{ width: Math.max(0, Math.min(100, progress)) + '%' }" /></div>
      <div class="tr-meta">
        <span>{{ Math.round(Math.max(0, Math.min(100, progress))) }}%</span>
        <span>{{ note }}</span>
      </div>

      <ol class="tr-steps">
        <li v-for="(t, i) in steps" :key="i" :class="{ on: i === active, done: i < active }">
          <i />{{ t }}
        </li>
      </ol>
    </div>
  </div>
</template>

<style scoped>
.tr-wrap{
  position:fixed;inset:0;z-index:210;display:flex;align-items:center;justify-content:center;
  background:var(--desk);padding:32px;pointer-events:none;
}
.tr-card{
  width:min(460px,100%);text-align:center;padding:38px 40px 34px;
  background:var(--sheet);border:1px solid var(--shell-line,var(--rule));
  border-radius:var(--radius);box-shadow:var(--shell-shadow,0 18px 48px rgba(0,0,0,.10));
}
.tr-brand{display:flex;align-items:baseline;justify-content:center;gap:9px;margin-bottom:30px}
.tr-logo{width:25px;height:25px;align-self:center}
.tr-name{font-family:var(--serif);font-size:20px;font-weight:600;letter-spacing:.08em;color:var(--tx)}
.tr-latin{font-family:var(--num);font-size:9.5px;letter-spacing:.22em;color:var(--ink3)}
.tr-title{margin:0 0 8px;font-family:var(--serif);font-size:17px;font-weight:600;color:var(--tx)}
.tr-label{margin:0 0 22px;font-size:12.5px;color:var(--ink2)}
.tr-bar{height:4px;border-radius:2px;background:var(--panel2);overflow:hidden}
.tr-bar i{
  display:block;height:100%;border-radius:2px;background:var(--seal);
  transition:width .42s cubic-bezier(.4,0,.2,1);position:relative;
}
/* 流动微光：transform 动画，不触发重排，性能友好 */
.tr-bar i::after{
  content:"";position:absolute;inset:0;width:44%;
  background:linear-gradient(90deg,transparent,rgba(255,255,255,.42),transparent);
  animation:tr-shine 1.5s linear infinite;
}
@keyframes tr-shine{from{transform:translateX(-100%)}to{transform:translateX(230%)}}
@media (prefers-reduced-motion:reduce){.tr-bar i::after{animation:none}.tr-bar i{transition:none}}
.tr-meta{display:flex;justify-content:space-between;margin-top:9px;font-family:var(--num);font-size:10.5px;color:var(--ink3)}
.tr-steps{display:flex;justify-content:center;gap:22px;list-style:none;padding:0;margin:32px 0 0;flex-wrap:wrap}
.tr-steps li{display:flex;align-items:center;gap:7px;font-size:11.5px;color:var(--ink3)}
.tr-steps li i{width:6px;height:6px;border-radius:50%;background:var(--rule2);flex:none}
.tr-steps li.on{color:var(--seal);font-weight:600}
.tr-steps li.on i{background:var(--seal);box-shadow:0 0 0 3px var(--seal-soft)}
.tr-steps li.done{color:var(--ink2)}
.tr-steps li.done i{background:var(--ok)}
@media (max-width:520px){.tr-steps{gap:12px}.tr-card{padding:30px 22px 26px}}
</style>
