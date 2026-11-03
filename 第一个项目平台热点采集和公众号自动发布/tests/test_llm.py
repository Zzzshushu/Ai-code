import unittest

from hotpress.llm import audience_fit, markdown_to_html, markdown_to_wechat_html


class MarkdownConversionTest(unittest.TestCase):
    def test_inline_markers_are_converted(self):
        result = markdown_to_html(
            "# 标题\n\n这是 **重点**，这是 *强调*，这是 `代码`。\n\n"
            "- 第一项\n- 第二项\n\n---"
        )
        self.assertIn("<strong>重点</strong>", result)
        self.assertIn("<em>强调</em>", result)
        self.assertIn("<code>代码</code>", result)
        self.assertIn("<ul>", result)
        self.assertIn("<hr>", result)
        self.assertNotIn("**", result)

    def test_code_block_preserves_content_without_markdown_paragraphs(self):
        result = markdown_to_html("```python\nprint('hello')\n```")
        self.assertIn("<pre><code>", result)
        self.assertIn("print(&#x27;hello&#x27;)", result)
        self.assertNotIn("<p>", result)

    def test_wechat_html_uses_safe_tags(self):
        result = markdown_to_wechat_html(
            "# 文章标题\n\n## 小标题\n\n- 项目一\n\n> 引用内容\n\n---",
            omit_title="文章标题",
        )
        self.assertNotIn("<h1", result)
        self.assertNotIn("<h2", result)
        self.assertNotIn("<ul", result)
        self.assertNotIn("<li", result)
        self.assertNotIn("<blockquote", result)
        self.assertIn("<strong>小标题</strong>", result)
        self.assertIn("• 项目一", result)
        self.assertIn("margin:0 0 22px", result)
        self.assertIn("line-height:1.9", result)
        self.assertIn("margin:30px 0 16px", result)

    def test_audience_fit_uses_local_rule(self):
        profile = {
            "mission": "技术内容",
            "audience": "工程师",
            "include_keywords": ["大模型", "架构"],
        }
        score = audience_fit(profile, {
            "title": "大模型模型架构新进展",
            "summary": "介绍最新架构设计",
        })
        self.assertEqual(score, 1.0)

        low = audience_fit(profile, {
            "title": "娱乐八卦",
            "summary": "明星动态",
        })
        self.assertEqual(low, 0.6)


if __name__ == "__main__":
    unittest.main()
