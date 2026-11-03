import unittest
import json
from unittest.mock import Mock, patch

from hotpress.wechat import (
    _default_cover_png,
    _format_api_error,
    _truncate_utf8,
    add_draft,
    delete_draft,
)


class WechatErrorTest(unittest.TestCase):
    def test_ip_whitelist_error_is_actionable(self):
        message = _format_api_error("获取微信 access_token", {
            "errcode": 40164,
            "errmsg": "invalid ip 175.0.192.189 ipv6 ::ffff:175.0.192.189, not in whitelist",
        })
        self.assertIn("175.0.192.189", message)
        self.assertIn("IP 白名单", message)
        self.assertIn("基本配置", message)

    def test_default_cover_is_a_png(self):
        content = _default_cover_png(32, 20)
        self.assertTrue(content.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertGreater(len(content), 100)

    def test_draft_includes_cover_media_id(self):
        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {"media_id": "draft-id"}
        with (
            patch("hotpress.wechat._get_access_token", return_value="token"),
            patch("hotpress.wechat._get_thumb_media_id", return_value="cover-id"),
            patch("hotpress.wechat.requests.post", return_value=response) as post,
        ):
            result = add_draft("测试文章", "<p>正文</p>")

        self.assertTrue(result["ok"])
        payload = json.loads(post.call_args.kwargs["data"].decode("utf-8"))
        self.assertNotIn(b"\\u", post.call_args.kwargs["data"])
        self.assertEqual(payload["articles"][0]["thumb_media_id"], "cover-id")

    def test_invalid_cover_is_reuploaded_once(self):
        first = Mock()
        first.raise_for_status.return_value = None
        first.json.return_value = {"errcode": 40007, "errmsg": "invalid media_id"}
        second = Mock()
        second.raise_for_status.return_value = None
        second.json.return_value = {"media_id": "new-draft-id"}
        with (
            patch("hotpress.wechat._get_access_token", return_value="token"),
            patch(
                "hotpress.wechat._get_thumb_media_id",
                side_effect=["old-cover", "new-cover"],
            ),
            patch("hotpress.wechat.requests.post", side_effect=[first, second]) as post,
        ):
            result = add_draft("测试文章", "<p>正文</p>")

        self.assertTrue(result["ok"])
        payloads = [
            json.loads(call.kwargs["data"].decode("utf-8"))
            for call in post.call_args_list
        ]
        self.assertEqual(payloads[0]["articles"][0]["thumb_media_id"], "old-cover")
        self.assertEqual(payloads[1]["articles"][0]["thumb_media_id"], "new-cover")

    def test_title_is_truncated_by_utf8_bytes(self):
        title = "中文标题" * 30
        truncated = _truncate_utf8(title, 64)
        self.assertLessEqual(len(truncated.encode("utf-8")), 64)

        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {"media_id": "draft-id"}
        with (
            patch("hotpress.wechat._get_access_token", return_value="token"),
            patch("hotpress.wechat._get_thumb_media_id", return_value="cover-id"),
            patch("hotpress.wechat.requests.post", return_value=response) as post,
        ):
            add_draft(title, "<p>正文</p>")
        payload = json.loads(post.call_args.kwargs["data"].decode("utf-8"))
        sent_title = payload["articles"][0]["title"]
        self.assertLessEqual(len(sent_title.encode("utf-8")), 64)

    def test_delete_draft(self):
        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {"errcode": 0, "errmsg": "ok"}
        with (
            patch("hotpress.wechat._get_access_token", return_value="token"),
            patch("hotpress.wechat.requests.post", return_value=response) as post,
        ):
            result = delete_draft("old-draft")

        self.assertTrue(result["ok"])
        body = json.loads(post.call_args.kwargs["data"].decode("utf-8"))
        self.assertEqual(body["media_id"], "old-draft")


if __name__ == "__main__":
    unittest.main()
