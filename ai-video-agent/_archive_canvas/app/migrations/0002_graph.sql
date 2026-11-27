-- 节点画布版：图 / 节点 / 边 / 节点运行表（ADR-0001 v2.0）
-- jobs.stage / upstream_dirty 停写但保留列兼容；语义由 node_runs 承担。

ALTER TABLE jobs ADD COLUMN graph_id TEXT;
ALTER TABLE jobs ADD COLUMN graph_version TEXT;
ALTER TABLE jobs ADD COLUMN trigger_mode TEXT DEFAULT 'full';
ALTER TABLE jobs ADD COLUMN aggregate_state TEXT DEFAULT 'pending';
CREATE INDEX IF NOT EXISTS idx_jobs_graph ON jobs(graph_id);

ALTER TABLE licenses ADD COLUMN note TEXT;

CREATE TABLE IF NOT EXISTS graphs (
  id TEXT PRIMARY KEY, name TEXT NOT NULL,
  schema_version TEXT NOT NULL DEFAULT '1.0',
  canvas_json TEXT NOT NULL,
  preset_key TEXT, is_example INTEGER DEFAULT 0,
  created_at TEXT, updated_at TEXT
);

CREATE TABLE IF NOT EXISTS nodes (
  id TEXT PRIMARY KEY, graph_id TEXT NOT NULL,
  node_type TEXT NOT NULL, label TEXT, impl_key TEXT,
  params_json TEXT NOT NULL DEFAULT '{}',
  profile_override TEXT, provider_override TEXT, model_key TEXT,
  pos_x REAL, pos_y REAL, width REAL, height REAL,
  group_id TEXT, multi_instance INTEGER DEFAULT 1,
  dirty INTEGER DEFAULT 0, input_hash TEXT, created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_nodes_graph ON nodes(graph_id);

CREATE TABLE IF NOT EXISTS edges (
  id TEXT PRIMARY KEY, graph_id TEXT NOT NULL,
  source_node_id TEXT, source_port TEXT,
  target_node_id TEXT, target_port TEXT,
  label TEXT, color TEXT, created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_edges_graph ON edges(graph_id);

CREATE TABLE IF NOT EXISTS node_runs (
  id TEXT PRIMARY KEY, job_id TEXT, graph_id TEXT, node_id TEXT,
  state TEXT NOT NULL, attempt INTEGER DEFAULT 0,
  profile_source TEXT, provider TEXT, impl TEXT,
  input_hash TEXT, output_json TEXT,
  error_code TEXT, error_message TEXT,
  percent REAL, elapsed_ms INTEGER,
  cancel_requested INTEGER DEFAULT 0,
  cache_hit INTEGER DEFAULT 0,
  started_at TEXT, finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_nr_job ON node_runs(job_id);
CREATE INDEX IF NOT EXISTS idx_nr_hash ON node_runs(node_id, input_hash, state);
