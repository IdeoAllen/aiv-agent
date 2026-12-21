-- 先做后付：无套餐余额时仍可生成，但在支付确认前禁止下载与发布。
CREATE TABLE IF NOT EXISTS unpaid_outputs (
  id           TEXT PRIMARY KEY,
  user_id      TEXT NOT NULL,
  project_id   TEXT,
  tier_code    TEXT NOT NULL,
  quantity     INTEGER NOT NULL DEFAULT 1,
  amount_cents INTEGER NOT NULL,
  state        TEXT NOT NULL DEFAULT 'pending',   -- pending / paid / void
  note         TEXT,
  created_at   TEXT NOT NULL,
  paid_at      TEXT,
  paid_by      TEXT
);

CREATE INDEX IF NOT EXISTS idx_unpaid_user_state ON unpaid_outputs(user_id, state);
CREATE INDEX IF NOT EXISTS idx_unpaid_project ON unpaid_outputs(project_id);
