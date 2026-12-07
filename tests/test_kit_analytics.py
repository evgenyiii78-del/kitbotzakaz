import unittest
import json
from datetime import datetime, timedelta
from decimal import Decimal
from kit_analytics import summarize, report, MSK

class AnalyticsTests(unittest.TestCase):
    def test_completed_and_period(self):
        now = datetime(2026,12,7,12,tzinfo=MSK)
        def row(date,status,currency="RUB"):
            return json.dumps({"createdDate":int(date.timestamp()*1000),"products":[{"name":"<Cake>","count":2,"sum":"120.50","currencyCode":currency}]}),status
        rows=[row(now,3),row(now,2),row(now-timedelta(days=1),3),row(now,3,"EUR")]
        count, totals, products, missing = summarize(rows,1,now)
        self.assertEqual(count,2)
        self.assertEqual(totals["RUB"],Decimal("120.50"))
        self.assertEqual(totals["EUR"],Decimal("120.50"))
        self.assertEqual(products["<Cake>"],4)
        self.assertEqual(missing,0)
        self.assertIn("&lt;Cake&gt;",report(rows,1,now))
    def test_missing_amount(self):
        now=datetime(2026,12,7,12,tzinfo=MSK)
        raw=json.dumps({"createdDate":int(now.timestamp()),"products":[{"name":"Cake"}]})
        self.assertEqual(summarize([(raw,3)],1,now)[3],1)
