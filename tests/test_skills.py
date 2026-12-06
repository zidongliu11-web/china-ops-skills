import base64
import csv
import hashlib
import hmac
import io
import json
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
EINVOICE_SCRIPT = REPO_ROOT / "cn-einvoice-skill" / "scripts" / "parse_einvoice.py"
WEBHOOK_SCRIPT = REPO_ROOT / "feishu-dingtalk-webhook-skill" / "scripts" / "send_webhook.py"

sys.path.insert(0, str(EINVOICE_SCRIPT.parent))
sys.path.insert(0, str(WEBHOOK_SCRIPT.parent))

import parse_einvoice  # noqa: E402
import send_webhook  # noqa: E402


SAMPLE_SHUDIAN_XML = """<?xml version="1.0" encoding="UTF-8"?>
<EInvoice>
  <Header>
    <EIid>26312000000123456789</EIid>
    <EInvoiceData>
      <BasicInformation>
        <InvoiceType>电子发票（普通发票）</InvoiceType>
        <IssueTime>2026-11-28 14:22:00</IssueTime>
      </BasicInformation>
      <SellerInformation>
        <SellerName>上海云舟酒店管理有限公司</SellerName>
        <SellerIdNum>91310115MA1K998877</SellerIdNum>
      </SellerInformation>
      <BuyerInformation>
        <BuyerName>杭州极简科技有限公司</BuyerName>
        <BuyerIdNum>91330108MA2G112233</BuyerIdNum>
      </BuyerInformation>
      <TotalInformation>
        <TotalAmWithoutTax>500.00</TotalAmWithoutTax>
        <TotalTaxAm>30.00</TotalTaxAm>
        <TotalTax-includedAmount>530.00</TotalTax-includedAmount>
      </TotalInformation>
    </EInvoiceData>
  </Header>
  <IssuItemInformation>
    <ItemName>*住宿服务*房费</ItemName>
  </IssuItemInformation>
</EInvoice>
"""

SAMPLE_SPECIAL_XML = """<?xml version="1.0" encoding="UTF-8"?>
<EInvoice>
  <InvoiceNo>26312000000999888777</InvoiceNo>
  <InvoiceType>电子发票（增值税专用发票）</InvoiceType>
  <IssueDate>2026年12月01日</IssueDate>
  <BuyerName><![CDATA[杭州极简科技有限公司]]></BuyerName>
  <BuyerIdNum>91330108MA2G112233</BuyerIdNum>
  <SellerName>阿里云计算有限公司</SellerName>
  <SellerIdNum>91330106673959654P</SellerIdNum>
  <TotalAmWithoutTax>1000.00</TotalAmWithoutTax>
  <TotalTaxAm>60.00</TotalTaxAm>
  <ItemName>*信息技术服务*云服务器包月</ItemName>
</EInvoice>
"""

SAMPLE_RAILWAY_TEXT = """电子发票（铁路电子客票）
发票号码：26991000000555666111
开票日期：2026年12月03日
购买方名称：杭州极简科技有限公司
统一社会信用代码：91330108MA2G112233
杭州东站 → 上海虹桥站
票价：￥73.00
"""


class TestCnEinvoiceSkill(unittest.TestCase):
    def test_parse_shudian_xml_and_classify(self):
        inv = parse_einvoice.parse_tax_xml(SAMPLE_SHUDIAN_XML, "hotel.xml")
        self.assertEqual(inv["invoice_no"], "26312000000123456789")
        self.assertEqual(inv["date"], "2026-11-28")
        self.assertEqual(inv["buyer"], "杭州极简科技有限公司")
        self.assertEqual(inv["seller"], "上海云舟酒店管理有限公司")
        self.assertEqual(inv["amount_ex_tax"], 500.00)
        self.assertEqual(inv["tax_amount"], 30.00)
        self.assertEqual(inv["total_amount"], 530.00)
        self.assertEqual(inv["invoice_type"], "数电普通发票")
        self.assertEqual(inv["category"], "酒店住宿")
        self.assertEqual(inv["confidence"], "verified")

    def test_parse_xml_missing_total_reconciles_from_tax_and_ex_tax(self):
        inv = parse_einvoice.parse_tax_xml(SAMPLE_SPECIAL_XML, "cloud.xml")
        self.assertEqual(inv["invoice_type"], "数电专用发票")
        self.assertEqual(inv["date"], "2026-12-01")
        self.assertEqual(inv["total_amount"], 1060.00)
        self.assertEqual(inv["category"], "技术服务")
        self.assertEqual(inv["confidence"], "verified")

    def test_parse_ofd_with_embedded_original_invoice_xml(self):
        with tempfile.TemporaryDirectory() as tmp:
            ofd_path = Path(tmp) / "trip.ofd"
            with zipfile.ZipFile(ofd_path, "w") as zf:
                zf.writestr("OFD.xml", "<OFD/>")
                zf.writestr("Doc_0/Attachs/original_invoice.xml", SAMPLE_SHUDIAN_XML)
            inv = parse_einvoice.parse_ofd_file(ofd_path)
            self.assertEqual(inv["invoice_no"], "26312000000123456789")
            self.assertEqual(inv["total_amount"], 530.00)
            self.assertEqual(inv["file_name"], "trip.ofd")

    def test_parse_ofd_fallback_textcode_nodes(self):
        content_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <ofd:Page xmlns:ofd="http://www.ofdspec.org/2016">
          <ofd:Content>
            <ofd:Layer>
              <ofd:TextObject>
                <ofd:TextCode>电子发票（普通发票）</ofd:TextCode>
                <ofd:TextCode>发票号码：26312000000777888999</ofd:TextCode>
                <ofd:TextCode>开票日期：2026年12月04日</ofd:TextCode>
                <ofd:TextCode>名称：杭州极简科技有限公司</ofd:TextCode>
                <ofd:TextCode>名称：北京滴滴出行科技有限公司</ofd:TextCode>
                <ofd:TextCode>*运输服务*网约车费</ofd:TextCode>
                <ofd:TextCode>价税合计（小写）￥48.50</ofd:TextCode>
              </ofd:TextObject>
            </ofd:Layer>
          </ofd:Content>
        </ofd:Page>
        """
        with tempfile.TemporaryDirectory() as tmp:
            ofd_path = Path(tmp) / "didi.ofd"
            with zipfile.ZipFile(ofd_path, "w") as zf:
                zf.writestr("Doc_0/Pages/Page_0/Content.xml", content_xml)
            inv = parse_einvoice.parse_ofd_file(ofd_path)
            self.assertEqual(inv["invoice_no"], "26312000000777888999")
            self.assertEqual(inv["date"], "2026-12-04")
            self.assertEqual(inv["seller"], "北京滴滴出行科技有限公司")
            self.assertEqual(inv["total_amount"], 48.50)
            self.assertEqual(inv["category"], "交通出行")

    def test_parse_railway_text_and_duplicate_detection(self):
        inv1 = parse_einvoice.parse_tax_xml(SAMPLE_SHUDIAN_XML, "a.xml")
        inv2 = parse_einvoice.parse_tax_xml(SAMPLE_SHUDIAN_XML, "a_copy.xml")
        inv3 = parse_einvoice.parse_invoice_text(SAMPLE_RAILWAY_TEXT, "rail.txt")

        self.assertEqual(inv3["invoice_type"], "铁路电子客票")
        self.assertEqual(inv3["category"], "交通出行")
        self.assertEqual(inv3["total_amount"], 73.00)

        annotated = parse_einvoice.annotate_duplicates([inv1, inv2, inv3])
        self.assertEqual([r["status"] for r in annotated], ["valid", "duplicate", "valid"])
        self.assertEqual(annotated[1]["duplicate_of"], 1)

        summary = parse_einvoice.summarize_invoices(annotated)
        self.assertEqual(summary["total_files"], 3)
        self.assertEqual(summary["valid_count"], 2)
        self.assertEqual(summary["duplicate_count"], 1)
        self.assertEqual(summary["total_amount_sum"], 603.00)

    def test_duplicate_fallback_signature_without_invoice_no(self):
        r1 = {
            "file_name": "1.txt",
            "date": "2026-12-05",
            "seller": "测试餐饮店",
            "total_amount": 120.00,
            "invoice_no": "",
            "confidence": "review",
        }
        r2 = dict(r1, file_name="2.txt")
        annotated = parse_einvoice.annotate_duplicates([r1, r2])
        self.assertFalse(annotated[0]["is_duplicate"])
        self.assertTrue(annotated[1]["is_duplicate"])
        self.assertEqual(annotated[1]["status"], "duplicate")

    def test_cli_json_and_csv_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "01.xml").write_text(SAMPLE_SHUDIAN_XML, encoding="utf-8")
            (root / "02_dup.xml").write_text(SAMPLE_SHUDIAN_XML, encoding="utf-8")
            (root / "03_rail.txt").write_text(SAMPLE_RAILWAY_TEXT, encoding="utf-8")

            res_json = subprocess.run(
                [sys.executable, str(EINVOICE_SCRIPT), str(root), "--format", "json"],
                check=True,
                capture_output=True,
                text=True,
            )
            data = json.loads(res_json.stdout)
            self.assertEqual(data["summary"]["total_files"], 3)
            self.assertEqual(data["summary"]["duplicate_count"], 1)
            self.assertEqual(data["summary"]["total_amount_sum"], 603.00)

            csv_out = root / "out.csv"
            subprocess.run(
                [sys.executable, str(EINVOICE_SCRIPT), str(root), "--format", "csv", "-o", str(csv_out)],
                check=True,
                capture_output=True,
                text=True,
            )
            rows = list(csv.DictReader(io.StringIO(csv_out.read_text(encoding="utf-8"))))
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[1]["status"], "duplicate")

    def test_corrupted_non_zip_ofd_standalone_and_batch_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            corrupt_ofd = root / "03_corrupt.ofd"
            corrupt_ofd.write_text("This is plain text, not a valid OFD ZIP archive.", encoding="utf-8")

            # Standalone parse_ofd_file should return a review record with warning instead of raising
            standalone = parse_einvoice.parse_ofd_file(corrupt_ofd)
            self.assertEqual(standalone["file_name"], "03_corrupt.ofd")
            self.assertEqual(standalone["confidence"], "review")
            self.assertEqual(standalone["status"], "review")
            self.assertEqual(standalone["total_amount"], 0.0)
            self.assertIn("BadZipFile", standalone["warning"])

            # Missing OFD file (OSError) should also return a review record cleanly
            missing = parse_einvoice.parse_ofd_file(root / "missing.ofd")
            self.assertEqual(missing["confidence"], "review")
            self.assertEqual(missing["status"], "review")
            self.assertTrue(missing["warning"])

            # Batch directory scan alongside valid XML and valid OFD should not abort
            (root / "01_valid.xml").write_text(SAMPLE_SHUDIAN_XML, encoding="utf-8")
            valid_ofd = root / "02_valid.ofd"
            with zipfile.ZipFile(valid_ofd, "w") as zf:
                zf.writestr("OFD.xml", "<OFD/>")
                zf.writestr("Doc_0/Attachs/original_invoice.xml", SAMPLE_SPECIAL_XML)

            res_json = subprocess.run(
                [sys.executable, str(EINVOICE_SCRIPT), str(root), "--format", "json"],
                check=True,
                capture_output=True,
                text=True,
            )
            data = json.loads(res_json.stdout)
            self.assertEqual(data["summary"]["total_files"], 3)
            self.assertEqual(data["summary"]["valid_count"], 2)
            self.assertEqual(data["summary"]["review_count"], 1)
            self.assertEqual(data["summary"]["total_amount_sum"], 1590.00)

            by_name = {row["file_name"]: row for row in data["invoices"]}
            self.assertEqual(by_name["01_valid.xml"]["status"], "valid")
            self.assertEqual(by_name["02_valid.ofd"]["status"], "valid")
            self.assertEqual(by_name["03_corrupt.ofd"]["status"], "review")
            self.assertIn("BadZipFile", by_name["03_corrupt.ofd"]["warning"])

            res_csv = subprocess.run(
                [sys.executable, str(EINVOICE_SCRIPT), str(root), "--format", "csv"],
                check=True,
                capture_output=True,
                text=True,
            )
            rows = list(csv.DictReader(io.StringIO(res_csv.stdout)))
            self.assertEqual(len(rows), 3)
            csv_by_name = {row["file_name"]: row for row in rows}
            self.assertEqual(csv_by_name["03_corrupt.ofd"]["status"], "review")


class TestFeishuDingtalkWebhookSkill(unittest.TestCase):
    def test_feishu_hmac_signature_and_card_payload(self):
        ts = 1733443200
        secret = "feishu-test-secret"
        expected_sig = base64.b64encode(
            hmac.new(f"{ts}\n{secret}".encode("utf-8"), digestmod=hashlib.sha256).digest()
        ).decode("utf-8")

        prepared = send_webhook.prepare_request(
            platform="feishu",
            webhook_url="https://open.feishu.cn/open-apis/bot/v2/hook/abc",
            msg_type="card",
            title="报销汇总通知",
            body="已完成解析",
            secret=secret,
            timestamp=ts,
            fields=[("有效金额", "¥603.00"), ("重复发票", "1 张")],
            button_text="打开票汇 Pro",
            button_url="https://zidliu11-ops.github.io/piaohui/",
            dry_run=True,
        )
        self.assertTrue(prepared["signed"])
        self.assertEqual(prepared["payload"]["msg_type"], "interactive")
        self.assertEqual(prepared["payload"]["timestamp"], str(ts))
        self.assertEqual(prepared["payload"]["sign"], expected_sig)
        self.assertEqual(prepared["payload"]["card"]["header"]["title"]["content"], "报销汇总通知")
        self.assertEqual(len(prepared["payload"]["card"]["elements"]), 3)

    def test_dingtalk_hmac_signature_and_markdown(self):
        ts_ms = 1733443200123
        secret = "SEC_dingtalk_demo"
        expected_raw = base64.b64encode(
            hmac.new(secret.encode("utf-8"), f"{ts_ms}\n{secret}".encode("utf-8"), digestmod=hashlib.sha256).digest()
        ).decode("utf-8")
        expected_quoted = urllib.parse.quote_plus(expected_raw)

        prepared = send_webhook.prepare_request(
            platform="dingtalk",
            webhook_url="https://oapi.dingtalk.com/robot/send?access_token=tok123",
            msg_type="markdown",
            title="物流告警",
            body="运单滞留",
            secret=secret,
            timestamp=ts_ms,
            fields=[("运单号", "YT001")],
            at_all=True,
            dry_run=True,
        )
        self.assertTrue(prepared["signed"])
        self.assertIn(f"timestamp={ts_ms}", prepared["url"])
        self.assertIn(f"sign={expected_quoted}", prepared["url"])
        self.assertIn("access_token=tok123", prepared["url"])
        self.assertEqual(prepared["payload"]["msgtype"], "markdown")
        self.assertTrue(prepared["payload"]["at"]["isAtAll"])

    def test_wecom_template_card_and_cli_dry_run(self):
        res = subprocess.run(
            [
                sys.executable,
                str(WEBHOOK_SCRIPT),
                "--platform",
                "wecom",
                "--webhook-url",
                "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=demo",
                "--msg-type",
                "card",
                "--title",
                "企微卡片测试",
                "--body",
                "所有单元检查通过",
                "--field",
                "环境=生产",
                "--button-text",
                "访问主页",
                "--button-url",
                "https://zidliu11-ops.github.io/",
                "--dry-run",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        out = json.loads(res.stdout)
        self.assertTrue(out["dry_run"])
        self.assertEqual(out["payload"]["msgtype"], "template_card")
        self.assertEqual(out["payload"]["template_card"]["horizontal_content_list"][0]["keyname"], "环境")

    def test_non_https_rejected_in_live_mode(self):
        with self.assertRaises(ValueError):
            send_webhook.prepare_request(
                platform="feishu",
                webhook_url="http://localhost:9000/hook",
                msg_type="text",
                title="test",
                body="hello",
                dry_run=False,
            )


if __name__ == "__main__":
    unittest.main()
