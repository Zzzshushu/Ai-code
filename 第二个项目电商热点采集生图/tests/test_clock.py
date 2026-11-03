# -*- coding: utf-8 -*-
"""时间口径：库里存 UTC、给人看用本地，两个方向的换算要稳且可复现。

来龙去脉见 hotshot/clock.py 与 hotshot/db.py 的 LOCAL_TIME_COLUMNS：
2026-10-13 之前代码写入的时间列存本地时间，而 `server_default=func.now()` 的列
存 UTC，同一个事件在两个表里能差 8 小时。
"""
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from hotshot import clock


class ClockConversionTest(unittest.TestCase):

    def test_utcnow_is_utc(self):
        expected = datetime.now(timezone.utc).replace(tzinfo=None)
        self.assertLess(abs((clock.utcnow() - expected).total_seconds()), 5)

    def test_offset_is_whole_seconds(self):
        """偏移取整到秒：两次独立取值带来的微秒抖动不能渗进换算。"""
        value = clock.offset()
        self.assertEqual(value, timedelta(seconds=round(value.total_seconds())))
        self.assertEqual(value.total_seconds() % 60, 0)

    def test_offset_is_local_minus_utc(self):
        """now() 与 utcnow() 是两次独立取值，中间夹着几微秒抖动，所以只比到「秒」这一级。"""
        self.assertLess(abs((clock.now() - clock.utcnow()) - clock.offset()),
                        timedelta(seconds=1))

    def test_round_trip(self):
        value = datetime(2026, 1, 1, 10, 0)
        self.assertEqual(clock.to_utc(clock.to_local(value)), value)

    def test_none_passes_through(self):
        self.assertIsNone(clock.to_local(None))
        self.assertIsNone(clock.to_utc(None))
        self.assertIsNone(clock.local_iso(None))


class ClockOffsetTest(unittest.TestCase):
    """把偏移钉成 +8h，结果就不随跑测试的机器时区变。"""

    OFFSET = timedelta(hours=8)

    def setUp(self):
        patcher = mock.patch.object(clock, "offset", return_value=self.OFFSET)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_to_local_shifts_forward(self):
        self.assertEqual(clock.to_local(datetime(2026, 1, 1, 2, 0)),
                         datetime(2026, 1, 1, 10, 0))

    def test_to_utc_shifts_back(self):
        self.assertEqual(clock.to_utc(datetime(2026, 1, 1, 10, 0)),
                         datetime(2026, 1, 1, 2, 0))

    def test_local_iso_default_format(self):
        self.assertEqual(clock.local_iso(datetime(2026, 1, 1, 2, 0)), "2026-01-01 10:00:00")

    def test_local_iso_respects_sep_and_timespec(self):
        self.assertEqual(clock.local_iso(datetime(2026, 1, 1, 2, 0),
                                         sep="T", timespec="minutes"),
                         "2026-01-01T10:00")


if __name__ == "__main__":
    unittest.main()
