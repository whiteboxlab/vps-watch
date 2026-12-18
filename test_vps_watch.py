import json
import os
from pathlib import Path
import tempfile
import time
import unittest

import vps_watch as vw


SAMPLE_DMITEA = """
<table>
  <tr><th>产品名称</th><th>状态</th><th>刷新间隔</th><th>上次检查</th><th>购买链接</th></tr>
  <tr><td>洛杉矶 Pro Wee-$39.9 PID: 587bce30</td><td>❌ 无货</td><td>600</td><td>2026-12-15</td><td><a href="https://dmitea.com/pid=183">购买</a></td></tr>
  <tr><td>洛杉矶 Pro Malibu-$49.9 PID: 55cda562</td><td>✅ 有货</td><td>600</td><td>2026-12-15</td><td><a href="https://dmitea.com/pid=186">购买</a></td></tr>
  <tr><td>香港 Pro TINY-$39.9/月 PID: 181cceb1</td><td>✅ 有货</td><td>600</td><td>2026-12-15</td><td><a href="https://dmitea.com/pid=265">购买</a></td></tr>
  <tr><td>无优化-LAX.T1.WEE $36.9/年 PID: df8b9588</td><td>✅ 有货</td><td>600</td><td>2026-12-15</td><td><a href="https://dmitea.com/pid=270">购买</a></td></tr>
</table>
"""

SAMPLE_QIXI = """
<table>
  <tr><th>状态</th><th>商品名称</th><th>位置</th><th>配置</th><th>超出后</th><th>价格</th></tr>
  <tr><td>🟢 有货</td><td>LAX.Pro.Wee</td><td>Los Angeles</td><td>1核/1G</td><td>2Mbps</td><td>$39.90 USD/年 <a href="https://www.dmit.io/aff.php?aff=1098&amp;pid=183">买</a></td></tr>
  <tr><td>🔴 缺货</td><td>LAX.AN5.Pro.MINI</td><td>Los Angeles</td><td>4核/4G</td><td>8Mbps</td><td>$87.90 USD/月 <a href="https://www.dmit.io/aff.php?aff=1098&amp;pid=58">买</a></td></tr>
  <tr><td>🟢 有货</td><td>LAX.AS3.T1.WEE</td><td>Los Angeles</td><td>1核/1G</td><td>50Mbps</td><td>$36.90 USD/年 <a href="https://www.dmit.io/aff.php?aff=1098&amp;pid=270">买</a></td></tr>
  <tr><td>🟢 有货</td><td>HKG.AS3.Pro.TINY</td><td>Hong Kong</td><td>1核/1G</td><td>暂停</td><td>$39.90 USD/月 <a href="https://www.dmit.io/aff.php?aff=1098&amp;pid=265">买</a></td></tr>
</table>
"""

SAMPLE_BWH91 = """
<table>
  <tr><th>产品名称</th><th>状态</th><th>刷新间隔</th><th>上次检查</th><th>购买链接</th></tr>
  <tr><td>搬瓦工DC1-BiggerboxPro $39 PID: 0931b460</td><td>❌ 无货</td><td>300</td><td>2026-12-15</td><td><a href="https://bwh91.com/pid=156">购买</a></td></tr>
  <tr><td>搬瓦工DC1-MegaboxPro $49 PID: a29e7b6e</td><td>✅ 有货</td><td>300</td><td>2026-12-15</td><td><a href="https://bwh91.com/pid=157">购买</a></td></tr>
  <tr><td>高端搬瓦工-大阪CN2GIA $49/月 PID: e491eace</td><td>✅ 有货</td><td>300</td><td>2026-12-15</td><td><a href="https://bwh91.com/pid=134">购买</a></td></tr>
  <tr><td>搬瓦工DCNL-荷兰 $39（需要邀请码） PID: 225194e0</td><td>✅ 有货</td><td>300</td><td>2026-12-15</td><td><a href="https://bwh91.com/pid=159">购买</a></td></tr>
</table>
"""

SAMPLE_BWGNET_API = json.dumps([
    {"pid": "156", "circuit_type": "BiggerBox Pro 限量版", "category": ["limited"], "price": "39", "status": "1", "datacenter": "美国洛杉矶 DC1"},
    {"pid": "157", "circuit_type": "MegaBox Pro 限量版", "category": ["limited"], "price": "49", "status": "0", "datacenter": "美国洛杉矶 DC1"},
    {"pid": "159", "circuit_type": "荷兰阿姆斯特丹限量版", "category": ["limited"], "price": "39", "status": "1", "datacenter": "荷兰"},
    {"pid": "162", "circuit_type": "日本东京限量版", "category": ["limited", "tokyo"], "price": "79", "status": "1", "datacenter": "日本"},
    {"pid": "175", "circuit_type": "DUBAI ECOMMERCE", "category": ["dubai"], "price": "99", "status": "1", "datacenter": "迪拜"},
])

SAMPLE_BWH_OFFICIAL = """
<div class="cartbox">
  <table><tr>
    <td><strong><nobr>SPECIAL CHRISTMAS BOX 2026 - LOS ANGELES CN2 GIA</nobr></strong></td>
    <td class="pricing textcenter">$39.99 USD Annually</td>
    <td><input type="button" value="Order Now" onclick="window.location='cart.php?a=add&pid=199'" /></td>
  </tr></table>
</div>
<div class="cartbox">
  <table><tr>
    <td><strong><nobr>SPECIAL 40G KVM PROMO V5 - DUBAI - ECOMMERCE VPS</nobr></strong></td>
    <td class="pricing textcenter">$32.99 USD Monthly</td>
    <td><input type="button" value="Order Now" onclick="window.location='cart.php?a=add&pid=175'" /></td>
  </tr></table>
</div>
"""

SAMPLE_TG_HOSTMONIT = """
<div class="tgme_widget_message js-widget_message" data-post="hostmonit/56786">
  <div class="tgme_widget_message_text">📦 DMIT - [LAX.Pro.Wee] (★ 暂无) 💰 $39.90 USD 年缴 <a href="https://www.dmit.io/aff.php?pid=183">买</a></div>
  <time datetime="2026-12-15T14:40:00+00:00"></time>
</div>
<div class="tgme_widget_message js-widget_message" data-post="hostmonit/56787">
  <div class="tgme_widget_message_text">📦 YunYoo - [洛杉矶4837] 💰 ¥24.99</div>
  <time datetime="2026-12-15T14:45:00+00:00"></time>
</div>
<div class="tgme_widget_message js-widget_message" data-post="hostmonit/56788">
  <div class="tgme_widget_message_text">📦 DMIT - [LAX.Pro.Malibu] 💰 $49.90 USD 年缴 美国洛杉矶 CN2 GIA <a href="https://www.dmit.io/aff.php?aff=99&amp;pid=186">买</a></div>
  <time datetime="2026-12-15T14:50:00+00:00"></time>
</div>
<div class="tgme_widget_message js-widget_message" data-post="hostmonit/56789">
  <div class="tgme_widget_message_text">📦 DMIT - [HKG.Pro.TINY] 💰 $39.90 USD 香港 CN2 GIA</div>
  <time datetime="2026-12-15T14:51:00+00:00"></time>
</div>
"""

SAMPLE_TG_VPSRESTOCK = """
<div class="tgme_widget_message js-widget_message" data-post="vpsrestock_com/3600">
  <div class="tgme_widget_message_text">🟢 【补货通知】 DMIT LAX.Pro.Malibu 价格：$49.90 / 年 机房：美国 • 洛杉矶 CN2 GIA <a href="https://www.dmit.io/cart.php?a=add&amp;pid=186">购买</a></div>
  <time datetime="2026-12-15T14:51:00+00:00"></time>
</div>
"""

SAMPLE_TG_OFFICIAL = """
<div class="tgme_widget_message js-widget_message" data-post="DMIT_INC_CN/986">
  <div class="tgme_widget_message_text">🟠 LAX: AS10099-AS9929线路降级影响LAX 一般故障 · 观察中</div>
  <time datetime="2026-12-15T09:14:10+00:00"></time>
</div>
<div class="tgme_widget_message js-widget_message" data-post="DMIT_INC_CN/987">
  <div class="tgme_widget_message_text">📢 Official X Account Launched Please follow our DMIT Cloud Services official X account</div>
  <time datetime="2026-12-15T11:41:13+00:00"></time>
</div>
<div class="tgme_widget_message js-widget_message" data-post="DMIT_INC_CN/988">
  <div class="tgme_widget_message_text">🎄 DMIT 圣诞活动开启：洛杉矶 LAX.Pro.Wee 限时补货！<a href="https://www.dmit.io/cart.php?a=add&amp;pid=183">直达</a></div>
  <time datetime="2026-12-24T00:01:00+00:00"></time>
</div>
"""

SAMPLE_TG_BWH_NOISE = """
<div class="tgme_widget_message js-widget_message" data-post="BandwagonHostNews/376">
  <div class="tgme_widget_message_text">🎁 搬瓦工抽奖 #2 奖品还是那台 CN2 GIA-E 20G VPS</div>
  <time datetime="2026-12-14T16:37:02+00:00"></time>
</div>
<div class="tgme_widget_message js-widget_message" data-post="BandwagonHostNews/377">
  <div class="tgme_widget_message_text">🔥 搬瓦工 DC1 MegaBox Pro 圣诞补货有货啦！$49/年</div>
  <time datetime="2026-12-24T01:00:00+00:00"></time>
</div>
"""

SAMPLE_TG_ZGO = """
<div class="tgme_widget_message js-widget_message" data-post="ZGOVPS/55">
  <div class="tgme_widget_message_text">通知：IP 库存不足，暂停 IP 更换。建议关机保护 IP。</div>
  <time datetime="2026-11-17T05:56:59+00:00"></time>
</div>
<div class="tgme_widget_message js-widget_message" data-post="ZGOVPS/56">
  <div class="tgme_widget_message_text">Falkenstein Intel VPS 已补库存，年付 26.8 美元起</div>
  <time datetime="2026-12-01T01:38:14+00:00"></time>
</div>
<div class="tgme_widget_message js-widget_message" data-post="ZGOVPS/58">
  <div class="tgme_widget_message_text">Los Angeles AMD Optimised VPS 圣诞已补库存！https://clients.zgovps.com/index.php?/cart/los-angeles-amd-optimised-vps/</div>
  <time datetime="2026-12-24T02:00:00+00:00"></time>
</div>
"""


class VpsWatchAdversarialTests(unittest.TestCase):
    def test_dmit_dual_source_canonical_merge_and_corroboration(self):
        p1 = vw.parse_dmitea_html(SAMPLE_DMITEA)
        p2 = vw.parse_qixi_dmit_html(SAMPLE_QIXI)
        # qixi excludes T1 and HKG
        self.assertEqual({x.key for x in p2}, {"dmit:pid:183", "dmit:pid:58"})
        merged = vw.merge_canonical_plans(p1 + p2)
        by_key = {m.key: m for m in merged}
        # pid=183 is OOS on dmitea but IN STOCK on qixi -> failover sees IN STOCK!
        self.assertTrue(by_key["dmit:pid:183"].in_stock)
        self.assertEqual(by_key["dmit:pid:183"].url, "https://www.dmit.io/cart.php?a=add&pid=183")
        self.assertEqual(set(by_key["dmit:pid:183"].sources), {"dmit_dmitea", "dmit_qixi"})
        # Verify 2-source simultaneous confirmation produces ONE alert tagged [2源确认]
        p_both_in = [
            vw.PlanItem("dmit:pid:183", "DMIT", "dmit_dmitea", "LAX Pro Wee", True, "$39.9", "https://www.dmit.io/cart.php?a=add&pid=183"),
            vw.PlanItem("dmit:pid:183", "DMIT", "dmit_qixi", "LAX.Pro.Wee", True, "$39.90", "https://www.dmit.io/cart.php?a=add&pid=183"),
        ]
        p_oos = [vw.PlanItem("dmit:pid:183", "DMIT", "dmit_dmitea", "LAX Pro Wee", False, "$39.9", "https://www.dmit.io/cart.php?a=add&pid=183")]
        st0, _ = vw.evaluate_diff(p_oos, [], {}, now_ts=1000.0, cooldown_minutes=60, seed_only=True)
        st0["seeded_sources"] = ["dmit_dmitea", "dmit_qixi"]
        _, notes = vw.evaluate_diff(vw.merge_canonical_plans(p_both_in), [], st0, now_ts=1500.0, cooldown_minutes=60)
        self.assertEqual(len(notes), 1)
        self.assertIn("[2源确认]", notes[0]["title"])

    def test_bwh_triple_source_merge_and_dubai_excluded(self):
        p1 = vw.parse_bwh91_html(SAMPLE_BWH91)
        p2 = vw.parse_bwgnet_api_json(SAMPLE_BWGNET_API)
        p3 = vw.parse_bwh_official_cart_html(SAMPLE_BWH_OFFICIAL)
        merged = vw.merge_canonical_plans(p1 + p2 + p3)
        keys = {m.key for m in merged}
        self.assertEqual(keys, {"bwh:pid:156", "bwh:pid:157", "bwh:pid:199"})
        by_key = {m.key: m for m in merged}
        # pid=156 OOS on bwh91, IN STOCK on bwgnet_api -> merged IN STOCK!
        self.assertTrue(by_key["bwh:pid:156"].in_stock)
        # pid=157 IN STOCK on bwh91, OOS on bwgnet_api -> merged IN STOCK!
        self.assertTrue(by_key["bwh:pid:157"].in_stock)

    def test_telegram_filtering_rejects_soldout_raffle_noc_and_non_us(self):
        hm = vw.parse_telegram_channel_html(SAMPLE_TG_HOSTMONIT, source_name="tg_hostmonit", channel="hostmonit", channel_role="aggregator")
        self.assertEqual([a.key for a in hm], ["tg:hostmonit/56788"])
        self.assertEqual(hm[0].url, "https://www.dmit.io/cart.php?a=add&pid=186")

        dmit_off = vw.parse_telegram_channel_html(SAMPLE_TG_OFFICIAL, source_name="tg_dmit_cn", channel="DMIT_INC_CN", channel_role="dmit_official")
        self.assertEqual([a.key for a in dmit_off], ["tg:DMIT_INC_CN/988"])
        self.assertEqual(dmit_off[0].url, "https://www.dmit.io/cart.php?a=add&pid=183")

        bwh_off = vw.parse_telegram_channel_html(SAMPLE_TG_BWH_NOISE, source_name="tg_bwh_news", channel="BandwagonHostNews", channel_role="bwh_official")
        self.assertEqual([a.key for a in bwh_off], ["tg:BandwagonHostNews/377"])

        zgo_off = vw.parse_telegram_channel_html(SAMPLE_TG_ZGO, source_name="tg_zgovps", channel="ZGOVPS", channel_role="zgo_official")
        self.assertEqual([a.key for a in zgo_off], ["tg:ZGOVPS/58"])
        self.assertIn("los-angeles-amd-optimised-vps", zgo_off[0].url)

    def test_cross_channel_semantic_dedup_suppresses_duplicate_alerts(self):
        a1 = vw.parse_telegram_channel_html(SAMPLE_TG_HOSTMONIT, source_name="tg_hostmonit", channel="hostmonit", channel_role="aggregator")
        a2 = vw.parse_telegram_channel_html(SAMPLE_TG_VPSRESTOCK, source_name="tg_vpsrestock", channel="vpsrestock_com", channel_role="aggregator")
        st0 = {"schema_version": 2, "initialized_at": "2026-12-15T00:00:00Z", "seeded_sources": ["tg_hostmonit", "tg_vpsrestock"], "plans": {}, "seen_feeds": {}, "semantic_seen": {}}
        # Use fresh timestamp close to sample pub_date (2026-12-15T14:51Z -> ~1797346260)
        now_fresh = 1797346500.0
        # Both fire within same cycle -> only 1 alert should fire!
        st1, notes1 = vw.evaluate_diff([], a1 + a2, st0, now_ts=now_fresh, cooldown_minutes=60, channel_semantic_cooldown_minutes=30, max_feed_age_hours=24)
        self.assertEqual(len(notes1), 1)
        self.assertEqual(notes1[0]["vendor"], "DMIT")
        # Another different post with same semantic key 40 minutes later DOES alert
        a3 = [vw.FeedAlert("tg:hostmonit/99999", "DMIT", "tg_hostmonit", "DMIT LAX.Pro.Malibu again", "https://www.dmit.io/cart.php?a=add&pid=186", pub_date="2026-12-15T15:30:00+00:00", semantic_key="sem:DMIT:pid:186")]
        _, notes2 = vw.evaluate_diff([], a3, st1, now_ts=now_fresh + 40 * 60, cooldown_minutes=60, channel_semantic_cooldown_minutes=30, max_feed_age_hours=24)
        self.assertEqual(len(notes2), 1)

    def test_new_source_auto_seeds_and_stale_tg_post_ignored(self):
        st0 = {"schema_version": 2, "initialized_at": "2026-12-15T00:00:00Z", "seeded_sources": ["dmit_dmitea"], "plans": {}, "seen_feeds": {}, "semantic_seen": {}}
        # Newly enabled tg_brandnew must auto-seed silently without blasting history
        new_post = vw.FeedAlert("tg:brandnew/1", "DMIT", "tg_brandnew", "DMIT LAX Pro Wee restock", "https://www.dmit.io/cart.php?a=add&pid=183", pub_date="2026-12-15T15:00:00+00:00")
        st1, notes1 = vw.evaluate_diff([], [new_post], st0, now_ts=1797346500.0, cooldown_minutes=60, max_feed_age_hours=24)
        self.assertEqual(notes1, [])
        self.assertIn("tg_brandnew", st1["seeded_sources"])
        # Stale TG post (>24h old) on already-seeded source must be silently ignored
        stale_post = vw.FeedAlert("tg:brandnew/2", "DMIT", "tg_brandnew", "Old DMIT LAX restock", "https://www.dmit.io/cart.php?a=add&pid=183", pub_date="2026-12-10T00:00:00+00:00")
        _, notes2 = vw.evaluate_diff([], [stale_post], st1, now_ts=1797346500.0, cooldown_minutes=60, max_feed_age_hours=24)
        self.assertEqual(notes2, [])

    def test_circuit_breaker_silent_single_failover_and_vendor_outage_alert(self):
        st = {"schema_version": 2, "initialized_at": "2026-12-15T00:00:00Z", "seeded_sources": ["dmit_dmitea", "dmit_qixi"], "plans": {}, "seen_feeds": {}, "source_health": {}}
        # 3 consecutive failures on dmit_dmitea while dmit_qixi is healthy -> NO outage alert, circuit opens
        for step in range(3):
            metrics = {
                "dmit_dmitea": {"ok": False, "skipped_circuit": False, "error": "timeout", "count": 0, "latency_ms": 0, "vendor_group": "DMIT"},
                "dmit_qixi": {"ok": True, "skipped_circuit": False, "error": "", "count": 20, "latency_ms": 200, "vendor_group": "DMIT"},
            }
            st, notes = vw.evaluate_diff([], [], st, now_ts=20_000.0 + step * 180, cooldown_minutes=60, run_metrics=metrics, circuit_breaker_threshold=3, circuit_breaker_minutes=15)
            self.assertEqual(notes, [])
        self.assertGreater(st["source_health"]["dmit_dmitea"]["circuit_open_until"], 20_000.0 + 360)

        # Now dmit_qixi ALSO fails 3 times while dmit_dmitea is down -> vendor-wide outage alert fires ONCE
        outage_alerts = []
        for step in range(4):
            metrics = {
                "dmit_dmitea": {"ok": False, "skipped_circuit": True, "error": "circuit open", "count": 0, "latency_ms": 0, "vendor_group": "DMIT"},
                "dmit_qixi": {"ok": False, "skipped_circuit": False, "error": "502", "count": 0, "latency_ms": 0, "vendor_group": "DMIT"},
            }
            st, notes = vw.evaluate_diff([], [], st, now_ts=21_000.0 + step * 180, cooldown_minutes=60, run_metrics=metrics, circuit_breaker_threshold=3, circuit_breaker_minutes=15, health_alert_cooldown_minutes=120)
            outage_alerts.extend(notes)
        self.assertEqual(len(outage_alerts), 1)
        self.assertIn("DMIT 全源离线", outage_alerts[0]["title"])

        # Recovery resets consecutive_failures and circuit_open_until
        metrics_ok = {
            "dmit_dmitea": {"ok": True, "skipped_circuit": False, "error": "", "count": 18, "latency_ms": 150, "vendor_group": "DMIT"},
        }
        st, _ = vw.evaluate_diff([], [], st, now_ts=25_000.0, cooldown_minutes=60, run_metrics=metrics_ok)
        self.assertEqual(st["source_health"]["dmit_dmitea"]["consecutive_failures"], 0)
        self.assertEqual(st["source_health"]["dmit_dmitea"]["circuit_open_until"], 0.0)

    def test_stale_lockfile_recovery_and_single_flight(self):
        with tempfile.TemporaryDirectory() as td:
            lp = Path(td) / "watch.lock"
            self.assertTrue(vw.acquire_lock(lp, stale_seconds=60))
            # Concurrent acquire must fail
            self.assertFalse(vw.acquire_lock(lp, stale_seconds=60))
            # Backdate lockfile to simulate crashed process -> must recover
            old_ts = time.time() - 300
            os.utime(lp, (old_ts, old_ts))
            self.assertTrue(vw.acquire_lock(lp, stale_seconds=60))
            vw.release_lock(lp)
            self.assertFalse(lp.exists())

    def test_nodeseek_rss_and_malformed_inputs(self):
        rss = """<?xml version="1.0" encoding="UTF-8"?><rss><channel>
          <item><title>【出】搬瓦工 BiggerBox Pro 溢价出</title><link>https://www.nodeseek.com/post-1-1</link></item>
          <item><title>收一台 DMIT LAX Pro Wee</title><link>https://www.nodeseek.com/post-2-1</link></item>
          <item><title>搬瓦工圣诞限量款刚放货！DC1 三网优化</title><link>https://www.nodeseek.com/post-3-1</link></item>
          <item><title>DMIT LAX Pro Malibu 补货</title><link>https://www.nodeseek.com/post-4-1</link></item>
        </channel></rss>"""
        alerts = vw.parse_nodeseek_rss(rss)
        self.assertEqual([a.url for a in alerts], ["https://www.nodeseek.com/post-3-1", "https://www.nodeseek.com/post-4-1"])
        # Malformed / empty HTML must return empty list cleanly without crashing
        self.assertEqual(vw.parse_dmitea_html("<html>broken"), [])
        self.assertEqual(vw.parse_qixi_dmit_html("<tr><td>onlyone</td></tr>"), [])
        self.assertEqual(vw.parse_bwgnet_api_json("{}"), [])
        self.assertEqual(vw.parse_telegram_channel_html("<div>no posts</div>", source_name="t", channel="t", channel_role="aggregator"), [])

    def test_nodeseek_generic_flood_dedup_per_vendor(self):
        rss = """<?xml version="1.0" encoding="UTF-8"?><rss><channel>
          <item><title>DMIT 补货了！</title><link>https://www.nodeseek.com/post-101-1</link></item>
          <item><title>大妈补货拉~~~</title><link>https://www.nodeseek.com/post-102-1</link></item>
          <item><title>大妈补货了 还有库存</title><link>https://www.nodeseek.com/post-103-1</link></item>
        </channel></rss>"""
        alerts = vw.parse_nodeseek_rss(rss)
        self.assertEqual(len(alerts), 3)
        st0 = {"schema_version": 2, "initialized_at": "2026-12-15T00:00:00Z", "seeded_sources": ["nodeseek_rss"], "plans": {}, "seen_feeds": {}, "semantic_seen": {}}
        st1, notes1 = vw.evaluate_diff([], alerts, st0, now_ts=1797346500.0, cooldown_minutes=60, channel_semantic_cooldown_minutes=30)
        # All 3 generic DMIT flood posts must collapse into ONE alert!
        self.assertEqual(len(notes1), 1)
        self.assertEqual(notes1[0]["vendor"], "DMIT")


if __name__ == "__main__":
    unittest.main()
