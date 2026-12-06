# China Ops Skills — 中国企业办公与运营 Agent Skills 开源工具集 (MIT)

一套**纯 Python 标准库编写、零第三方依赖、可离线运行、自带完整单元测试**的 Agent Skills 集合，兼容 **Claude Code / OpenClaw / Codex / Gemini CLI**，专注解决国内企业日常高频办公与自动化接入痛点。

> **项目主页 / 工具矩阵**：[https://zidliu11-ops.github.io/](https://zidliu11-ops.github.io/)

## 包含 Skills 清单（已验证 & 全部附带单元测试）

| Skill 目录 | 核心能力 | 依赖 | 配套在线工具 |
| :--- | :--- | :--- | :--- |
| [`cn-einvoice-skill`](./cn-einvoice-skill/SKILL.md) | 本地解析中国数电票 XML、OFD 电子发票容器与发票文本，自动按发票号码/签名查重、费用归类，导出 JSON / CSV 报销汇总 | Python 3 标准库（零网络） | [票汇 Pro（浏览器端）](https://zidliu11-ops.github.io/piaohui/) |
| [`feishu-dingtalk-webhook-skill`](./feishu-dingtalk-webhook-skill/SKILL.md) | 构造并 HMAC-SHA256 签名飞书（Feishu）、钉钉（DingTalk）、企业微信（WeCom）群机器人 Markdown 与交互卡片，支持 `--dry-run` 离线验签 | Python 3 标准库 | [5 合 1 n8n 工作流套件](https://github.com/zidliu11-ops/export-ai-n8n-workflows) |

## 快速开始

### 1. 运行测试验证

```bash
python3 -m unittest discover -s tests
```

### 2. 本地解析数电票 XML / OFD（`cn-einvoice-skill`）

```bash
python3 cn-einvoice-skill/scripts/parse_einvoice.py ./your_invoices --recursive --format json
python3 cn-einvoice-skill/scripts/parse_einvoice.py ./your_invoices --format csv --output summary.csv
```

### 3. 生成并验签飞书 / 钉钉 / 企微卡片（`feishu-dingtalk-webhook-skill`）

```bash
python3 feishu-dingtalk-webhook-skill/scripts/send_webhook.py \
  --platform feishu \
  --webhook-url "https://open.feishu.cn/open-apis/bot/v2/hook/YOUR_TOKEN" \
  --secret "YOUR_SECRET" \
  --msg-type card \
  --title "发票汇总提醒" \
  --body "本次共解析 5 张有效发票，合计 **¥1,860.00**。" \
  --dry-run
```

去掉 `--dry-run` 即可向真实群机器人 Webhook 发送 POST 请求。

## 打包交付与 24h 定制服务

本仓库内 2 个 Agent Skills 全部采用 **MIT 协议** 开源免费使用。如果您需要开箱即用的企业自动化打包方案或一对一适配：

- **¥19.9 组合实战打包**：包含本仓库 **`2` 个已测试 MIT Agent Skills** + **[`zidliu11-ops/export-ai-n8n-workflows`](https://github.com/zidliu11-ops/export-ai-n8n-workflows) 中 `5` 套已验证 n8n 自动化工作流 JSON**（外贸询盘 BOM 核价、Shopify/阿里国际站上架、17TRACK 物流告警、客户背调开发信、社媒周排期）及配置说明。
- **¥99 / 24h 极速定制 1 个企业专属 Skill / Webhook 接入脚本**：按您的真实发票字段 / 报销表模板 / 飞书钉钉审批卡片要求定向交付（先看 `--dry-run` 验证再结算）。

联系邮箱：`zid.liu11@gmail.com` ｜ 总控官网：[https://zidliu11-ops.github.io/](https://zidliu11-ops.github.io/)

### 支持开源作者

如果这套工具帮您节省了开发与对账时间，欢迎微信扫码自愿打赏支持：

<img src="https://zidliu11-ops.github.io/wechat-tip-qr.jpg" width="180" alt="微信赞赏码" />

## License

[MIT License](./LICENSE)
