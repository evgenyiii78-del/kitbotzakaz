import unittest
from mcp_format import render

class ReportTests(unittest.TestCase):
    def test_stock(self):
        output = "".join(render({"structuredContent":{"products":[{"name":"Cake","stock":2}]}}, "find_low_stock_products"))
        self.assertIn("Остаток: 2", output)
        self.assertIn("Cake", output)

    def test_escape(self):
        output = "".join(render({"structuredContent":{"name":"<script>&"}}, "audit_product_catalog"))
        self.assertIn("&lt;script&gt;&amp;", output)

    def test_text_fallback(self):
        output = "".join(render({"content":[{"type":"text","text":"plain"}]}, "audit_product_catalog"))
        self.assertIn("plain", output)

    def test_truncation(self):
        output = list(render({"structuredContent":{"name":"x"*20000}}, "audit_product_catalog"))
        self.assertEqual(len(output),21)
        self.assertIn("сокращён",output[-1])
