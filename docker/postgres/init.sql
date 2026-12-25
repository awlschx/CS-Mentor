-- 初始化 PostgreSQL 核心扩展：pgvector (向量检索) 与 pg_trgm (三元组模糊/中文子串全文检索增强)
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
