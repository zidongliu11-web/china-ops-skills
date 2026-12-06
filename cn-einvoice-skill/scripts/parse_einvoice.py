#!/usr/bin/env python3
"""Pure Python stdlib parser for Chinese e-invoices (XML / OFD / extracted text).

Supports:
- 数电票 EInvoice XML (国家税务总局标准 XML 标签及常见中文标签)
- 电子发票 OFD ZIP 容器（优先读取内部 original_invoice.xml / invoice.xml，回退解析 Page Content.xml 中的 TextCode）
- 发票纯文本字段（数电普票/专票、增值税电子发票、铁路电子客票）
- 发票号码与签名双重去重检测 + 费用自动归类 + CSV / JSON 汇总输出

Zero external dependencies. Zero network calls.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path
from typing import Any

CATEGORIES: list[tuple[str, list[str]]] = [
    ("交通出行", ["运输", "客运", "出行", "滴滴", "打车", "网约车", "铁路", "火车", "高铁", "机票", "航空", "通行费", "etc", "加油", "停车", "地铁", "公交"]),
    ("酒店住宿", ["住宿", "酒店", "宾馆", "旅馆", "民宿", "亚朵", "华住", "汉庭", "全季", "如家", "希尔顿", "万豪", "客房"]),
    ("餐饮招待", ["餐饮", "饮食", "食品", "咖啡", "星巴克", "瑞幸", "餐费", "酒楼", "饭店", "外卖", "茶饮", "美团", "麦当劳", "肯德基"]),
    ("办公采购", ["办公", "文具", "耗材", "打印", "纸品", "京东", "电脑", "配件", "日用品", "设备", "书", "快递", "邮寄", "物流", "顺丰"]),
    ("技术服务", ["技术", "软件", "云", "服务器", "信息", "通信", "电信", "移动", "联通", "宽带", "网络", "咨询", "设计", "ai", "广告", "推广"]),
]

CSV_COLUMNS = [
    "status",
    "is_duplicate",
    "duplicate_of",
    "invoice_type",
    "invoice_no",
    "invoice_code",
    "date",
    "buyer",
    "buyer_tax_id",
    "seller",
    "seller_tax_id",
    "item_name",
    "amount_ex_tax",
    "tax_amount",
    "total_amount",
    "category",
    "confidence",
    "file_name",
]


def normalize_amount(val: Any) -> float:
    """Parse RMB amounts like '¥1,234.50' or '123.45' into rounded float."""
    if val is None or val == "":
        return 0.0
    cleaned = re.sub(r"[¥￥,\s]", "", str(val))
    if not cleaned:
        return 0.0
    try:
        num = float(cleaned)
    except ValueError:
        return 0.0
    return round(num, 2)


def normalize_date(raw: str | None) -> str:
    """Normalize Chinese/ISO date formats into YYYY-MM-DD."""
    if not raw:
        return ""
    m = re.search(r"(20\d{2})\s*[年\-/.]\s*(\d{1,2})\s*[月\-/.]\s*(\d{1,2})", str(raw))
    if not m:
        return ""
    y, mo, d = m.groups()
    return f"{y}-{int(mo):02d}-{int(d):02d}"


def classify_invoice(text: str, seller: str = "", item_name: str = "") -> str:
    """Rule-based deterministic Chinese reimbursement category classifier."""
    haystack = f"{item_name} {seller} {text}".lower()
    for cat_name, keywords in CATEGORIES:
        for kw in keywords:
            if kw in haystack:
                return cat_name
    return "其他费用"


def _strip_ns(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1]
    if ":" in tag:
        return tag.split(":", 1)[1]
    return tag


def _collect_xml_tag_map(xml_text: str) -> dict[str, list[str]]:
    """Parse XML via ElementTree and map lowercased local tag names to non-empty texts."""
    tag_map: dict[str, list[str]] = {}
    try:
        root = ET.fromstring(xml_text.strip())
    except ET.ParseError:
        return tag_map

    for elem in root.iter():
        local = _strip_ns(elem.tag).lower()
        text = (elem.text or "").strip()
        if text:
            tag_map.setdefault(local, []).append(text)
    return tag_map


def _extract_tag(xml_text: str, tag_map: dict[str, list[str]], candidates: list[str]) -> str:
    for tag in candidates:
        vals = tag_map.get(tag.lower())
        if vals:
            for v in vals:
                if v.strip():
                    return v.strip()
    # Regex fallback for malformed/partial XML snippets
    for tag in candidates:
        pattern = re.compile(
            rf"<(?:[a-zA-Z0-9_-]+:)?{re.escape(tag)}(?:\s[^>]*)?>([\s\S]*?)</(?:[a-zA-Z0-9_-]+:)?{re.escape(tag)}>",
            re.IGNORECASE,
        )
        m = pattern.search(xml_text)
        if m and m.group(1):
            cleaned = re.sub(r"<!\[CDATA\[([\s\S]*?)\]\]>", r"\1", m.group(1)).strip()
            if cleaned:
                return cleaned
    return ""


def _extract_all_tags(xml_text: str, tag_map: dict[str, list[str]], candidates: list[str]) -> list[str]:
    results: list[str] = []
    seen: set[str] = set()
    for tag in candidates:
        for v in tag_map.get(tag.lower(), []):
            val = v.strip()
            if val and val not in seen:
                seen.add(val)
                results.append(val)
    if results:
        return results
    for tag in candidates:
        pattern = re.compile(
            rf"<(?:[a-zA-Z0-9_-]+:)?{re.escape(tag)}(?:\s[^>]*)?>([\s\S]*?)</(?:[a-zA-Z0-9_-]+:)?{re.escape(tag)}>",
            re.IGNORECASE,
        )
        for m in pattern.finditer(xml_text):
            cleaned = re.sub(r"<!\[CDATA\[([\s\S]*?)\]\]>", r"\1", m.group(1)).strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                results.append(cleaned)
    return results


def parse_tax_xml(xml_text: str, file_name: str = "invoice.xml") -> dict[str, Any]:
    """Parse Chinese State Taxation Administration e-invoice XML (数电票 / OFD 内部 XML)."""
    tag_map = _collect_xml_tag_map(xml_text)

    invoice_no = _extract_tag(xml_text, tag_map, ["InvoiceNo", "Fphm", "InvoiceNumber", "EIid", "Number"])
    invoice_code = _extract_tag(xml_text, tag_map, ["InvoiceCode", "Fpdm"])
    raw_date = _extract_tag(xml_text, tag_map, ["IssueTime", "Kprq", "IssueDate", "InvoiceDate"])
    date = normalize_date(raw_date)

    buyer = _extract_tag(xml_text, tag_map, ["BuyerName", "Gmfmc", "PurchaserName"])
    buyer_tax_id = _extract_tag(xml_text, tag_map, ["BuyerIdNum", "BuyerTaxID", "PurchaserTaxId", "GmfNsrsbh"])
    seller = _extract_tag(xml_text, tag_map, ["SellerName", "Xsfmc", "SaleName"])
    seller_tax_id = _extract_tag(xml_text, tag_map, ["SellerIdNum", "SellerTaxID", "XsfNsrsbh"])

    items = _extract_all_tags(xml_text, tag_map, ["ItemName", "Spmc", "GoodsName", "TaxClassifiedName"])
    if items:
        item_name = " / ".join(items[:3]) + (f" (+{len(items) - 3})" if len(items) > 3 else "")
    else:
        item_name = Path(file_name).stem or "通用报销项目"

    amount_ex_tax = normalize_amount(
        _extract_tag(xml_text, tag_map, ["TotalAmWithoutTax", "Hjje", "TaxExclusiveTotalAmount", "AmountWithoutTax"])
    )
    tax_amount = normalize_amount(
        _extract_tag(xml_text, tag_map, ["TotalTaxAm", "Hjse", "TaxTotalAmount", "TaxAmount"])
    )
    total_amount = normalize_amount(
        _extract_tag(
            xml_text,
            tag_map,
            ["TotalTax-includedAmount", "TotalTaxIncludedAmount", "Jshj", "TaxInclusiveTotalAmount", "TotalAmount"],
        )
    )

    if total_amount == 0.0 and amount_ex_tax > 0.0:
        total_amount = round(amount_ex_tax + tax_amount, 2)
    elif total_amount > 0.0 and amount_ex_tax == 0.0:
        amount_ex_tax = round(total_amount - tax_amount, 2)
    elif total_amount > 0.0 and amount_ex_tax > 0.0 and tax_amount == 0.0 and total_amount >= amount_ex_tax:
        tax_amount = round(total_amount - amount_ex_tax, 2)

    invoice_type = "数电电子发票 (XML/OFD)"
    if "专用发票" in xml_text:
        invoice_type = "数电专用发票"
    elif "普通发票" in xml_text:
        invoice_type = "数电普通发票"
    elif "铁路电子客票" in xml_text:
        invoice_type = "铁路电子客票"
    elif "航空运输电子客票" in xml_text:
        invoice_type = "航空电子客票"

    category = classify_invoice(xml_text, seller, item_name)
    confidence = "verified" if (invoice_no and date and total_amount > 0.0) else "review"

    return {
        "file_name": file_name,
        "invoice_type": invoice_type,
        "invoice_code": invoice_code,
        "invoice_no": invoice_no,
        "date": date,
        "buyer": buyer,
        "buyer_tax_id": buyer_tax_id,
        "seller": seller or "待核对销售方",
        "seller_tax_id": seller_tax_id,
        "item_name": item_name,
        "amount_ex_tax": amount_ex_tax,
        "tax_amount": tax_amount,
        "total_amount": total_amount,
        "category": category,
        "confidence": confidence,
    }


def parse_invoice_text(full_text: str, file_name: str = "invoice.txt") -> dict[str, Any]:
    """Parse extracted text from Chinese e-invoices (数电票 / 增值税电子发票 / 铁路电子客票)."""
    compact = full_text.replace("\r", "\n")
    flat = re.sub(r"[ \t]+", " ", compact)

    invoice_type = "电子发票"
    if re.search(r"电子发票\s*[（(]普通发票[)）]", flat):
        invoice_type = "数电普通发票"
    elif re.search(r"电子发票\s*[（(]增值税专用发票[)）]", flat):
        invoice_type = "数电专用发票"
    elif "增值税电子专用发票" in flat:
        invoice_type = "增值税电子专票"
    elif "增值税电子普通发票" in flat:
        invoice_type = "增值税电子普票"
    elif re.search(r"电子发票\s*[（(]铁路电子客票[)）]|铁路电子客票", flat):
        invoice_type = "铁路电子客票"
    elif "航空运输电子客票行程单" in flat:
        invoice_type = "航空电子客票"

    # Invoice number: 20-digit 数电票 first, then 8-digit traditional e-invoice
    invoice_no = ""
    no20 = re.search(r"发票号码\s*[:：]?\s*(\d{20})", flat)
    if no20:
        invoice_no = no20.group(1)
    else:
        no8 = re.search(r"发票号码\s*[:：]?\s*(\d{8})\b", flat)
        any20 = re.search(r"\b(2\d{19})\b", flat)
        if no8:
            invoice_no = no8.group(1)
        elif any20:
            invoice_no = any20.group(1)

    invoice_code = ""
    code_match = re.search(r"发票代码\s*[:：]?\s*(\d{10,12})\b", flat)
    if code_match:
        invoice_code = code_match.group(1)

    date = ""
    date_labeled = re.search(
        r"开票日期\s*[:：]?\s*(20\d{2}\s*[年\-/.]\s*\d{1,2}\s*[月\-/.]\s*\d{1,2}\s*日?)",
        flat,
    )
    if date_labeled:
        date = normalize_date(date_labeled.group(1))
    else:
        any_date = re.search(r"(20\d{2}年\d{1,2}月\d{1,2}日)", flat)
        if any_date:
            date = normalize_date(any_date.group(1))

    total_amount = 0.0
    amount_ex_tax = 0.0
    tax_amount = 0.0

    small_match = re.search(r"[（(]?\s*小写\s*[)）]?\s*[:：]?\s*[¥￥]?\s*([0-9,]+\.\d{2})", flat)
    if small_match:
        total_amount = normalize_amount(small_match.group(1))

    if total_amount == 0.0:
        jshj = re.search(r"价税合计[\s\S]{0,40}?[¥￥]\s*([0-9,]+\.\d{2})", flat)
        if jshj:
            total_amount = normalize_amount(jshj.group(1))

    if total_amount == 0.0:
        ticket_price = re.search(r"票价\s*[:：]?\s*[¥￥]?\s*([0-9,]+\.\d{2})", flat)
        if ticket_price:
            total_amount = normalize_amount(ticket_price.group(1))

    heji_match = re.search(r"合\s*计[^\n]*?[¥￥]\s*([0-9,]+\.\d{2})(?:\s+[¥￥]\s*([0-9,]+\.\d{2}))?", flat)
    if heji_match:
        amount_ex_tax = normalize_amount(heji_match.group(1))
        if heji_match.group(2):
            tax_amount = normalize_amount(heji_match.group(2))

    if total_amount == 0.0 and amount_ex_tax > 0.0:
        total_amount = round(amount_ex_tax + tax_amount, 2)

    if total_amount == 0.0:
        all_money = [
            normalize_amount(m.group(1))
            for m in re.finditer(r"[¥￥]\s*([0-9,]+\.\d{2})", flat)
        ]
        valid_money = [v for v in all_money if 0.0 < v < 1e8]
        if valid_money:
            total_amount = max(valid_money)

    if total_amount > 0.0 and amount_ex_tax == 0.0:
        amount_ex_tax = round(total_amount - tax_amount, 2)
    elif total_amount > 0.0 and amount_ex_tax > 0.0 and tax_amount == 0.0 and total_amount >= amount_ex_tax:
        tax_amount = round(total_amount - amount_ex_tax, 2)

    buyer = ""
    seller = ""
    name_matches = [
        m.group(1).strip()
        for m in re.finditer(r"名\s*称\s*[:：]\s*([^\s\n统一社会信用代码纳税人识别号]{2,60})", flat)
    ]
    name_matches = [n for n in name_matches if n and not n.startswith((":", "：")) and n != "纳税人识别号"]
    if len(name_matches) >= 2:
        buyer, seller = name_matches[0], name_matches[1]
    elif len(name_matches) == 1:
        seller = name_matches[0]

    explicit_seller = re.search(r"销\s*售\s*方[\s\S]{0,20}?名\s*称\s*[:：]\s*([^\s\n]{2,60})", flat)
    if explicit_seller:
        seller = explicit_seller.group(1).strip()
    explicit_buyer = re.search(r"购\s*买\s*方[\s\S]{0,20}?名\s*称\s*[:：]\s*([^\s\n]{2,60})", flat)
    if explicit_buyer:
        buyer = explicit_buyer.group(1).strip()

    if not seller and invoice_type == "铁路电子客票":
        seller = "中国国家铁路集团有限公司"

    tax_ids = [
        m.group(1).upper()
        for m in re.finditer(r"(?:统一社会信用代码|纳税人识别号|购买方税号|销售方税号)\s*[:：]?\s*([0-9A-Z]{15,20})", flat, re.IGNORECASE)
    ]
    buyer_tax_id = tax_ids[0] if len(tax_ids) >= 1 else ""
    seller_tax_id = tax_ids[1] if len(tax_ids) >= 2 else ""

    item_name = ""
    star_item = re.search(r"\*[^*\n]{1,16}\*[^\s\n]{1,40}", flat)
    if star_item:
        item_name = star_item.group(0).strip()
    elif invoice_type == "铁路电子客票":
        route = re.search(r"([\u4e00-\u9fa5]{2,8}站)\s*[-—→至]\s*([\u4e00-\u9fa5]{2,8}站)", flat)
        item_name = f"铁路客票 ({route.group(1)}→{route.group(2)})" if route else "铁路电子客票"
    else:
        item_name = Path(file_name).stem[:32] or "通用报销项目"

    category = classify_invoice(flat, seller, item_name)
    confidence = "verified" if (invoice_no and date and total_amount > 0.0) else "review"

    return {
        "file_name": file_name,
        "invoice_type": invoice_type,
        "invoice_code": invoice_code,
        "invoice_no": invoice_no,
        "date": date,
        "buyer": buyer,
        "buyer_tax_id": buyer_tax_id,
        "seller": seller or "待核对销售方",
        "seller_tax_id": seller_tax_id,
        "item_name": item_name,
        "amount_ex_tax": amount_ex_tax,
        "tax_amount": tax_amount,
        "total_amount": total_amount,
        "category": category,
        "confidence": confidence,
    }


def _build_ofd_review_record(file_name: str, warning: str) -> dict[str, Any]:
    stem = Path(file_name).stem[:32] or "通用报销项目"
    return {
        "file_name": file_name,
        "invoice_type": "数电发票 (OFD)",
        "invoice_code": "",
        "invoice_no": "",
        "date": "",
        "buyer": "",
        "buyer_tax_id": "",
        "seller": "待核对销售方",
        "seller_tax_id": "",
        "item_name": stem,
        "amount_ex_tax": 0.0,
        "tax_amount": 0.0,
        "total_amount": 0.0,
        "category": "其他费用",
        "confidence": "review",
        "status": "review",
        "warning": warning,
    }


def parse_ofd_file(path: Path) -> dict[str, Any]:
    """Parse a Chinese .ofd e-invoice ZIP archive."""
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = sorted(zf.namelist())
            structured = [
                n
                for n in names
                if re.search(r"(?:^|/)(?:original_invoice|invoice|e_invoice|einvoice|customtags?)\.xml$", n, re.IGNORECASE)
            ]
            for entry in structured:
                xml_text = zf.read(entry).decode("utf-8", errors="replace")
                parsed = parse_tax_xml(xml_text, file_name=path.name)
                if parsed["invoice_no"] or parsed["total_amount"] > 0.0:
                    return parsed

            page_xmls = [n for n in names if re.search(r"(?:Pages/.*Content\.xml|Content\.xml)$", n, re.IGNORECASE)]
            fragments: list[str] = []
            for entry in page_xmls:
                xml_text = zf.read(entry).decode("utf-8", errors="replace")
                for m in re.finditer(r"<(?:ofd:)?TextCode[^>]*>([\s\S]*?)</(?:ofd:)?TextCode>", xml_text, re.IGNORECASE):
                    val = m.group(1).strip()
                    if val:
                        fragments.append(val)

            extracted_text = "\n".join(fragments)
            parsed = parse_invoice_text(extracted_text, file_name=path.name)
            if parsed["invoice_type"] == "电子发票":
                parsed["invoice_type"] = "数电发票 (OFD)"
            return parsed
    except (zipfile.BadZipFile, OSError, EOFError, RuntimeError, NotImplementedError, zlib.error) as exc:
        return _build_ofd_review_record(
            file_name=path.name,
            warning=f"Corrupted or unreadable OFD archive ({exc.__class__.__name__}): {exc}",
        )


def parse_single_file(path: Path) -> dict[str, Any]:
    suffix = path.suffix.lower()
    if suffix == ".ofd":
        return parse_ofd_file(path)
    if suffix == ".xml":
        return parse_tax_xml(path.read_text(encoding="utf-8", errors="replace"), file_name=path.name)
    return parse_invoice_text(path.read_text(encoding="utf-8", errors="replace"), file_name=path.name)


def collect_input_files(inputs: list[str], recursive: bool = False) -> list[Path]:
    supported = {".xml", ".ofd", ".txt"}
    collected: list[Path] = []
    for raw in inputs:
        p = Path(raw)
        if p.is_file():
            collected.append(p)
        elif p.is_dir():
            iterator = p.rglob("*") if recursive else p.iterdir()
            for child in sorted(iterator):
                if child.is_file() and child.suffix.lower() in supported:
                    collected.append(child)
        else:
            raise FileNotFoundError(f"Input path not found: {raw}")
    return collected


def annotate_duplicates(invoices: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Detect duplicate invoices by invoice_no (>=6 chars) or (date, seller, total_amount)."""
    seen_by_no: dict[str, int] = {}
    seen_by_sig: dict[str, int] = {}
    annotated: list[dict[str, Any]] = []

    for idx, inv in enumerate(invoices, start=1):
        norm_no = (inv.get("invoice_no") or "").strip()
        is_dup = False
        duplicate_of: int | None = None

        if len(norm_no) >= 6:
            if norm_no in seen_by_no:
                is_dup = True
                duplicate_of = seen_by_no[norm_no]
            else:
                seen_by_no[norm_no] = idx
        elif inv.get("date") and inv.get("total_amount", 0.0) > 0.0 and inv.get("seller") not in ("", "待核对销售方"):
            sig = f"{inv['date']}|{inv['seller']}|{inv['total_amount']:.2f}"
            if sig in seen_by_sig:
                is_dup = True
                duplicate_of = seen_by_sig[sig]
            else:
                seen_by_sig[sig] = idx

        status = "duplicate" if is_dup else ("valid" if inv.get("confidence") == "verified" else "review")
        row = dict(inv)
        row["is_duplicate"] = is_dup
        row["duplicate_of"] = duplicate_of
        row["status"] = status
        annotated.append(row)

    return annotated


def summarize_invoices(invoices: list[dict[str, Any]], include_duplicates_in_totals: bool = False) -> dict[str, Any]:
    valid_count = sum(1 for r in invoices if r["status"] == "valid")
    duplicate_count = sum(1 for r in invoices if r["status"] == "duplicate")
    review_count = sum(1 for r in invoices if r["status"] == "review")

    billable = invoices if include_duplicates_in_totals else [r for r in invoices if not r["is_duplicate"]]
    total_amount_sum = round(sum(float(r.get("total_amount", 0.0)) for r in billable), 2)
    amount_ex_tax_sum = round(sum(float(r.get("amount_ex_tax", 0.0)) for r in billable), 2)
    tax_amount_sum = round(sum(float(r.get("tax_amount", 0.0)) for r in billable), 2)

    by_category: dict[str, dict[str, Any]] = {}
    for r in billable:
        cat = r.get("category", "其他费用")
        bucket = by_category.setdefault(cat, {"count": 0, "total_amount": 0.0})
        bucket["count"] += 1
        bucket["total_amount"] = round(bucket["total_amount"] + float(r.get("total_amount", 0.0)), 2)

    return {
        "total_files": len(invoices),
        "valid_count": valid_count,
        "duplicate_count": duplicate_count,
        "review_count": review_count,
        "total_amount_sum": total_amount_sum,
        "amount_ex_tax_sum": amount_ex_tax_sum,
        "tax_amount_sum": tax_amount_sum,
        "by_category": by_category,
    }


def render_csv(invoices: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_COLUMNS, extrasaction="ignore")
    writer.writeheader()
    for row in invoices:
        writer.writerow(row)
    return buf.getvalue()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Parse Chinese e-invoices (XML / OFD / TXT), detect duplicates, and output JSON or CSV summary."
    )
    parser.add_argument("inputs", nargs="+", help="Invoice files (.xml, .ofd, .txt) or directories")
    parser.add_argument("--format", choices=["json", "csv"], default="json", help="Output format (default: json)")
    parser.add_argument("--output", "-o", help="Optional output file path (defaults to stdout)")
    parser.add_argument("--recursive", "-r", action="store_true", help="Recursively scan directories")
    parser.add_argument(
        "--include-duplicates-in-totals",
        action="store_true",
        help="Include duplicate invoices when computing financial summary totals",
    )

    args = parser.parse_args(argv)
    files = collect_input_files(args.inputs, recursive=args.recursive)
    parsed = [parse_single_file(p) for p in files]
    annotated = annotate_duplicates(parsed)
    summary = summarize_invoices(annotated, include_duplicates_in_totals=args.include_duplicates_in_totals)

    if args.format == "csv":
        rendered = render_csv(annotated)
    else:
        rendered = json.dumps({"summary": summary, "invoices": annotated}, ensure_ascii=False, indent=2) + "\n"

    if args.output:
        Path(args.output).write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
