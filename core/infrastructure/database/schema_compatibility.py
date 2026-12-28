#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""启动期关键数据库兼容性检查。"""

from loguru import logger
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine


_BACKTEST_STATUS_COLUMN_SQL = text(
    """
    SELECT COLUMN_TYPE
    FROM INFORMATION_SCHEMA.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'backtest_tasks'
      AND COLUMN_NAME = 'status'
    """
)
_SHORT_METADATA_LOCK_WAIT_SQL = text("SET SESSION lock_wait_timeout = 2")
_ADD_CANCELLED_STATUS_SQL = text(
    """
    ALTER TABLE `backtest_tasks`
    MODIFY COLUMN `status`
    ENUM('pending', 'running', 'completed', 'failed', 'cancelled')
    NOT NULL DEFAULT 'pending' COMMENT '任务状态'
    """
)

_CREATE_MESSAGE_PUSH_TABLE_SQL = text(
    """
    CREATE TABLE IF NOT EXISTS `message_push_configs` (
      `id` VARCHAR(36) NOT NULL,
      `user_id` VARCHAR(36) NOT NULL,
      `bot_type` ENUM('webhook','app') NOT NULL,
      `name` VARCHAR(100) NOT NULL,
      `description` VARCHAR(500) NULL,
      `webhook` TEXT NULL,
      `secret` TEXT NULL,
      `app_id` TEXT NULL,
      `app_secret` TEXT NULL,
      `receive_type` ENUM('chat_id','open_id','user_id','email') NULL,
      `receive_id` TEXT NULL,
      `enabled` TINYINT(1) NOT NULL DEFAULT 1,
      `last_test_status` ENUM('never','success','failed') NOT NULL DEFAULT 'never',
      `last_test_at` DATETIME NULL,
      `last_error` VARCHAR(500) NULL,
      `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
      `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
      PRIMARY KEY (`id`),
      KEY `idx_message_push_user` (`user_id`),
      KEY `idx_message_push_user_type` (`user_id`,`bot_type`),
      KEY `idx_message_push_user_enabled` (`user_id`,`enabled`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """
)


def enum_column_contains(column_type: str | None, value: str) -> bool:
    if not column_type:
        return False
    return f"'{value.lower()}'" in column_type.lower()


async def ensure_runtime_schema_compatibility(engine: AsyncEngine) -> bool:
    """幂等补齐旧库 ENUM；锁繁忙时快速放弃，绝不阻塞业务请求。"""
    async with engine.begin() as connection:
        result = await connection.execute(_BACKTEST_STATUS_COLUMN_SQL)
        column_type = result.scalar_one_or_none()
        if column_type is None:
            logger.warning("未找到 backtest_tasks.status，跳过回测状态兼容迁移")
            return False
        if enum_column_contains(column_type, "cancelled"):
            return False

        await connection.execute(_SHORT_METADATA_LOCK_WAIT_SQL)
        try:
            await connection.execute(_ADD_CANCELLED_STATUS_SQL)
        except DBAPIError as exc:
            logger.error(
                "backtest_tasks.status 兼容迁移未执行（2 秒内未取得锁或无 DDL 权限）；"
                "请在无回测运行时执行 migrations/011_add_backtest_cancelled_status.sql: {}",
                exc,
            )
            return False

        logger.info("backtest_tasks.status 已增加 cancelled 状态")
        return True


async def ensure_message_push_schema(engine: AsyncEngine) -> bool:
    """幂等创建消息推送配置表，正式环境亦可执行对应 migration。"""
    try:
        async with engine.begin() as connection:
            await connection.execute(_CREATE_MESSAGE_PUSH_TABLE_SQL)
        return True
    except DBAPIError as exc:
        logger.error(
            "message_push_configs 初始化失败；请执行 migrations/018_create_message_push_configs.sql: {}",
            exc,
        )
        return False


async def ensure_data_monitor_schema(engine: AsyncEngine) -> bool:
    """Create monitoring tables for existing installations."""
    from models.inner_models.base import Base
    from models.inner_models.data_monitor_model import (
        MonitorEventModel, MonitorRuleModel, MonitorSampleModel, MonitorTaskModel, MonitorTemplateModel,
    )

    tables = [model.__table__ for model in (MonitorRuleModel, MonitorTemplateModel, MonitorTaskModel, MonitorEventModel, MonitorSampleModel)]
    try:
        async with engine.begin() as connection:
            await connection.run_sync(lambda sync_connection: Base.metadata.create_all(sync_connection, tables=tables))
            for table in ("data_monitor_rules", "data_monitor_tasks"):
                columns = (await connection.execute(text(
                    "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :table_name"
                ), {"table_name": table})).scalars().all()
                additions = {
                    "rule_type": "VARCHAR(20) NOT NULL DEFAULT 'threshold'",
                    "window_minutes": "INT NULL",
                    "movement_unit": "VARCHAR(10) NULL",
                    "movement_direction": "VARCHAR(10) NULL",
                    "start_time": "VARCHAR(5) NULL",
                    "end_time": "VARCHAR(5) NULL",
                    "report_interval_minutes": "INT NULL",
                }
                for column, definition in additions.items():
                    if column not in columns:
                        await connection.execute(text(f"ALTER TABLE `{table}` ADD COLUMN `{column}` {definition}"))
        return True
    except DBAPIError as exc:
        logger.error("数据监控表初始化失败；请执行 migrations/020_create_data_monitor.sql: {}", exc)
        return False


_MODEL_DEFAULT_TABLE_SQL = text(
    """
    SELECT COUNT(*) FROM INFORMATION_SCHEMA.TABLES
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'model_compare_model'
    """
)
_MODEL_DEFAULT_COLUMN_SQL = text(
    """
    SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'model_compare_model'
      AND COLUMN_NAME = 'is_default'
    """
)
_ADD_MODEL_DEFAULT_COLUMN_SQL = text(
    """
    ALTER TABLE `model_compare_model`
    ADD COLUMN `is_default` TINYINT NOT NULL DEFAULT 0
    COMMENT '是否为默认模型（Agent 未显式绑定模型时使用；全局唯一）'
    """
)
_MODEL_TOOLS_COLUMN_SQL = text(
    """
    SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'model_compare_model'
      AND COLUMN_NAME = 'supported_tools'
    """
)
_ADD_MODEL_TOOLS_COLUMN_SQL = text(
    """
    ALTER TABLE `model_compare_model`
    ADD COLUMN `supported_tools` JSON NULL
    COMMENT '支持的工具能力列表（JSON数组，如 web_search/read_url/function_calling/vision/json_mode）'
    """
)
_SEED_MODEL_DEFAULT_SQL = text(
    """
    UPDATE `model_compare_model`
    SET `is_default` = 1
    WHERE `id` = (
        SELECT `id` FROM (
            SELECT `id` FROM `model_compare_model`
            WHERE `is_active` = 1
            ORDER BY `id`
            LIMIT 1
        ) AS first_active
    )
    """
)
_HAS_MODEL_DEFAULT_SQL = text(
    "SELECT COUNT(*) FROM `model_compare_model` WHERE `is_default` = 1"
)


_MODEL_EXTRA_MYSQL_COLS = (
    ("thinking_effort", "VARCHAR(16) NOT NULL DEFAULT 'auto' COMMENT '默认思考程度: auto/off/minimal/low/medium/high/xhigh'"),
    ("thinking_budget_tokens", "INT NULL COMMENT '思考 Token 预算（可选）'"),
    ("thinking_protocol", "VARCHAR(24) NOT NULL DEFAULT 'auto' COMMENT '思考参数协议: auto/openai_effort/deepseek_thinking/dashscope_thinking/anthropic_thinking'"),
    ("supports_temperature", "TINYINT NOT NULL DEFAULT 1 COMMENT '是否允许传递 temperature'"),
    ("timeout_seconds", "INT NULL COMMENT '单次请求超时时间（秒）'"),
)
_MODEL_EXTRA_SQLITE_COLS = (
    ("thinking_effort", "VARCHAR(16) NOT NULL DEFAULT 'auto'"),
    ("thinking_budget_tokens", "INTEGER"),
    ("thinking_protocol", "VARCHAR(24) NOT NULL DEFAULT 'auto'"),
    ("supports_temperature", "INTEGER NOT NULL DEFAULT 1"),
    ("timeout_seconds", "INTEGER"),
)


async def ensure_model_default_schema(engine: AsyncEngine) -> bool:
    """幂等补齐 model_compare_model 扩展列（is_default / supported_tools / 思考与运行时参数）。

    - 表不存在（全新库还没建表）时直接跳过，交给 init_db 建表；
    - 列不存在时补列；
    - 补列/升级后若没有任何默认模型，把最早的启用模型设为默认，避免升级后
      Agent 全部因「未配置默认模型」而跳过。
    """
    try:
        dialect_name = getattr(getattr(engine, "dialect", None), "name", None)
        async with engine.begin() as connection:
            if dialect_name == "sqlite":
                rows = (await connection.execute(text("PRAGMA table_info(model_compare_model)"))).fetchall()
                if not rows:
                    logger.info("sqlite model_compare_model 尚未创建，跳过兼容检查")
                    return False
                existing = {row[1] for row in rows}
                sqlite_cols = (
                    ("is_default", "INTEGER NOT NULL DEFAULT 0"),
                    ("supported_tools", "JSON"),
                    *_MODEL_EXTRA_SQLITE_COLS,
                )
                for col_name, col_def in sqlite_cols:
                    if col_name not in existing:
                        await connection.execute(
                            text(f"ALTER TABLE model_compare_model ADD COLUMN {col_name} {col_def}")
                        )
                        logger.info(f"sqlite model_compare_model.{col_name} 列已补齐")
            else:
                table_exists = (await connection.execute(_MODEL_DEFAULT_TABLE_SQL)).scalar_one()
                if not table_exists:
                    logger.info("model_compare_model 尚未创建，跳过 is_default 兼容检查")
                    return False

                has_column = (await connection.execute(_MODEL_DEFAULT_COLUMN_SQL)).scalar_one()
                if not has_column:
                    await connection.execute(_ADD_MODEL_DEFAULT_COLUMN_SQL)
                    logger.info("model_compare_model.is_default 列已补齐")

                has_tools_column = (await connection.execute(_MODEL_TOOLS_COLUMN_SQL)).scalar_one()
                if not has_tools_column:
                    await connection.execute(_ADD_MODEL_TOOLS_COLUMN_SQL)
                    logger.info("model_compare_model.supported_tools 列已补齐")

                existing_cols = {
                    row[0]
                    for row in (
                        await connection.execute(
                            text(
                                "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'model_compare_model'"
                            )
                        )
                    ).fetchall()
                }
                for col_name, col_def in _MODEL_EXTRA_MYSQL_COLS:
                    if col_name not in existing_cols:
                        await connection.execute(
                            text(f"ALTER TABLE `model_compare_model` ADD COLUMN `{col_name}` {col_def}")
                        )
                        logger.info(f"model_compare_model.{col_name} 列已补齐")

            default_count = (await connection.execute(_HAS_MODEL_DEFAULT_SQL)).scalar_one()
            if not default_count:
                await connection.execute(_SEED_MODEL_DEFAULT_SQL)
                seeded = (await connection.execute(_HAS_MODEL_DEFAULT_SQL)).scalar_one()
                if seeded:
                    logger.warning(
                        "未指定默认模型，已自动把最早的启用模型设为默认；"
                        "可在「模型管理」中调整（POST /v1/model-management/models/{id}/set-default）"
                    )
        return True
    except DBAPIError as exc:
        errno = getattr(getattr(exc, "orig", None), "args", [None])[0]
        if isinstance(errno, int) and errno in (1050, 1060):  # 表/列已存在
            return False
        logger.error("model_compare_model 兼容检查失败；请手动执行 migrations/030_add_model_thinking_and_runtime_config.sql: {}", exc)
        return False


async def ensure_trade_trajectory_schema(engine: AsyncEngine) -> bool:
    """幂等创建交易轨迹与复盘相关数据表。"""
    from models.inner_models.base import Base
    from models.inner_models.trade_trajectory_model import (
        AccountTradeRecordModel,
        PeriodicReviewModel,
        TradeReviewModel,
    )

    tables = [
        AccountTradeRecordModel.__table__,
        TradeReviewModel.__table__,
        PeriodicReviewModel.__table__,
    ]
    try:
        async with engine.begin() as connection:
            await connection.run_sync(
                lambda sync_connection: Base.metadata.create_all(sync_connection, tables=tables)
            )
            dialect_name = getattr(getattr(engine, "dialect", None), "name", None)
            if dialect_name == "mysql":
                column_specs = {
                    "trade_reviews": {
                        "ai_review_md": "TEXT NULL COMMENT 'AI 复盘诊断（Markdown）'",
                        "ai_model_name": "VARCHAR(100) NULL COMMENT '生成 AI 诊断的模型名称'",
                        "ai_generated_at": "DATETIME NULL COMMENT 'AI 诊断生成时间'",
                    },
                    "periodic_reviews": {
                        "ai_summary_md": "TEXT NULL COMMENT 'AI 周期复盘报告（Markdown）'",
                        "ai_model_name": "VARCHAR(100) NULL COMMENT '生成 AI 周期报告的模型名称'",
                        "ai_generated_at": "DATETIME NULL COMMENT 'AI 周期报告生成时间'",
                    },
                }
                for table_name, additions in column_specs.items():
                    existing_cols = (
                        await connection.execute(
                            text(
                                "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :table_name"
                            ),
                            {"table_name": table_name},
                        )
                    ).scalars().all()
                    for col_name, col_def in additions.items():
                        if col_name not in existing_cols:
                            await connection.execute(
                                text(f"ALTER TABLE `{table_name}` ADD COLUMN `{col_name}` {col_def}")
                            )
        return True
    except DBAPIError as exc:
        logger.error("交易轨迹表初始化失败；请执行 migrations/021~023 对应迁移脚本: {}", exc)
        return False


async def ensure_deep_research_schema(engine: AsyncEngine) -> bool:
    """幂等创建深度研判报告数据表。"""
    from models.inner_models.base import Base
    from models.inner_models.deep_research_model import DeepResearchReportModel

    tables = [DeepResearchReportModel.__table__]
    try:
        async with engine.begin() as connection:
            await connection.run_sync(
                lambda sync_connection: Base.metadata.create_all(sync_connection, tables=tables)
            )
        return True
    except DBAPIError as exc:
        logger.error("深度研判表初始化失败；请执行 migrations/024_create_deep_research_reports.sql: {}", exc)
        return False


async def ensure_position_analysis_schema(engine: AsyncEngine) -> bool:
    """幂等创建持仓分析 AI 诊断报告数据表。"""
    from models.inner_models.base import Base
    from models.inner_models.position_analysis_model import PositionAnalysisReportModel

    tables = [PositionAnalysisReportModel.__table__]
    try:
        async with engine.begin() as connection:
            await connection.run_sync(
                lambda sync_connection: Base.metadata.create_all(sync_connection, tables=tables)
            )
        return True
    except DBAPIError as exc:
        logger.error(
            "持仓分析表初始化失败；请执行 migrations/025_create_position_analysis_reports.sql: {}",
            exc,
        )
        return False


async def ensure_trader_live_runtime_schema(engine: AsyncEngine) -> bool:
    """幂等创建实盘运行时持久化表，并扩宽 trader_states / trader_execution_events 关键列长度。"""
    from models.inner_models.base import Base
    from models.inner_models.trader_state_model import (
        TraderEventModel,
        TraderExecutionEventModel,
        TraderLiveRuntimeModel,
        TraderOrderProposalModel,
        TraderStateModel,
        TraderTurnModel,
    )

    tables = [
        TraderStateModel.__table__,
        TraderTurnModel.__table__,
        TraderEventModel.__table__,
        TraderOrderProposalModel.__table__,
        TraderExecutionEventModel.__table__,
        TraderLiveRuntimeModel.__table__,
    ]
    try:
        async with engine.begin() as connection:
            await connection.run_sync(
                lambda sync_connection: Base.metadata.create_all(sync_connection, tables=tables)
            )
            dialect_name = getattr(getattr(engine, "dialect", None), "name", None)
            if dialect_name == "mysql":
                widen_specs = [
                    ("trader_states", "agent_id", 100, "VARCHAR(100) NOT NULL COMMENT '交易Agent ID'"),
                    ("trader_execution_events", "client_intent_id", 128, "VARCHAR(128) NULL COMMENT '客户端意图ID'"),
                ]
                for table_name, col_name, target_len, col_def in widen_specs:
                    max_len = (
                        await connection.execute(
                            text(
                                "SELECT CHARACTER_MAXIMUM_LENGTH FROM INFORMATION_SCHEMA.COLUMNS "
                                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :table_name AND COLUMN_NAME = :col_name"
                            ),
                            {"table_name": table_name, "col_name": col_name},
                        )
                    ).scalar_one_or_none()
                    if max_len is not None and int(max_len) < target_len:
                        await connection.execute(
                            text(f"ALTER TABLE `{table_name}` MODIFY COLUMN `{col_name}` {col_def}")
                        )
                        logger.info(f"{table_name}.{col_name} 已扩宽至 VARCHAR({target_len})")
        return True
    except DBAPIError as exc:
        logger.error(
            "实盘交易员状态表兼容检查失败；请执行 migrations/026_upgrade_trader_live_runtime.sql: {}",
            exc,
        )
        return False


async def ensure_trader_playbook_schema(engine: AsyncEngine) -> bool:
    """幂等创建计划驱动 CIO 交易 Agent 相关数据表（Playbook / 复盘 / 经验库 / 投委会指令）。"""
    from models.inner_models.base import Base
    from models.inner_models.trader_playbook_model import (
        TraderDirectiveModel,
        TraderLessonModel,
        TraderPlaybookModel,
        TraderPostMortemModel,
    )

    tables = [
        TraderPlaybookModel.__table__,
        TraderPostMortemModel.__table__,
        TraderLessonModel.__table__,
        TraderDirectiveModel.__table__,
    ]
    try:
        async with engine.begin() as connection:
            await connection.run_sync(
                lambda sync_connection: Base.metadata.create_all(sync_connection, tables=tables)
            )
        return True
    except DBAPIError as exc:
        logger.error(
            "CIO 作战计划表初始化失败；请执行 migrations/027_create_trader_playbooks.sql: {}",
            exc,
        )
        return False


async def ensure_exchange_account_sandbox_schema(engine: AsyncEngine) -> bool:
    """幂等为 exchange_accounts 补齐账户级 is_sandbox 字段，支持实盘与 OKX 模拟盘并行。"""
    try:
        dialect_name = getattr(getattr(engine, "dialect", None), "name", None)
        async with engine.begin() as connection:
            if dialect_name == "mysql":
                table_exists = (
                    await connection.execute(
                        text(
                            "SELECT COUNT(*) FROM INFORMATION_SCHEMA.TABLES "
                            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'exchange_accounts'"
                        )
                    )
                ).scalar_one()
                if not table_exists:
                    return False
                has_col = (
                    await connection.execute(
                        text(
                            "SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS "
                            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'exchange_accounts' "
                            "AND COLUMN_NAME = 'is_sandbox'"
                        )
                    )
                ).scalar_one()
                if not has_col:
                    await connection.execute(
                        text(
                            "ALTER TABLE `exchange_accounts` "
                            "ADD COLUMN `is_sandbox` TINYINT(1) NOT NULL DEFAULT 0 "
                            "COMMENT '是否为模拟盘账户（1=OKX模拟盘，0=OKX实盘）' AFTER `read_only`"
                        )
                    )
                    logger.info("exchange_accounts.is_sandbox 列已补齐")
            elif dialect_name == "sqlite":
                rows = (await connection.execute(text("PRAGMA table_info(exchange_accounts)"))).fetchall()
                if rows and not any(row[1] == "is_sandbox" for row in rows):
                    await connection.execute(
                        text("ALTER TABLE exchange_accounts ADD COLUMN is_sandbox BOOLEAN NOT NULL DEFAULT 0")
                    )
                    logger.info("sqlite exchange_accounts.is_sandbox 列已补齐")
        return True
    except DBAPIError as exc:
        logger.error(
            "exchange_accounts.is_sandbox 兼容检查失败；请执行 migrations/028_add_exchange_account_is_sandbox.sql: {}",
            exc,
        )
        return False


async def ensure_opportunity_and_watchlist_schema(engine: AsyncEngine) -> bool:
    """幂等升级 favorite_symbols 扩展列，并创建 opportunity_scan_runs 表。"""
    from models.inner_models.base import Base
    from models.inner_models.favorite_symbol_model import FavoriteSymbolModel
    from models.inner_models.opportunity_analysis_model import OpportunityScanRunModel

    tables = [FavoriteSymbolModel.__table__, OpportunityScanRunModel.__table__]
    mysql_add_cols = [
        ("canonical_symbol", "VARCHAR(50) NULL COMMENT '规范简称'"),
        ("asset_class", "VARCHAR(20) NOT NULL DEFAULT 'crypto' COMMENT '资产类别'"),
        ("inst_type", "VARCHAR(16) NOT NULL DEFAULT 'SWAP' COMMENT '市场类型'"),
        ("group_name", "VARCHAR(40) NOT NULL DEFAULT '默认自选' COMMENT '自选分组'"),
        ("pinned", "TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否置顶'"),
        ("source", "VARCHAR(24) NOT NULL DEFAULT 'manual' COMMENT '入池来源'"),
        ("bias", "VARCHAR(16) NOT NULL DEFAULT 'neutral' COMMENT '方向倾向'"),
        ("added_price", "DOUBLE NULL COMMENT '入池参考价'"),
        ("target_entry_low", "DOUBLE NULL COMMENT '关注区间下沿'"),
        ("target_entry_high", "DOUBLE NULL COMMENT '关注区间上沿'"),
        ("invalidation_price", "DOUBLE NULL COMMENT '失效参考位'"),
        ("target_price", "DOUBLE NULL COMMENT '目标参考位'"),
        ("opportunity_score", "INT NULL COMMENT '机会评分'"),
        ("thesis", "TEXT NULL COMMENT '入池逻辑/备注'"),
        ("tags_json", "JSON NULL COMMENT '标签列表'"),
        ("updated_at", "DATETIME NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间'"),
    ]
    sqlite_add_cols = [
        ("canonical_symbol", "VARCHAR(50)"),
        ("asset_class", "VARCHAR(20) NOT NULL DEFAULT 'crypto'"),
        ("inst_type", "VARCHAR(16) NOT NULL DEFAULT 'SWAP'"),
        ("group_name", "VARCHAR(40) NOT NULL DEFAULT '默认自选'"),
        ("pinned", "BOOLEAN NOT NULL DEFAULT 0"),
        ("source", "VARCHAR(24) NOT NULL DEFAULT 'manual'"),
        ("bias", "VARCHAR(16) NOT NULL DEFAULT 'neutral'"),
        ("added_price", "FLOAT"),
        ("target_entry_low", "FLOAT"),
        ("target_entry_high", "FLOAT"),
        ("invalidation_price", "FLOAT"),
        ("target_price", "FLOAT"),
        ("opportunity_score", "INTEGER"),
        ("thesis", "TEXT"),
        ("tags_json", "JSON"),
        ("updated_at", "DATETIME"),
    ]
    try:
        dialect_name = getattr(getattr(engine, "dialect", None), "name", None)
        async with engine.begin() as connection:
            await connection.run_sync(
                lambda sync_connection: Base.metadata.create_all(sync_connection, tables=tables)
            )
            if dialect_name == "mysql":
                existing = {
                    row[0]
                    for row in (
                        await connection.execute(
                            text(
                                "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'favorite_symbols'"
                            )
                        )
                    ).fetchall()
                }
                for col_name, col_def in mysql_add_cols:
                    if col_name not in existing:
                        await connection.execute(
                            text(f"ALTER TABLE `favorite_symbols` ADD COLUMN `{col_name}` {col_def}")
                        )
                        logger.info(f"favorite_symbols.{col_name} 列已补齐")
            elif dialect_name == "sqlite":
                rows = (await connection.execute(text("PRAGMA table_info(favorite_symbols)"))).fetchall()
                existing = {row[1] for row in rows}
                for col_name, col_def in sqlite_add_cols:
                    if col_name not in existing:
                        await connection.execute(
                            text(f"ALTER TABLE favorite_symbols ADD COLUMN {col_name} {col_def}")
                        )
                        logger.info(f"sqlite favorite_symbols.{col_name} 列已补齐")
        return True
    except DBAPIError as exc:
        logger.error(
            "自选扩展与机会分析表兼容检查失败；请执行 migrations/029_upgrade_favorites_and_opportunity_analysis.sql: {}",
            exc,
        )
        return False


async def ensure_news_intelligence_schema(engine: AsyncEngine) -> bool:
    """
    确保消息面分析表具备多源 API 采集与结构化情绪/星级字段：
    - news_intelligence_agents.collection_mode, llm_model_id (nullable)
    - news_intelligence_items.sentiment, importance, event_type, related_symbols
    """
    dialect_name = engine.dialect.name
    if dialect_name not in ("mysql", "sqlite"):
        return True

    agent_mysql_cols = (
        ("collection_mode", "VARCHAR(32) NOT NULL DEFAULT 'api_hybrid' COMMENT '采集模式: api_hybrid|api_only|llm_search'"),
    )
    agent_sqlite_cols = (
        ("collection_mode", "VARCHAR(32) NOT NULL DEFAULT 'api_hybrid'"),
    )
    item_mysql_cols = (
        ("sentiment", "VARCHAR(16) NULL COMMENT '情绪方向: bullish|bearish|neutral'"),
        ("importance", "INT NOT NULL DEFAULT 1 COMMENT '重要度星级 1-3'"),
        ("event_type", "VARCHAR(32) NOT NULL DEFAULT 'news' COMMENT '条目类型: news|macro_calendar'"),
        ("related_symbols", "JSON NULL COMMENT '关联标的列表'"),
    )
    item_sqlite_cols = (
        ("sentiment", "VARCHAR(16)"),
        ("importance", "INTEGER NOT NULL DEFAULT 1"),
        ("event_type", "VARCHAR(32) NOT NULL DEFAULT 'news'"),
        ("related_symbols", "JSON"),
    )

    try:
        async with engine.begin() as connection:
            if dialect_name == "mysql":
                agent_tbl = (
                    await connection.execute(
                        text(
                            "SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES "
                            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'news_intelligence_agents'"
                        )
                    )
                ).fetchone()
                if agent_tbl:
                    existing_a = {
                        row[0]
                        for row in (
                            await connection.execute(
                                text(
                                    "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'news_intelligence_agents'"
                                )
                            )
                        ).fetchall()
                    }
                    for col_name, col_def in agent_mysql_cols:
                        if col_name not in existing_a:
                            await connection.execute(
                                text(f"ALTER TABLE `news_intelligence_agents` ADD COLUMN `{col_name}` {col_def}")
                            )
                            logger.info(f"news_intelligence_agents.{col_name} 列已补齐")
                    # 允许 api_only 模式不绑定 LLM
                    llm_nullable = (
                        await connection.execute(
                            text(
                                "SELECT IS_NULLABLE FROM INFORMATION_SCHEMA.COLUMNS "
                                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'news_intelligence_agents' "
                                "AND COLUMN_NAME = 'llm_model_id'"
                            )
                        )
                    ).fetchone()
                    if llm_nullable and str(llm_nullable[0]).upper() == "NO":
                        await connection.execute(
                            text(
                                "ALTER TABLE `news_intelligence_agents` "
                                "MODIFY COLUMN `llm_model_id` INT NULL COMMENT 'LLM 模型 ID（api_only 模式可为空）'"
                            )
                        )
                        logger.info("news_intelligence_agents.llm_model_id 已放宽为可空（支持纯 API 零 Token 模式）")

                item_tbl = (
                    await connection.execute(
                        text(
                            "SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES "
                            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'news_intelligence_items'"
                        )
                    )
                ).fetchone()
                if item_tbl:
                    existing_i = {
                        row[0]
                        for row in (
                            await connection.execute(
                                text(
                                    "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'news_intelligence_items'"
                                )
                            )
                        ).fetchall()
                    }
                    for col_name, col_def in item_mysql_cols:
                        if col_name not in existing_i:
                            await connection.execute(
                                text(f"ALTER TABLE `news_intelligence_items` ADD COLUMN `{col_name}` {col_def}")
                            )
                            logger.info(f"news_intelligence_items.{col_name} 列已补齐")
            elif dialect_name == "sqlite":
                a_rows = (await connection.execute(text("PRAGMA table_info(news_intelligence_agents)"))).fetchall()
                if a_rows:
                    existing_a = {row[1] for row in a_rows}
                    for col_name, col_def in agent_sqlite_cols:
                        if col_name not in existing_a:
                            await connection.execute(
                                text(f"ALTER TABLE news_intelligence_agents ADD COLUMN {col_name} {col_def}")
                            )
                i_rows = (await connection.execute(text("PRAGMA table_info(news_intelligence_items)"))).fetchall()
                if i_rows:
                    existing_i = {row[1] for row in i_rows}
                    for col_name, col_def in item_sqlite_cols:
                        if col_name not in existing_i:
                            await connection.execute(
                                text(f"ALTER TABLE news_intelligence_items ADD COLUMN {col_name} {col_def}")
                            )
        return True
    except DBAPIError as exc:
        logger.error("消息面分析扩展表兼容检查失败: {}", exc)
        return False


async def ensure_trading_agent_pin_schema(engine: AsyncEngine) -> bool:
    """幂等补齐 trading_agents.is_pinned 列（支持置顶与默认进入的 Agent）。"""
    dialect_name = getattr(getattr(engine, "dialect", None), "name", None)
    if dialect_name not in ("mysql", "sqlite"):
        return True
    try:
        async with engine.begin() as connection:
            if dialect_name == "sqlite":
                rows = (await connection.execute(text("PRAGMA table_info(trading_agents)"))).fetchall()
                if not rows:
                    return False
                existing = {row[1] for row in rows}
                if "is_pinned" not in existing:
                    await connection.execute(
                        text("ALTER TABLE trading_agents ADD COLUMN is_pinned INTEGER NOT NULL DEFAULT 0")
                    )
                    logger.info("sqlite trading_agents.is_pinned 列已补齐")
            else:
                tbl = (
                    await connection.execute(
                        text(
                            "SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES "
                            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'trading_agents'"
                        )
                    )
                ).fetchone()
                if not tbl:
                    return False
                col = (
                    await connection.execute(
                        text(
                            "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'trading_agents' "
                            "AND COLUMN_NAME = 'is_pinned'"
                        )
                    )
                ).fetchone()
                if not col:
                    await connection.execute(
                        text(
                            "ALTER TABLE `trading_agents` ADD COLUMN `is_pinned` TINYINT(1) NOT NULL DEFAULT 0 "
                            "COMMENT '是否置顶（默认进入的 Agent）'"
                        )
                    )
                    logger.info("trading_agents.is_pinned 列已补齐")
        return True
    except DBAPIError as exc:
        logger.error("trading_agents.is_pinned 兼容检查失败: {}", exc)
        return False
