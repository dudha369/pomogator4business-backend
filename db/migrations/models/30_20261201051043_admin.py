from tortoise import BaseDBAsyncClient

RUN_IN_TRANSACTION = True


async def upgrade(db: BaseDBAsyncClient) -> str:
    return """
        CREATE TABLE IF NOT EXISTS "admin_audit" (
    "id" BIGSERIAL NOT NULL PRIMARY KEY,
    "actor_id" BIGINT NOT NULL,
    "action" VARCHAR(40) NOT NULL,
    "target_id" BIGINT,
    "details" JSONB NOT NULL,
    "created_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS "idx_admin_audit_actor_i_ba8cb3" ON "admin_audit" ("actor_id");
CREATE INDEX IF NOT EXISTS "idx_admin_audit_target__05a129" ON "admin_audit" ("target_id");
CREATE INDEX IF NOT EXISTS "idx_admin_audit_created_dd2b26" ON "admin_audit" ("created_at");
COMMENT ON TABLE "admin_audit" IS 'Журнал изменяющих действий. Из интерфейса не правится и не удаляется.';
        CREATE TABLE IF NOT EXISTS "admin_users" (
    "user_id" BIGINT NOT NULL PRIMARY KEY,
    "role" VARCHAR(10) NOT NULL,
    "added_by" BIGINT NOT NULL,
    "created_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
COMMENT ON TABLE "admin_users" IS 'Назначенные администраторы. Root живёт только в `ADMIN_USER_IDS` и здесь не хранится.';
        CREATE TABLE IF NOT EXISTS "app_flags" (
    "key" VARCHAR(64) NOT NULL PRIMARY KEY,
    "value" JSONB NOT NULL,
    "updated_by" BIGINT,
    "updated_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
COMMENT ON TABLE "app_flags" IS 'Глобальные переключатели: перерыв, режим доступа, функции.';
        CREATE TABLE IF NOT EXISTS "bans" (
    "id" BIGSERIAL NOT NULL PRIMARY KEY,
    "user_id" BIGINT NOT NULL,
    "reason" VARCHAR(500),
    "until" BIGINT,
    "by" BIGINT NOT NULL,
    "created_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "lifted_at" TIMESTAMPTZ,
    "lifted_by" BIGINT
);
CREATE INDEX IF NOT EXISTS "idx_bans_user_id_8b15df" ON "bans" ("user_id");
COMMENT ON TABLE "bans" IS 'Бан: источник истины. Активен, пока `lifted_at` пуст и срок не вышел.';
        CREATE TABLE IF NOT EXISTS "user_daily" (
    "id" BIGSERIAL NOT NULL PRIMARY KEY,
    "user_id" BIGINT NOT NULL,
    "day" DATE NOT NULL,
    CONSTRAINT "uid_user_daily_user_id_5e7b57" UNIQUE ("user_id", "day")
);
CREATE INDEX IF NOT EXISTS "idx_user_daily_day_aa6b58" ON "user_daily" ("day");
COMMENT ON TABLE "user_daily" IS 'Активность по дням: основа DAU/WAU/MAU. Одна строка на человека в сутки.';
        CREATE TABLE IF NOT EXISTS "user_labels" (
    "id" BIGSERIAL NOT NULL PRIMARY KEY,
    "user_id" BIGINT NOT NULL,
    "label" VARCHAR(16) NOT NULL,
    "by" BIGINT NOT NULL,
    "created_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT "uid_user_labels_user_id_d6757b" UNIQUE ("user_id", "label")
);
CREATE INDEX IF NOT EXISTS "idx_user_labels_user_id_adf7fd" ON "user_labels" ("user_id");
        CREATE TABLE IF NOT EXISTS "user_notes" (
    "user_id" BIGINT NOT NULL PRIMARY KEY,
    "note" TEXT NOT NULL,
    "updated_by" BIGINT NOT NULL,
    "updated_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
COMMENT ON TABLE "user_notes" IS 'Заметка администратора о пользователе (видна только администраторам).';
        CREATE TABLE IF NOT EXISTS "user_warnings" (
    "id" BIGSERIAL NOT NULL PRIMARY KEY,
    "user_id" BIGINT NOT NULL,
    "reason" VARCHAR(500),
    "by" BIGINT NOT NULL,
    "created_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS "idx_user_warnin_user_id_13da23" ON "user_warnings" ("user_id");
        ALTER TABLE "bot_users" ADD "name" VARCHAR(64);
        ALTER TABLE "bot_users" ADD "username" VARCHAR(32);
        CREATE INDEX IF NOT EXISTS "idx_bot_users_usernam_c340df" ON "bot_users" ("username");"""


async def downgrade(db: BaseDBAsyncClient) -> str:
    return """
        DROP INDEX IF EXISTS "idx_bot_users_usernam_c340df";
        ALTER TABLE "bot_users" DROP COLUMN "name";
        ALTER TABLE "bot_users" DROP COLUMN "username";
        DROP TABLE IF EXISTS "user_daily";
        DROP TABLE IF EXISTS "user_notes";
        DROP TABLE IF EXISTS "user_warnings";
        DROP TABLE IF EXISTS "user_labels";
        DROP TABLE IF EXISTS "bans";
        DROP TABLE IF EXISTS "admin_audit";
        DROP TABLE IF EXISTS "admin_users";
        DROP TABLE IF EXISTS "app_flags";"""


MODELS_STATE = (
    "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"
)
