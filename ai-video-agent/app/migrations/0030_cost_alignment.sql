-- 成本校准：加强档与标准档用的是同一套百炼云唇形（avatar_route 都是 dashscope），
-- 真实成本同样是 0.08 元/秒 = 4.8 元/分钟。0025 里把加强档写成 6 元/分钟属于高估，
-- 会让毛利账面偏低（37.5%），实际是 50%。这里按真实引擎单价对齐。
UPDATE sale_tiers SET model_cost_cents = 480 WHERE code = 'enhanced';
