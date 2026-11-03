# -*- coding: utf-8 -*-
"""业务时区（hotshot/config.py）：云主机默认 UTC，进程时区必须能被显式指定。

守的是两件事：.env 里的 TZ / HOTSHOT_TZ 会落到进程时区；
未指定时区（UTC）时给出可执行的部署提示，而不是静默按 UTC 结算。
"""
import os
import time
import unittest

from hotshot import config


class TimezoneHintTest(unittest.TestCase):
    def test_utc_gets_hint(self):
        hint = config.timezone_hint(0.0)
        self.assertIsNotNone(hint)
        self.assertIn("TZ=Asia/Shanghai", hint)

    def test_non_utc_is_silent(self):
        for hours in (8.0, -5.0, 5.5):
            self.assertIsNone(config.timezone_hint(hours), msg=f"UTC{hours:+g}")


class ApplyTimezoneTest(unittest.TestCase):
    def _restore(self, saved_tz, saved_hotshot_tz):
        if saved_hotshot_tz is None:
            os.environ.pop("HOTSHOT_TZ", None)
        else:
            os.environ["HOTSHOT_TZ"] = saved_hotshot_tz
        if saved_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = saved_tz
        if hasattr(time, "tzset"):      # Linux 上把进程时区也一起复原
            time.tzset()

    def test_apply_from_env(self):
        saved_tz = os.environ.get("TZ")
        saved_hotshot_tz = os.environ.get("HOTSHOT_TZ")
        os.environ["HOTSHOT_TZ"] = "Asia/Shanghai"
        try:
            self.assertEqual("Asia/Shanghai", config.apply_timezone())
            if hasattr(time, "tzset"):      # Windows 无 tzset，TZ 不参与进程时区
                self.assertEqual("Asia/Shanghai", os.environ.get("TZ"))
        finally:
            self._restore(saved_tz, saved_hotshot_tz)

    def test_no_zone_is_noop(self):
        saved_tz = os.environ.get("TZ")
        saved_hotshot_tz = os.environ.get("HOTSHOT_TZ")
        os.environ.pop("TZ", None)
        os.environ.pop("HOTSHOT_TZ", None)
        try:
            self.assertEqual("", config.apply_timezone())
        finally:
            self._restore(saved_tz, saved_hotshot_tz)


if __name__ == "__main__":
    unittest.main()
