import { defineStore } from 'pinia';
import { get, post } from '../api/http';

export interface TierPackage {
  id: string;
  name: string;
  point_amount: number;
  price_cents: number;
  enabled: boolean;
  /** 该套餐所属档位用的模型（由后端按档位配置算好，前端只展示） */
  model_label?: string;
}

export interface SaleTier {
  code: string;
  name: string;
  description: string;
  unit_price_cents: number;
  /** 单次充值默认积分（不是生成价） */
  point_cost: number;
  /** 生成计价单价：每分钟积分；本条价 = 每分钟积分 × 成片秒数 ÷ 60 */
  points_per_minute: number;
  enabled: boolean;
  model_label?: string;
  model_ready?: boolean;
}

export interface PointsEntry {
  id: number;
  delta: number;
  balance_after: number;
  reason: string;
  reason_label: string;
  ref_type: string | null;
  ref_id: string | null;
  note: string;
  created_at: string;
}

export function money(cents: number): string {
  return new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
    .format((Number(cents) || 0) / 100);
}

/** 档位每秒价（单位：分）：由「每分钟积分」换算，1 积分 = 1/rate 元。
 *  对外只说这个数：标准一秒一毛三、加强一秒一毛六、高品质一秒八毛。 */
export function centsPerSecond(pointsPerMinute: number, rate: number): number {
  const r = Number(rate) || 10;
  return Math.round((Number(pointsPerMinute) || 0) * 100 / 60 / r);
}

/** 余额还能出多少秒（按 60 秒一分钟反算，向下取整）。 */
export function secondsOf(points: number, pointsPerMinute: number): number {
  const ppm = Number(pointsPerMinute) || 0;
  return ppm > 0 ? Math.floor((Number(points) || 0) * 60 / ppm) : 0;
}

export const useTiers = defineStore('tiers', {
  state: () => ({
    items: [] as SaleTier[],
    packages: [] as TierPackage[],
    selectedCode: localStorage.getItem('aiv-sale-tier') || 'ordinary',
    points: 0,
    rate: 10,
    payment: { wechat: false, alipay: false } as Record<string, boolean>,
    loading: false,
  }),
  getters: {
    selected: (s): SaleTier | undefined => s.items.find(t => t.code === s.selectedCode) || s.items[0],
  },
  actions: {
    async load() {
      this.loading = true;
      try {
        const r = await get<{
          items: SaleTier[]; packages: TierPackage[]; points: number; rate: number;
          payment: Record<string, boolean>;
        }>('/api/tiers');
        this.items = r.items || [];
        this.packages = r.packages || [];
        this.points = r.points || 0;
        this.rate = r.rate || 10;
        this.payment = r.payment || { wechat: false, alipay: false };
        if (!this.items.some(t => t.code === this.selectedCode)) {
          this.selectedCode = this.items[0]?.code || '';
        }
        if (this.selectedCode) localStorage.setItem('aiv-sale-tier', this.selectedCode);
      } finally { this.loading = false; }
    },
    select(code: string) {
      if (!this.items.some(t => t.code === code)) return;
      this.selectedCode = code;
      localStorage.setItem('aiv-sale-tier', code);
    },
    async buy(provider: string, packageId?: string) {
      const r = await post<any>('/api/tiers/orders', {
        tier_code: this.selected?.code || 'ordinary', package_id: packageId || null,
        payment_provider: provider,
      });
      await this.load();
      return r;
    },
  },
});
