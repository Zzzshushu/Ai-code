-- ============================================================
-- HotPress 素材表 source_item
-- 依据：需求文档 5.1 + 字段对齐文档 2026-09-09-source-item-field-mapping.md
-- 引擎：MySQL 8.0，UTF8MB4
-- ============================================================

CREATE TABLE IF NOT EXISTS `source_item` (
    `id`            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
    `platform`      VARCHAR(20)     NOT NULL COMMENT '平台标识: github/v2ex/bilibili/zhihu',
    `origin_id`     VARCHAR(64)     NOT NULL COMMENT '平台原始ID(统一转字符串): GitHub/V2EX/知乎数字id或B站bvid',
    `title`         VARCHAR(512)    NOT NULL COMMENT '标题',
    `url`           VARCHAR(1024)   NOT NULL COMMENT '原始链接(生成阶段溯源引用)',
    `author`        VARCHAR(255)    NULL     COMMENT '作者: owner.login/member.username/owner.name/匿名可为空',
    `heat_metrics`  JSON            NOT NULL COMMENT '平台原始热度指标(结构随平台不同,见对齐文档2.1~2.4)',
    `summary`       TEXT            NULL     COMMENT '摘要/简介/描述',
    `topic_tags`    JSON            NULL     COMMENT '平台标签(语言/节点/分区/话题),知乎存bound_topic_ids',
    `domain`        VARCHAR(64)     NULL     COMMENT '一级主题域(AI大模型/后端开发/开源/娱乐...),分析阶段回填',
    `confidence`    DECIMAL(5,2)    NULL     COMMENT '主题分类置信度(0~1),分析阶段回填',
    `match_score`   DECIMAL(5,2)    NULL     COMMENT '定位匹配分(0~100),分析阶段回填',
    `match_detail`  JSON            NULL     COMMENT '三因子得分与淘汰原因,分析阶段回填',
    `collection_date` DATE          NOT NULL DEFAULT (CURRENT_DATE) COMMENT '本地采集日期，用于每日素材分区',
    `collected_at`  DATETIME        NOT NULL COMMENT '采集时间',
    `created_at`    DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '入库时间',
    `updated_at`    DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_platform_origin_date` (`platform`, `origin_id`, `collection_date`),
    KEY `idx_collection_date` (`collection_date`),
    KEY `idx_collected_at` (`collected_at`),
    KEY `idx_domain` (`domain`),
    KEY `idx_match_score` (`match_score`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='各平台采集的原始热点条目(素材表)';
