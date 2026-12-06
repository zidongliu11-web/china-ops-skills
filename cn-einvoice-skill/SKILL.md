---
name: cn-einvoice-skill
description: Parse Chinese e-invoices (数电票 XML, OFD archives, and extracted invoice text) locally with Python stdlib only, detect duplicate invoice numbers or signatures, classify expenses, and export structured JSON or CSV reimbursement summaries.
---

# `cn-einvoice-skill` — 中国数电票 / OFD / XML 本地解析与查重报销 Skill

Use this skill whenever the user needs an AI coding agent (Claude Code, OpenClaw, Codex, Gemini CLI) to parse, verify, deduplicate, classify, and summarize Chinese electronic invoices locally without uploading sensitive financial documents to third-party servers.

## Key Capabilities

1. **Zero-Dependency, Zero-Network Parsing**: Pure Python 3 standard library (`xml.etree.ElementTree`, `zipfile`, `csv`, `json`, `re`). Never transmits invoice files or tax IDs over the network.
2. **Multi-Format Support**:
   - **数电票 XML (`*.xml`)**: Extracts `InvoiceNo`/`Fphm`, `InvoiceCode`/`Fpdm`, `IssueTime`/`Kprq`, `BuyerName`/`Gmfmc`, `BuyerIdNum`/`GmfNsrsbh`, `SellerName`/`Xsfmc`, `SellerIdNum`/`XsfNsrsbh`, `ItemName`/`Spmc`, `TotalAmWithoutTax`/`Hjje`, `TotalTaxAm`/`Hjse`, `TotalTax-includedAmount`/`Jshj`.
   - **OFD 电子发票 (`*.ofd`)**: Reads embedded structured XML (`original_invoice.xml`, `invoice.xml`, `CustomTag.xml`) first, and automatically falls back to `<ofd:TextCode>` extraction from `Pages/**/Content.xml`.
   - **提取文本 (`*.txt`)**: Supports 20-digit 数电票, 8-digit 传统电子发票, and 铁路电子客票 text dumps.
3. **Duplicate Reimbursement Detection**: Flags duplicates by normalized `invoice_no` (>= 6 chars) or fallback `(date, seller, total_amount)` signature, and excludes duplicates from financial totals by default.
4. **Automatic Expense Classification**: Categorizes items into `交通出行`, `酒店住宿`, `餐饮招待`, `办公采购`, `技术服务`, or `其他费用`.

## Quick CLI Usage

```bash
# Parse a folder of XML / OFD / TXT invoices into JSON summary + line items
python3 scripts/parse_einvoice.py ./invoices --recursive --format json

# Export deduplicated reimbursement table as CSV
python3 scripts/parse_einvoice.py ./invoices --format csv --output reimbursement.csv
```

## Browser Interactive Companion

For non-technical finance staff who prefer drag-and-drop PDF/OFD/XML parsing and A4 dual-layout printing in a browser (`Network = 0`), see **[票汇 Pro (Piaohui)](https://zidliu11-ops.github.io/piaohui/)** (MIT open source).
