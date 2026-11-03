-- ============================================================
-- HotPress 其余实体表（对照需求文档 5.1，source_item 除外）
-- 引擎：MySQL 8.0，UTF8MB4
-- 依赖：001_source_item.sql 先执行
-- ============================================================

-- 候选选题 hot_topic
CREATE TABLE IF NOT EXISTS `hot_topic` (
    `id`               BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `title`            VARCHAR(512)    NOT NULL COMMENT '选题标题',
    `heat_score`       DECIMAL(10,2)   NULL COMMENT '热度分(四因子融合)',
    `match_score`      DECIMAL(5,2)    NULL COMMENT '定位匹配分(0~100)',
    `match_detail`     JSON            NULL COMMENT '为什么入选/推荐理由素材',
    `recommend_reason` TEXT            NULL COMMENT '推荐理由(为什么值得写/切入角度)',
    `source_item_ids`  JSON            NULL COMMENT '聚合来源素材id列表',
    `status`           VARCHAR(32)     NOT NULL DEFAULT 'candidate' COMMENT 'candidate/selected/generated/...',
    `created_at`       DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    KEY `idx_status_created` (`status`, `created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='聚合去重后的候选选题';

-- 文章 article
CREATE TABLE IF NOT EXISTS `article` (
    `id`            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `hot_topic_id`  BIGINT UNSIGNED NOT NULL COMMENT '来源选题id',
    `title`         JSON            NULL COMMENT '候选标题集(≥3个)',
    `content_md`    MEDIUMTEXT      NULL COMMENT 'Markdown正文',
    `content_html`  MEDIUMTEXT      NULL COMMENT '公众号排版HTML',
    `cover_text`    VARCHAR(512)    NULL COMMENT '封面文案建议',
    `quality_score` DECIMAL(5,2)    NULL COMMENT '质量评分',
    `gate_status`   VARCHAR(32)     NOT NULL DEFAULT 'pending' COMMENT 'pending/passed/blocked',
    `version`       INT             NOT NULL DEFAULT 1 COMMENT '版本号',
    `created_at`    DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    KEY `idx_hot_topic` (`hot_topic_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='AI生成的文章草稿及版本';

-- 发布记录 publish_record
CREATE TABLE IF NOT EXISTS `publish_record` (
    `id`           BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `article_id`   BIGINT UNSIGNED NOT NULL,
    `publish_type` VARCHAR(16)     NOT NULL COMMENT 'draft草稿/group群发',
    `scheduled_at` DATETIME        NULL,
    `published_at` DATETIME        NULL,
    `msg_id`       VARCHAR(64)     NULL COMMENT '群发返回msg_id',
    `result`       VARCHAR(16)     NULL COMMENT 'success/failed',
    `error_detail` TEXT            NULL,
    PRIMARY KEY (`id`),
    KEY `idx_article` (`article_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='公众号发布动作记录';

-- 平台配置 platform_config
CREATE TABLE IF NOT EXISTS `platform_config` (
    `id`         BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `platform`   VARCHAR(20)     NOT NULL,
    `enabled`    TINYINT(1)      NOT NULL DEFAULT 1,
    `schedule`   VARCHAR(64)     NULL COMMENT '采集频率cron配置',
    `credential` VARBINARY(1024) NULL COMMENT '凭证(加密存储)',
    `extra`      JSON            NULL,
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_platform` (`platform`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='各平台采集与凭证配置';

-- 生成模板 prompt_template
CREATE TABLE IF NOT EXISTS `prompt_template` (
    `id`      BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `name`    VARCHAR(64)     NOT NULL,
    `type`    VARCHAR(32)     NOT NULL COMMENT 'style/column/score',
    `content` TEXT            NOT NULL,
    `version` INT             NOT NULL DEFAULT 1,
    `enabled` TINYINT(1)      NOT NULL DEFAULT 1,
    PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='文风/栏目/评分prompt模板';

-- 任务运行 task_run
CREATE TABLE IF NOT EXISTS `task_run` (
    `id`            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `stage`         VARCHAR(32)     NOT NULL COMMENT 'collect/analyze/generate/gate/publish',
    `trace_id`      VARCHAR(64)     NOT NULL,
    `started_at`    DATETIME        NULL,
    `finished_at`   DATETIME        NULL,
    `status`        VARCHAR(16)     NOT NULL DEFAULT 'running' COMMENT 'running/success/failed',
    `input_summary` TEXT            NULL,
    `output_summary` TEXT           NULL,
    `error`         TEXT            NULL,
    PRIMARY KEY (`id`),
    KEY `idx_trace` (`trace_id`),
    KEY `idx_stage_started` (`stage`, `started_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='管线各阶段执行记录';

-- 敏感词库 sensitive_word
CREATE TABLE IF NOT EXISTS `sensitive_word` (
    `id`      BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `word`    VARCHAR(255)    NOT NULL,
    `level`   VARCHAR(16)     NOT NULL DEFAULT 'warning' COMMENT 'warning/block',
    `enabled` TINYINT(1)      NOT NULL DEFAULT 1,
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_word` (`word`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='敏感拦截词库';

-- 公众号定位画像 account_profile
CREATE TABLE IF NOT EXISTS `account_profile` (
    `id`                 BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `mission`            TEXT            NULL COMMENT '一句话定位(描述式)',
    `audience`           TEXT            NULL COMMENT '受众描述',
    `domain_weights`     JSON            NULL COMMENT '领域白名单与权重',
    `include_keywords`   JSON            NULL COMMENT '正向关键词',
    `exclude_keywords`   JSON            NULL COMMENT '排除关键词',
    `match_weights`      JSON            NULL COMMENT '三因子权重(领域/关键词/受众)',
    `min_match_score`    DECIMAL(5,2)    NOT NULL DEFAULT 60.00 COMMENT '匹配阈值',
    `version`            INT             NOT NULL DEFAULT 1 COMMENT '版本(支持回滚)',
    `enabled`            TINYINT(1)      NOT NULL DEFAULT 1,
    `created_at`         DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='公众号定位画像';

-- 主题分类体系 topic_taxonomy
CREATE TABLE IF NOT EXISTS `topic_taxonomy` (
    `id`            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `domain`        VARCHAR(64)     NOT NULL COMMENT '一级主题域',
    `keywords`      JSON            NULL COMMENT '领域词库',
    `platform_tags` JSON            NULL COMMENT '平台标签→域映射',
    `updated_at`    DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_domain` (`domain`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='一级主题域/词库/平台标签映射规则';

-- 过滤留痕 filter_log
CREATE TABLE IF NOT EXISTS `filter_log` (
    `id`             BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `source_item_id` BIGINT UNSIGNED NOT NULL,
    `filter_type`    VARCHAR(16)     NOT NULL COMMENT 'hard硬过滤/soft软过滤',
    `domain`         VARCHAR(64)     NULL,
    `reason`         TEXT            NULL COMMENT '淘汰原因',
    `match_score`    DECIMAL(5,2)    NULL,
    `created_at`     DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    KEY `idx_source_item` (`source_item_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='被硬/软过滤素材的淘汰记录';
