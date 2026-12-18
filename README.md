# VPS Watch — 13 路多源容灾美西优化 VPS 补货监控

零第三方依赖（纯 Python 3.10+ 标准库），支持 Linux / macOS / Windows，适合直接部署给 AI Agent 或定时任务使用。

## 监控覆盖（13 路并发 + 自动容灾）
- **DMIT 美西（双源归并 `dmit:pid:<pid>`）**：`stock.dmitea.com` + `stock.qixi.me`（自动过滤香港/日本/无优化 T1，自动输出官网直达链接 `https://www.dmit.io/cart.php?a=add&pid=<pid>`）
- **搬瓦工美西（三源归并 `bwh:pid:<pid>`）**：官方 `bwh81.net/cart.php`（镜像回退 `bwh88.net`）+ `stock.bwh91.com` + `stock.bwg.net/api/products` 纯 JSON 接口
- **ZgoCloud 美西（官方双页）**：LA AMD Optimised + Special Offer
- **5 个活跃公开 Telegram 频道 + NodeSeek RSS**：
  - `@DMIT_INC_CN`、`@BandwagonHostNews`、`@ZGOVPS`、`@hostmonit`、`@vpsrestock_com`、`rss.nodeseek.com`
  - 已内置售罄标记 `(★ 暂无)`、抽奖、故障割接、二手出收贴过滤、跨源/跨频道语义去重、24 小时时效门控与单源熔断。

## 快速上手（给 AI Agent / Linux / macOS / Windows）

1. **全链路体检（确认 13 路源连通与延迟）**：
   ```bash
   python3 vps_watch.py doctor
   ```
   *(如果所在环境访问 `t.me` 需要代理，设置环境变量 `HTTPS_PROXY=http://127.0.0.1:<端口>` 或写入 `config.json` 的 `proxy` 字段即可。)*

2. **初始化基线（必跑一次，防止首次启动把已有库存和历史帖子全报出来）**：
   ```bash
   python3 vps_watch.py init
   ```

3. **定时检查（推荐每 1–3 分钟跑一次，纯 JSON 输出供 Agent 直接消费）**：
   ```bash
   python3 vps_watch.py check --json --sink stdout
   ```
   返回示例：
   ```json
   {
     "ok": true,
     "mode": "CHECK",
     "sources_ok": 13,
     "sources_total": 13,
     "sources_err": 0,
     "plans_total": 91,
     "plans_in_stock": 25,
     "plans_oos": 66,
     "alerts": [
       {
         "ts": "2026-12-24 00:03:10",
         "level": "critical",
         "vendor": "搬瓦工",
         "title": "搬瓦工 补货有货 [2源确认]",
         "message": "搬瓦工 BiggerBox Pro 限量版 | $39/年 — 直达: https://bwh81.net/cart.php?a=add&pid=156",
         "key": "bwh:pid:156",
         "url": "https://bwh81.net/cart.php?a=add&pid=156"
       }
     ]
   }
   ```
   - 当 `alerts` 非空时，每条包含 `vendor`、`title`、`message` 和官网直达下单链接 `url`，直接按需通知用户或触发后续流程。

4. **查看当前状态与无货清单**：
   ```bash
   python3 vps_watch.py status
   ```

5. **运行自测**：
   ```bash
   python3 -m unittest discover -p "test_*.py" -v
   ```
