-- 将素材唯一键升级为“平台 + 原始 ID + 采集日期”，保留每日快照。
ALTER TABLE `source_item`
    ADD COLUMN `collection_date` DATE NULL COMMENT '本地采集日期，用于每日素材分区' AFTER `match_detail`;

UPDATE `source_item`
SET `collection_date` = DATE(`collected_at`)
WHERE `collection_date` IS NULL;

ALTER TABLE `source_item`
    MODIFY COLUMN `collection_date` DATE NOT NULL COMMENT '本地采集日期，用于每日素材分区';

ALTER TABLE `source_item`
    DROP INDEX `uk_platform_origin`,
    ADD UNIQUE KEY `uk_platform_origin_date` (`platform`, `origin_id`, `collection_date`),
    ADD KEY `idx_collection_date` (`collection_date`);
