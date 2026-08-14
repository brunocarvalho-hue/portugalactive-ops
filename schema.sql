-- PortugalActive Ops — schema (SQLite for desenvolvimento; compatível com Postgres com pequenos ajustes,
-- ver README.md secção "Migrar para Postgres").

CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT UNIQUE NOT NULL,
  password_hash TEXT NOT NULL,
  full_name TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('admin','operador')),
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS clusters (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  macro_regiao TEXT NOT NULL,
  concelho TEXT NOT NULL UNIQUE,
  estado TEXT NOT NULL DEFAULT 'Sem presença',
  observacoes TEXT
);

CREATE TABLE IF NOT EXISTS properties (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  codigo_pa TEXT,
  nick TEXT NOT NULL UNIQUE,
  titulo TEXT NOT NULL,
  tipo TEXT,
  tipologia TEXT,
  tier TEXT,
  morada TEXT,
  cluster_id INTEGER REFERENCES clusters(id),
  distrito TEXT,
  subcluster TEXT,
  custom_attributes TEXT NOT NULL DEFAULT '{}',
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

-- Comentários/atributos livres por propriedade (ex.: "Lock code", "Wifi", "Alarme").
-- is_sensitive marca campos como o código da fechadura para poderes decidir mostrar/ocultar por perfil.
CREATE TABLE IF NOT EXISTS property_comments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  property_id INTEGER NOT NULL REFERENCES properties(id) ON DELETE CASCADE,
  label TEXT NOT NULL,
  value TEXT NOT NULL,
  is_sensitive INTEGER NOT NULL DEFAULT 0,
  created_by INTEGER REFERENCES users(id),
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS suppliers (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  nome TEXT NOT NULL UNIQUE,
  tipo TEXT NOT NULL CHECK(tipo IN ('interno','externo')),
  area_atuacao TEXT NOT NULL DEFAULT '',
  estado TEXT NOT NULL DEFAULT 'Por confirmar',
  capacidade_dia INTEGER,
  preco_hora REAL,
  observacoes TEXT,
  fornecedor_reserva_id INTEGER REFERENCES suppliers(id)
);

-- Preço por tipologia (genérico) OU por propriedade específica (override, ex.: Daniela e Sónia).
CREATE TABLE IF NOT EXISTS supplier_pricing (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  supplier_id INTEGER NOT NULL REFERENCES suppliers(id) ON DELETE CASCADE,
  tipologia TEXT,
  property_id INTEGER REFERENCES properties(id) ON DELETE CASCADE,
  cleaning_type_id INTEGER REFERENCES cleaning_types(id),
  preco REAL NOT NULL,
  estado TEXT,
  notas TEXT
);

CREATE TABLE IF NOT EXISTS cleaning_types (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  code TEXT UNIQUE NOT NULL,
  label TEXT NOT NULL,
  descricao TEXT,
  guest_requested INTEGER NOT NULL DEFAULT 0,
  guesty_sync INTEGER NOT NULL DEFAULT 0,
  ordem INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS checkouts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  property_id INTEGER NOT NULL REFERENCES properties(id),
  checkout_date TEXT NOT NULL,
  next_checkin_date TEXT,
  cleaning_type_id INTEGER REFERENCES cleaning_types(id),
  source TEXT NOT NULL DEFAULT 'manual',
  notas TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS cleaning_jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  checkout_id INTEGER NOT NULL REFERENCES checkouts(id) ON DELETE CASCADE,
  supplier_id INTEGER REFERENCES suppliers(id),
  cost REAL,
  scheduled_date TEXT,
  status TEXT NOT NULL DEFAULT 'sugerido' CHECK(status IN ('sugerido','confirmado','feito','falhado')),
  overridden INTEGER NOT NULL DEFAULT 0,
  confirmed_at TEXT,
  done_at TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS sla_rules (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  supplier_id INTEGER REFERENCES suppliers(id),
  metric TEXT NOT NULL CHECK(metric IN ('pontualidade','turnaround','qualidade')),
  descricao TEXT NOT NULL,
  limite TEXT NOT NULL,
  penalizacao TEXT,
  active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS sla_records (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cleaning_job_id INTEGER REFERENCES cleaning_jobs(id) ON DELETE CASCADE,
  supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
  metric TEXT NOT NULL,
  compliant INTEGER NOT NULL,
  detalhe TEXT,
  recorded_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS reviews (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  checkout_id INTEGER REFERENCES checkouts(id) ON DELETE CASCADE,
  origem TEXT NOT NULL DEFAULT 'Manual',
  rating REAL,
  cleanliness_rating REAL,
  comentario TEXT,
  imported_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS alerts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tipo TEXT NOT NULL,
  severidade TEXT NOT NULL CHECK(severidade IN ('alta','media','baixa')),
  supplier_id INTEGER REFERENCES suppliers(id),
  checkout_id INTEGER REFERENCES checkouts(id),
  cleaning_job_id INTEGER REFERENCES cleaning_jobs(id),
  mensagem TEXT NOT NULL,
  acao_sugerida TEXT NOT NULL,
  acao_url TEXT,
  estado TEXT NOT NULL DEFAULT 'aberto' CHECK(estado IN ('aberto','em_curso','resolvido')),
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  resolved_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_checkouts_date ON checkouts(checkout_date);
CREATE INDEX IF NOT EXISTS idx_jobs_checkout ON cleaning_jobs(checkout_id);
CREATE INDEX IF NOT EXISTS idx_alerts_estado ON alerts(estado);
CREATE INDEX IF NOT EXISTS idx_properties_cluster ON properties(cluster_id);
