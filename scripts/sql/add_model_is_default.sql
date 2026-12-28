-- =============================================================================
-- 模型管理：增加「默认模型」标记
--
-- 背景：Agent 未显式绑定模型时，使用的模型统一来自「模型管理」里 is_default=1
--       的那条记录；代码中不再有本地/env 兜底模型。
--
-- 说明：
-- 1. 后端启动时会自动执行同样的兼容检查（core/infrastructure/database/schema_compatibility.py
--    的 ensure_model_default_schema），正常情况下无需手动执行本脚本；
-- 2. 若自动迁移因权限/锁失败，可手动执行；
-- 3. 列已存在时 ADD COLUMN 会报 1060，忽略即可；索引已存在时报 1061，忽略即可。
-- =============================================================================

ALTER TABLE `model_compare_model`
    ADD COLUMN `is_default` TINYINT NOT NULL DEFAULT 0
    COMMENT '是否为默认模型（Agent 未显式绑定模型时使用；全局唯一）';

ALTER TABLE `model_compare_model`
    ADD INDEX `ix_model_compare_model_is_default` (`is_default`);

-- 升级后若一个默认模型都没有，把最早的启用模型设为默认（与服务启动逻辑一致）
UPDATE `model_compare_model`
SET `is_default` = 1
WHERE `id` = (
    SELECT `id` FROM (
        SELECT `id` FROM `model_compare_model`
        WHERE `is_active` = 1
        ORDER BY `id`
        LIMIT 1
    ) AS first_active
);

-- 校验：应当只有一条 is_default = 1
SELECT `id`, `model_id`, `name`, `provider`, `is_active`, `is_default`
FROM `model_compare_model`
ORDER BY `is_default` DESC, `id` ASC;
