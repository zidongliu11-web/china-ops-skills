---
name: feishu-dingtalk-webhook-skill
description: Build, HMAC-SHA256 sign, dry-run inspect, and send Feishu (Lark CN), DingTalk, and WeCom (企业微信) group bot markdown and interactive card notifications using Python stdlib only.
---

# `feishu-dingtalk-webhook-skill` — 飞书 / 钉钉 / 企业微信 Webhook 签名与卡片推送 Skill

Use this skill whenever an AI agent or automation script needs to format, sign, verify (`--dry-run`), and send structured notifications, alerts, or approval cards to Chinese team collaboration webhooks: **Feishu (飞书)**, **DingTalk (钉钉)**, and **WeCom (企业微信)**.

## Key Capabilities

1. **Pure Python 3 Stdlib**: Uses `hmac`, `hashlib`, `base64`, `urllib.parse`, `urllib.request`, and `json`. Zero `pip install` dependencies.
2. **Verified Official Signing Specs**:
   - **Feishu (`feishu`)**: Computes `base64(hmac_sha256(key=f"{timestamp}\n{secret}", msg=b""))` and attaches `timestamp` (seconds) + `sign` to the JSON body.
   - **DingTalk (`dingtalk`)**: Computes `url_quote(base64(hmac_sha256(key=secret, msg=f"{timestamp_ms}\n{secret}")))` and appends `timestamp` (ms) + `sign` to the webhook URL query string.
   - **WeCom (`wecom`)**: Builds `text`, `markdown`, and `template_card` (`text_notice`) payloads.
3. **Mandatory Safe Verification (`--dry-run`)**: Always validate card formatting, key-value fields, and HMAC signature output with `--dry-run` before dispatching live HTTP POST requests.

## Quick CLI Usage

```bash
# 1. Dry-run a signed Feishu interactive card (no network call)
python3 scripts/send_webhook.py \
  --platform feishu \
  --webhook-url "https://open.feishu.cn/open-apis/bot/v2/hook/demo-token" \
  --secret "SEC_DEMO" \
  --msg-type card \
  --title "财务报销汇总已完成" \
  --body "共解析 **12** 张发票，发现 **1** 张重复报销。" \
  --field "有效金额=¥4,280.00" \
  --field "待核对=0 张" \
  --button-text "查看控制台" \
  --button-url "https://zidliu11-ops.github.io/piaohui/" \
  --dry-run

# 2. Dry-run a signed DingTalk markdown alert
python3 scripts/send_webhook.py \
  --platform dingtalk \
  --webhook-url "https://oapi.dingtalk.com/robot/send?access_token=demo" \
  --secret "SEC_DEMO" \
  --msg-type markdown \
  --title "跨境物流停滞告警" \
  --body "运单 **YT20261206001** 已超过 96 小时未更新轨迹。" \
  --dry-run

# 3. Dry-run a WeCom template card
python3 scripts/send_webhook.py \
  --platform wecom \
  --webhook-url "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=demo" \
  --msg-type card \
  --title "每日运营简报" \
  --body "今日新增询盘 3 条，全部已入库。" \
  --field "状态=正常" \
  --dry-run
```
