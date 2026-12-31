独立 Alembic 迁移目录占位。复制样板实现时，把 `version_table` 设为 `alembic_version_biz_replace_me`，只连接本服务的 `DATABASE_URL`，不要在迁移里引用 Kernel 表。
