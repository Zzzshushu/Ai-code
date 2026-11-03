import base64
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from hotpress import imagegen
from hotpress.wechat import _default_cover_png


class ImageGenerationTest(unittest.TestCase):
    def test_generate_cover_and_cache(self):
        source = _default_cover_png(64, 64)
        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {
            "data": [{"b64_json": base64.b64encode(source).decode("ascii")}]
        }

        with tempfile.TemporaryDirectory() as directory:
            with (
                patch.object(imagegen.settings, "image_output_dir", directory),
                patch.object(imagegen.settings, "image_api_key", "test-key"),
                patch("hotpress.imagegen.requests.post", return_value=response) as post,
            ):
                first = imagegen.generate_cover("测试标题")
                second = imagegen.generate_cover("测试标题")
                files = os.listdir(directory)
                self.assertIsNotNone(first)
                self.assertEqual(first, second)
                self.assertEqual(post.call_count, 1)
                self.assertEqual(len(files), 1)
                with Image.open(os.path.join(directory, files[0])) as image:
                    self.assertEqual(image.size, (900, 383))


if __name__ == "__main__":
    unittest.main()
