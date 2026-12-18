#!/usr/bin/env python3
"""High-availability multi-source US-West VPS restock & Christmas release monitor.

Architecture (zero third-party dependencies, Python 3.10+ stdlib only):
  - Multi-source active-active inventory failover with canonical PID merging:
      * DMIT: stock.dmitea.com + stock.qixi.me -> canonical `dmit:pid:<pid>`
      * BandwagonHost: bwh81.net (fallback bwh88.net) + stock.bwh91.com
        + stock.bwg.net/api/products (JSON) -> canonical `bwh:pid:<pid>`
      * ZgoCloud: LA AMD Optimised + Special Offer official HostBill pages
  - Public Telegram channels & community RSS firehose with strict noise filtering:
      * @DMIT_INC_CN, @BandwagonHostNews, @ZGOVPS, @hostmonit, @vpsrestock_com
      * NodeSeek RSS (https://rss.nodeseek.com/)
  - Reliability & HA primitives:
      * Windows native ROOT/CA TLS store injection (`ssl.enum_certificates`)
      * Per-source circuit breaker with automatic half-open recovery
      * Vendor-group outage self-alerting (silent failover on single-source blip)
      * Cross-source canonical dedup + cross-channel semantic dedup
      * Stale-safe single-flight lockfile + atomic state persistence
      * Zero-console-window execution under `pythonw.exe` + VetroBox `vb notify`
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
import html
import json
import os
from pathlib import Path
import re
import shutil
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET


BASE_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = BASE_DIR / "config.json"
DEFAULT_STATE_PATH = BASE_DIR / "data" / "state.json"
DEFAULT_LOCK_PATH = BASE_DIR / "data" / "watch.lock"
DEFAULT_LOG_PATH = BASE_DIR / "logs" / "watch.log"

HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.8,*/*;q=0.7",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

_STDOUT_REDIRECTED_TO_LOG = False
_SSL_CONTEXT_CACHE: ssl.SSLContext | None = None


# ---------------------------------------------------------------------------
# Filtering rules (US West China-optimized + Christmas/Special promo signals)
# ---------------------------------------------------------------------------

EXCLUDE_REGIONS_RE = re.compile(
    r"(香港|HKG|日本|东京|大阪|品川|TYO|Tokyo|Osaka|新加坡|Singapore|荷兰|DCNL|阿姆斯特丹|德国|法兰克福|Frankfurt|Falkenstein|DE\s+Frankfurt|英国|伦敦|悉尼|Sydney|DUBAI|迪拜|Racknerd|默认推送)",
    re.I,
)

DMIT_US_INCLUDE_RE = re.compile(
    r"(洛杉矶|Los\s*Angeles|LAX|圣诞|Christmas|Xmas|Pro\s+Wee|Malibu|PalmSpring|Irvine|Corona|Fontana|EB\s+Intro|EB\s+Wee)",
    re.I,
)
DMIT_EXCLUDE_RE = re.compile(r"(无优化|\.T1\.|Tier\s*1)", re.I)

BWH_INCLUDE_RE = re.compile(
    r"(DC1|DC6|DC9|DC99|Box|Plan|Special|E-commercial|ECOMMERCE|CN2\s*GIA|LOS\s*ANGELES|洛杉矶|圣诞|Christmas|Xmas|Powerbox|Minibox|Biggerbox|Megabox|SLA|FREEDOM|LIMITED)",
    re.I,
)
BWH_EXCLUDE_RE = re.compile(
    r"(香港|HONG\s*KONG|大阪|OSAKA|东京|TOKYO|新加坡|SINGAPORE|荷兰|DCNL|阿姆斯特丹|日本软银|DC39|DUBAI|迪拜|悉尼|SYDNEY|SAKURABOX|Racknerd|DMIT全系列|FMT-Minichicken|MINICHICKEN|THE\s+CHICKEN|Basic\s+\$49)",
    re.I,
)

ZGO_INCLUDE_RE = re.compile(
    r"(Los\s*Angeles|洛杉矶|Starter|Standard|Pro|Premium|Christmas|Xmas|圣诞|Optimised|9929|CMIN2|GIA)",
    re.I,
)

TARGET_VENDOR_RE = re.compile(
    r"(搬瓦工|瓦工|bwh|bandwagon|dmit|大妈|zgo|zgocloud|zgovps)",
    re.I,
)

RESTOCK_OR_PROMO_RE = re.compile(
    r"(补货|有货|放货|上新|上架|开售|开卖|圣诞|xmas|christmas|限量版|限量|闪购|促销|活动|特惠|特价|恢复库存|restock|in\s*stock|megabox|biggerbox|minibox|malibu|corona|palmspring|pro\s+wee|eb\s+wee|eb\s+intro|holiday|new\s*year|元旦)",
    re.I,
)

US_OR_FESTIVAL_HINT_RE = re.compile(
    r"(洛杉矶|美西|美国|圣何塞|LAX|DC1|DC6|DC9|DC99|Los\s*Angeles|USCA|Malibu|Corona|PalmSpring|Irvine|Fontana|Pro\s*Wee|EB\s*Wee|EB\s*Intro|BiggerBox|MegaBox|MiniBox|PowerBox|THE\s*PLAN|圣诞|Christmas|Xmas|元旦|Holiday)",
    re.I,
)

NODESEEK_TRADE_NOISE_RE = re.compile(
    r"(【\s*[出收求换拼]\s*】|^\s*[出收求换]\s*[\d一两台个份]?|出个|出一台|出了|出掉|收个|收一台|求购|求收|溢价|带原油|原油出|包push|不包push|改邮箱|中介|拼车|合租|蹲一个|借楼|出鸡|收鸡|剩余价值|明盘)",
    re.I,
)
NODESEEK_STRONG_OFFICIAL_RE = re.compile(
    r"(补货|放货|上新|上架|官网.*有货|圣诞.*款|圣诞.*活动|官方.*公告|restock)",
    re.I,
)

TG_SOLDOUT_NOISE_RE = re.compile(
    r"(★\s*暂无|暂无库存|已售罄|无货|缺货|out\s*of\s*stock|sold\s*out|补货结束)",
    re.I,
)
TG_NOC_OR_FLUFF_RE = re.compile(
    r"(抽奖|中奖者|故障|割接|观察中|已恢复|已定位|空路由|维护|maintenance|outage|incident|degraded|暂停\s*IP\s*更换|关机保护\s*IP|Official\s+X\s+Account)",
    re.I,
)


@dataclass(frozen=True)
class PlanItem:
    key: str
    vendor: str
    source: str
    name: str
    in_stock: bool
    price: str
    url: str
    extra: str = ""
    sources: tuple[str, ...] = ()


@dataclass(frozen=True)
class FeedAlert:
    key: str
    vendor: str
    source: str
    title: str
    url: str
    pub_date: str = ""
    semantic_key: str = ""


# ---------------------------------------------------------------------------
# Logging, TLS, HTTP & Locking Utilities
# ---------------------------------------------------------------------------

def ensure_stdio_for_pythonw(log_path: Path) -> None:
    """Prevent crashes when invoked via pythonw.exe where stdout/stderr are None."""
    global _STDOUT_REDIRECTED_TO_LOG
    log_path.parent.mkdir(parents=True, exist_ok=True)
    if log_path.exists() and log_path.stat().st_size > 1_048_576:
        backup = log_path.with_suffix(".log.old")
        try:
            if backup.exists():
                backup.unlink()
            log_path.rename(backup)
        except OSError:
            pass
    if sys.stdout is None or sys.stderr is None:
        fh = open(log_path, "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = fh
            _STDOUT_REDIRECTED_TO_LOG = True
        if sys.stderr is None:
            sys.stderr = fh


def log_line(msg: str, log_path: Path = DEFAULT_LOG_PATH) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass
    if not _STDOUT_REDIRECTED_TO_LOG:
        try:
            if sys.stdout is not None and not sys.stdout.closed:
                print(line)
        except Exception:
            pass


def build_ssl_context() -> ssl.SSLContext:
    """Build verified SSLContext enriched with Windows native ROOT/CA stores."""
    global _SSL_CONTEXT_CACHE
    if _SSL_CONTEXT_CACHE is not None:
        return _SSL_CONTEXT_CACHE
    ctx = ssl.create_default_context()
    if os.name == "nt" and hasattr(ssl, "enum_certificates"):
        pem_chunks: list[str] = []
        for store in ("ROOT", "CA"):
            try:
                for cert, enc, _ in ssl.enum_certificates(store):
                    if enc == "x509_asn":
                        pem_chunks.append(ssl.DER_cert_to_PEM_cert(cert))
            except Exception:
                continue
        if pem_chunks:
            try:
                ctx.load_verify_locations(cadata="\n".join(pem_chunks))
            except Exception:
                for pem in pem_chunks:
                    try:
                        ctx.load_verify_locations(cadata=pem)
                    except Exception:
                        pass
    _SSL_CONTEXT_CACHE = ctx
    return ctx


def resolve_proxy(config: dict) -> str:
    env_proxy = (
        os.environ.get("VPS_WATCH_PROXY")
        or os.environ.get("HTTPS_PROXY")
        or os.environ.get("HTTP_PROXY")
        or ""
    ).strip()
    if env_proxy:
        return env_proxy
    cfg_proxy = str(config.get("proxy") or "").strip()
    if cfg_proxy:
        return cfg_proxy
    sys_proxies = urllib.request.getproxies()
    return (sys_proxies.get("https") or sys_proxies.get("http") or "").strip()


def fetch_text(
    url: str,
    *,
    timeout: int = 12,
    fallback_urls: list[str] | None = None,
    proxy: str = "",
) -> str:
    ctx = build_ssl_context()
    https_handler = urllib.request.HTTPSHandler(context=ctx)
    openers: list[urllib.request.OpenerDirector] = []
    if proxy:
        openers.append(
            urllib.request.build_opener(
                urllib.request.ProxyHandler({"http": proxy, "https": proxy}),
                https_handler,
            )
        )
    # Direct opener (handles Clash TUN and direct CN-friendly sites)
    openers.append(urllib.request.build_opener(urllib.request.ProxyHandler({}), https_handler))

    candidates = [url] + list(fallback_urls or [])
    last_err: Exception | None = None
    for idx, target in enumerate(candidates):
        attempts = 2 if idx == 0 else 1
        for attempt in range(attempts):
            for opener in openers:
                try:
                    req = urllib.request.Request(target, headers=HTTP_HEADERS)
                    with opener.open(req, timeout=timeout) as resp:
                        raw = resp.read(650_000)
                        return raw.decode("utf-8", errors="ignore")
                except urllib.error.HTTPError as exc:
                    last_err = exc
                    if exc.code in (403, 404, 429):
                        break  # Don't hammer blocked/rate-limited endpoint
                except Exception as exc:
                    last_err = exc
            if attempt + 1 < attempts:
                time.sleep(0.8)
    assert last_err is not None
    raise last_err


def acquire_lock(lock_path: Path, stale_seconds: int = 180) -> bool:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    now = time.time()
    if lock_path.exists():
        try:
            age = now - lock_path.stat().st_mtime
            if age < stale_seconds:
                return False
            lock_path.unlink(missing_ok=True)
        except OSError:
            return False
    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(f"{os.getpid()} {int(now)}\n")
        return True
    except FileExistsError:
        return False


def release_lock(lock_path: Path) -> None:
    try:
        lock_path.unlink(missing_ok=True)
    except OSError:
        pass


def strip_tags(fragment: str) -> str:
    no_script = re.sub(r"<script\b[^>]*>.*?</script>", " ", fragment, flags=re.S | re.I)
    with_breaks = re.sub(r"<br\s*/?>", " ", no_script, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", with_breaks)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _extract_price(text: str) -> str:
    m = re.search(
        r"(\$\s*[\d.,]+(?:\s*USD)?(?:\s*/\s*(?:年|月|季|季度|Monthly|Quarterly|Semi-Annually|Annually))?)",
        text,
        re.I,
    )
    if m:
        return re.sub(r"\s+", " ", m.group(1)).strip()
    return ""


# ---------------------------------------------------------------------------
# Source Parsers (Canonical Keys for Active-Active Multi-Source Failover)
# ---------------------------------------------------------------------------

def parse_dmitea_html(page_html: str) -> list[PlanItem]:
    items: list[PlanItem] = []
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", page_html, flags=re.S | re.I)
    for row in rows[1:]:
        cells = [
            strip_tags(c)
            for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", row, flags=re.S | re.I)
        ]
        if len(cells) < 2:
            continue
        clean_name = re.sub(r"\s*PID:\s*\S+.*$", "", cells[0]).strip()
        status_text = cells[1]
        if EXCLUDE_REGIONS_RE.search(clean_name) or DMIT_EXCLUDE_RE.search(clean_name):
            continue
        if not DMIT_US_INCLUDE_RE.search(clean_name):
            continue

        hrefs = re.findall(r'href="([^"]+)"', row)
        raw_link = hrefs[0] if hrefs else "https://www.dmit.io/cart.php"
        pid_m = re.search(r"pid=(\d+)", raw_link)
        if pid_m:
            pid = pid_m.group(1)
            direct_url = f"https://www.dmit.io/cart.php?a=add&pid={pid}"
            key = f"dmit:pid:{pid}"
        else:
            direct_url = "https://www.dmit.io/cart.php"
            key = f"dmit:name:{clean_name.lower()}"

        in_stock = ("有货" in status_text or "in stock" in status_text.lower()) and (
            "无货" not in status_text and "out of stock" not in status_text.lower()
        )
        items.append(
            PlanItem(
                key=key,
                vendor="DMIT",
                source="dmit_dmitea",
                name=clean_name,
                in_stock=in_stock,
                price=_extract_price(clean_name),
                url=direct_url,
                sources=("dmit_dmitea",),
            )
        )
    return items


def parse_qixi_dmit_html(page_html: str) -> list[PlanItem]:
    """Secondary DMIT mirror (stock.qixi.me), canonicalized to `dmit:pid:<pid>`."""
    items: list[PlanItem] = []
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", page_html, flags=re.S | re.I)
    for row in rows:
        cells = [
            strip_tags(c)
            for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", row, flags=re.S | re.I)
        ]
        if len(cells) < 3 or cells[0] == "状态":
            continue
        status_text = cells[0]
        plan_name = cells[1]
        location = cells[2]
        price_col = cells[5] if len(cells) > 5 else (cells[-1] if len(cells) > 3 else "")
        combined = f"{plan_name} {location}"

        if EXCLUDE_REGIONS_RE.search(combined) or DMIT_EXCLUDE_RE.search(combined):
            continue
        if not DMIT_US_INCLUDE_RE.search(combined):
            continue

        pid_m = re.search(r"pid=(\d+)", row)
        if pid_m:
            pid = pid_m.group(1)
            key = f"dmit:pid:{pid}"
            direct_url = f"https://www.dmit.io/cart.php?a=add&pid={pid}"
        else:
            key = f"dmit:name:{plan_name.lower()}"
            direct_url = "https://www.dmit.io/cart.php"

        in_stock = ("有货" in status_text or "🟢" in status_text or "in stock" in status_text.lower()) and (
            "缺货" not in status_text and "无货" not in status_text and "🔴" not in status_text
        )
        items.append(
            PlanItem(
                key=key,
                vendor="DMIT",
                source="dmit_qixi",
                name=plan_name,
                in_stock=in_stock,
                price=_extract_price(price_col or plan_name),
                url=direct_url,
                sources=("dmit_qixi",),
            )
        )
    return items


def parse_bwh91_html(page_html: str) -> list[PlanItem]:
    items: list[PlanItem] = []
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", page_html, flags=re.S | re.I)
    for row in rows[1:]:
        cells = [
            strip_tags(c)
            for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", row, flags=re.S | re.I)
        ]
        if len(cells) < 2:
            continue
        clean_name = re.sub(r"\s*PID:\s*\S+.*$", "", cells[0]).strip()
        status_text = cells[1]
        if BWH_EXCLUDE_RE.search(clean_name):
            continue
        if not BWH_INCLUDE_RE.search(clean_name):
            continue

        hrefs = re.findall(r'href="([^"]+)"', row)
        raw_link = hrefs[0] if hrefs else "https://bwh81.net/cart.php"
        pid_m = re.search(r"pid=(\d+)", raw_link)
        if pid_m:
            pid = pid_m.group(1)
            direct_url = f"https://bwh81.net/cart.php?a=add&pid={pid}"
            key = f"bwh:pid:{pid}"
        else:
            direct_url = "https://bwh81.net/cart.php"
            key = f"bwh:name:{clean_name.lower()}"

        in_stock = ("有货" in status_text or "in stock" in status_text.lower()) and (
            "无货" not in status_text and "out of stock" not in status_text.lower()
        )
        note = "需要邀请码" if "邀请码" in clean_name else ""
        items.append(
            PlanItem(
                key=key,
                vendor="搬瓦工",
                source="bwh_bwh91",
                name=clean_name,
                in_stock=in_stock,
                price=_extract_price(clean_name),
                url=direct_url,
                extra=note,
                sources=("bwh_bwh91",),
            )
        )
    return items


def parse_bwh_official_cart_html(page_html: str) -> list[PlanItem]:
    items: list[PlanItem] = []
    blocks = re.split(r'<div\s+class="cartbox">', page_html, flags=re.I)
    for block in blocks[1:]:
        title_m = re.search(
            r"<strong>\s*(?:<nobr>)?(.*?)(?:</nobr>)?\s*</strong>",
            block,
            flags=re.S | re.I,
        )
        if not title_m:
            continue
        name = strip_tags(title_m.group(1))
        if not name or BWH_EXCLUDE_RE.search(name):
            continue
        if not re.search(
            r"(CN2\s*GIA|ECOMMERCE|LOS\s*ANGELES|BOX|PLAN|CHRISTMAS|XMAS|SPECIAL|PROMO)",
            name,
            re.I,
        ):
            continue
        if re.search(r"KVM\s+PROMO\s+V3\s*-\s*LOS\s*ANGELES\s*-\s*CN2\s+VPS$", name, re.I):
            continue

        pid_m = re.search(r"cart\.php\?a=add&(?:amp;)?pid=(\d+)", block, re.I)
        oos = bool(re.search(r"out\s+of\s+stock", block, re.I))
        has_order_btn = bool(re.search(r'value="Order Now"', block, re.I)) and bool(pid_m)
        in_stock = has_order_btn and not oos

        if pid_m:
            pid = pid_m.group(1)
            key = f"bwh:pid:{pid}"
            direct_url = f"https://bwh81.net/cart.php?a=add&pid={pid}"
        else:
            key = f"bwh:name:{name.lower()}"
            direct_url = "https://bwh81.net/cart.php"

        pricing_m = re.search(r'class="pricing[^"]*">(.*?)</td>', block, flags=re.S | re.I)
        price_str = strip_tags(pricing_m.group(1)) if pricing_m else ""

        items.append(
            PlanItem(
                key=key,
                vendor="搬瓦工",
                source="bwh_official",
                name=name,
                in_stock=in_stock,
                price=_extract_price(price_str),
                url=direct_url,
                sources=("bwh_official",),
            )
        )
    return items


def parse_bwgnet_api_json(json_text: str) -> list[PlanItem]:
    """Structured JSON API from stock.bwg.net/api/products, unified under `bwh:pid:<pid>`."""
    raw = json.loads(json_text)
    if not isinstance(raw, list):
        return []
    items: list[PlanItem] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        pid = str(entry.get("pid") or "").strip()
        name = str(entry.get("circuit_type") or "").strip()
        if not pid or not name:
            continue
        cats = entry.get("category") or []
        cat_set = {str(c).lower() for c in cats} if isinstance(cats, list) else {str(cats).lower()}
        dc = str(entry.get("datacenter") or "")

        if cat_set & {"hk", "osaka", "tokyo", "dubai", "singapore"}:
            continue
        if BWH_EXCLUDE_RE.search(name) or EXCLUDE_REGIONS_RE.search(name):
            continue
        if not (cat_set & {"cn2-gia-e", "limited", "sla"} or BWH_INCLUDE_RE.search(name + " " + dc)):
            continue

        status_val = str(entry.get("status", "0")).strip().lower()
        in_stock = status_val in ("1", "true", "in_stock", "yes")
        price_raw = str(entry.get("price") or "").strip()
        price = f"${price_raw}/年" if price_raw and not price_raw.startswith("$") else price_raw

        items.append(
            PlanItem(
                key=f"bwh:pid:{pid}",
                vendor="搬瓦工",
                source="bwh_bwgnet_api",
                name=f"搬瓦工 {name}" if "搬瓦工" not in name else name,
                in_stock=in_stock,
                price=price,
                url=f"https://bwh81.net/cart.php?a=add&pid={pid}",
                sources=("bwh_bwgnet_api",),
            )
        )
    return items


def parse_zgocloud_cart_html(page_html: str, source_name: str, page_url: str) -> list[PlanItem]:
    items: list[PlanItem] = []
    forms = re.findall(r'<form\b[^>]*class="bordered[^"]*"[^>]*>(.*?)</form>', page_html, flags=re.S | re.I)
    for idx, form in enumerate(forms):
        clean_all = strip_tags(form)
        if EXCLUDE_REGIONS_RE.search(clean_all):
            continue
        title_m = re.search(
            r"<(?:h[2345]|strong|div[^>]*title[^>]*)[^>]*>(.*?)</(?:h[2345]|strong|div)>",
            form,
            flags=re.S | re.I,
        )
        name = strip_tags(title_m.group(1)) if title_m else ""
        if not name:
            prefix = re.split(r"\b\d+\s*Cores?\b", clean_all, maxsplit=1)[0].strip()
            name = prefix[:80] if prefix else f"{source_name}-{idx + 1}"
        if EXCLUDE_REGIONS_RE.search(name):
            continue
        if source_name == "zgo_special" and not ZGO_INCLUDE_RE.search(name + " " + clean_all):
            continue

        oos = bool(re.search(r"out\s+of\s+stock", form, re.I))
        has_submit = bool(re.search(r'type="submit"|Order\s+Now|Continue|Add\s+to\s+Cart', form, re.I))
        in_stock = has_submit and not oos

        pid_m = re.search(r'name="id"\s+value="(\d+)"|action=add&(?:amp;)?id=(\d+)', form, re.I)
        pid = (pid_m.group(1) or pid_m.group(2)) if pid_m else ""
        key = f"{source_name}:{pid}" if pid else f"{source_name}:{name.lower()}"
        if source_name == "zgo_optimised" and "los angeles" not in name.lower():
            label = f"ZgoCloud LA Optimised - {name}"
        else:
            label = f"ZgoCloud {name}" if "zgo" not in name.lower() else name

        items.append(
            PlanItem(
                key=key,
                vendor="ZgoCloud",
                source=source_name,
                name=label,
                in_stock=in_stock,
                price=_extract_price(clean_all),
                url=page_url,
                sources=(source_name,),
            )
        )
    return items


# ---------------------------------------------------------------------------
# Telegram Public Channels & NodeSeek RSS Parsers
# ---------------------------------------------------------------------------

def _detect_vendor(text: str, default: str = "VPS监控") -> str:
    if re.search(r"(搬瓦工|瓦工|bwh|bandwagon)", text, re.I):
        return "搬瓦工"
    if re.search(r"(dmit|大妈)", text, re.I):
        return "DMIT"
    if re.search(r"(zgo|zgocloud|zgovps)", text, re.I):
        return "ZgoCloud"
    return default


def _semantic_key_for_channel_msg(vendor: str, text: str) -> str:
    """Compute a normalized cross-channel fingerprint so @hostmonit + @vpsrestock_com don't double-alert."""
    pid_m = re.search(r"pid=(\d+)", text, re.I)
    if pid_m:
        return f"sem:{vendor}:pid:{pid_m.group(1)}"
    tokens = re.findall(
        r"(biggerbox\s*pro|megabox\s*pro|minibox|powerbox|the\s*plan|dc6\s*plan|dc9\s*plan|pro\s*wee|eb\s*wee|eb\s*intro|malibu|palmspring|irvine|corona|fontana|lax\.[a-z0-9.]+|christmas|xmas|starter|standard)",
        text,
        re.I,
    )
    if tokens:
        norm = re.sub(r"\s+", "", tokens[0].lower())
        return f"sem:{vendor}:{norm}"
    return ""


def is_high_signal_tg_message(text: str, channel_role: str) -> bool:
    t = text.strip()
    if len(t) < 8:
        return False
    if TG_SOLDOUT_NOISE_RE.search(t) or TG_NOC_OR_FLUFF_RE.search(t):
        return False

    if channel_role in ("dmit_official", "bwh_official", "zgo_official"):
        if EXCLUDE_REGIONS_RE.search(t) and not US_OR_FESTIVAL_HINT_RE.search(t):
            return False
        return bool(RESTOCK_OR_PROMO_RE.search(t))

    # Aggregator firehose (@hostmonit, @vpsrestock_com): require target vendor + US West/festival hint
    if not TARGET_VENDOR_RE.search(t):
        return False
    if EXCLUDE_REGIONS_RE.search(t) and not US_OR_FESTIVAL_HINT_RE.search(t):
        return False
    if DMIT_EXCLUDE_RE.search(t):
        return False
    if not US_OR_FESTIVAL_HINT_RE.search(t):
        return False
    # Aggregators always post stock events, or explicit promo keywords
    return True


def parse_telegram_channel_html(
    page_html: str,
    *,
    source_name: str,
    channel: str,
    channel_role: str,
) -> list[FeedAlert]:
    alerts: list[FeedAlert] = []
    parts = re.split(r'(?=<div class="tgme_widget_message\s)', page_html)
    role_vendor = {
        "dmit_official": "DMIT",
        "bwh_official": "搬瓦工",
        "zgo_official": "ZgoCloud",
    }.get(channel_role, "VPS频道")

    for block in parts[1:]:
        post_m = re.search(r'data-post="([^"]+)"', block)
        txt_m = re.search(r'<div class="tgme_widget_message_text[^>]*>(.*?)</div>', block, flags=re.S)
        if not post_m or not txt_m:
            continue
        post_ref = post_m.group(1)  # e.g. "hostmonit/56787"
        raw_html = txt_m.group(1)
        clean_text = strip_tags(raw_html)
        if not is_high_signal_tg_message(clean_text, channel_role):
            continue

        dt_m = re.search(r'datetime="([^"]+)"', block)
        pub_date = dt_m.group(1) if dt_m else ""
        vendor = _detect_vendor(clean_text, default=role_vendor)

        # Prefer direct official checkout URL if embedded, else link straight to TG message
        url = f"https://t.me/{post_ref}"
        pid_m = re.search(r"pid=(\d+)", raw_html, re.I)
        if pid_m and vendor == "DMIT":
            url = f"https://www.dmit.io/cart.php?a=add&pid={pid_m.group(1)}"
        elif pid_m and vendor == "搬瓦工":
            url = f"https://bwh81.net/cart.php?a=add&pid={pid_m.group(1)}"
        else:
            zgo_m = re.search(r"https?://clients\.zgovps\.com/[^\s\"'<>]+", raw_html, re.I)
            if zgo_m:
                url = html.unescape(zgo_m.group(0))

        summary = clean_text[:130] + ("..." if len(clean_text) > 130 else "")
        alerts.append(
            FeedAlert(
                key=f"tg:{post_ref}",
                vendor=vendor,
                source=source_name,
                title=f"@{channel}: {summary}",
                url=url,
                pub_date=pub_date,
                semantic_key=_semantic_key_for_channel_msg(vendor, clean_text + " " + raw_html),
            )
        )
    return alerts


def is_high_signal_nodeseek_post(title: str, description: str = "") -> bool:
    t = title.strip()
    if not t:
        return False
    if not TARGET_VENDOR_RE.search(t):
        return False
    if NODESEEK_TRADE_NOISE_RE.search(t):
        return False
    if RESTOCK_OR_PROMO_RE.search(t):
        return True
    if description and NODESEEK_STRONG_OFFICIAL_RE.search(description):
        return True
    return False


def parse_nodeseek_rss(xml_text: str) -> list[FeedAlert]:
    alerts: list[FeedAlert] = []
    root = ET.fromstring(xml_text)
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        desc = strip_tags(item.findtext("description") or "")
        pub_date = (item.findtext("pubDate") or "").strip()
        if not link or not is_high_signal_nodeseek_post(title, desc):
            continue
        vendor = _detect_vendor(title, default="VPS社区")
        sem = _semantic_key_for_channel_msg(vendor, title) or f"sem:{vendor}:nodeseek_generic"
        alerts.append(
            FeedAlert(
                key=f"nodeseek:{link}",
                vendor=vendor,
                source="nodeseek_rss",
                title=title,
                url=link,
                pub_date=pub_date,
                semantic_key=sem,
            )
        )
    return alerts


# ---------------------------------------------------------------------------
# Multi-Source Canonical Merging & Circuit Breaker
# ---------------------------------------------------------------------------

SOURCE_PREFERENCE_ORDER = {
    "bwh_official": 1,
    "bwh_bwgnet_api": 2,
    "bwh_bwh91": 3,
    "dmit_dmitea": 1,
    "dmit_qixi": 2,
    "zgo_optimised": 1,
    "zgo_special": 1,
}


def merge_canonical_plans(raw_plans: list[PlanItem]) -> list[PlanItem]:
    """Merge duplicate PIDs from multiple mirrors into one canonical PlanItem.

    - Active-active failover: if ANY healthy mirror reports `in_stock=True`, merged is `True`.
    - Keeps the highest-priority source's display name / price while recording all corroborating sources.
    """
    grouped: dict[str, list[PlanItem]] = {}
    for p in raw_plans:
        grouped.setdefault(p.key, []).append(p)

    merged: list[PlanItem] = []
    for key, entries in grouped.items():
        entries_sorted = sorted(entries, key=lambda x: SOURCE_PREFERENCE_ORDER.get(x.source, 99))
        primary = entries_sorted[0]
        in_stock_sources = [e.source for e in entries_sorted if e.in_stock]
        all_sources = tuple(dict.fromkeys(s for e in entries_sorted for s in (e.sources or (e.source,))))
        best_price = next((e.price for e in entries_sorted if e.price), "")
        best_extra = next((e.extra for e in entries_sorted if e.extra), "")
        best_name = primary.name
        # Prefer richer Chinese/readable name if primary is short
        if len(best_name) < 10:
            for e in entries_sorted[1:]:
                if len(e.name) > len(best_name):
                    best_name = e.name
                    break

        merged.append(
            PlanItem(
                key=key,
                vendor=primary.vendor,
                source=",".join(in_stock_sources) if in_stock_sources else primary.source,
                name=best_name,
                in_stock=bool(in_stock_sources),
                price=best_price,
                url=primary.url,
                extra=best_extra,
                sources=all_sources,
            )
        )
    return merged


def fetch_all_sources(
    config: dict,
    state: dict,
    *,
    now_ts: float,
    ignore_circuit_breaker: bool = False,
) -> tuple[list[PlanItem], list[FeedAlert], dict[str, dict]]:
    """Concurrently poll all enabled sources with per-source circuit breaker support."""
    sources_cfg = config.get("sources", {})
    timeout = int(config.get("http_timeout_seconds", 12))
    max_workers = int(config.get("max_workers", 8))
    proxy = resolve_proxy(config)
    prev_health: dict = dict(state.get("source_health", {}))

    raw_plans: list[PlanItem] = []
    feed_alerts: list[FeedAlert] = []
    run_metrics: dict[str, dict] = {}

    active_tasks: dict[str, dict] = {}
    for name, cfg in sources_cfg.items():
        if not cfg.get("enabled", True) or not cfg.get("url"):
            continue
        sh = prev_health.get(name, {})
        open_until = float(sh.get("circuit_open_until", 0.0))
        if not ignore_circuit_breaker and open_until > now_ts:
            run_metrics[name] = {
                "ok": False,
                "skipped_circuit": True,
                "error": f"circuit open until {datetime.fromtimestamp(open_until).strftime('%H:%M:%S')}",
                "count": 0,
                "latency_ms": 0,
                "vendor_group": cfg.get("vendor_group", "other"),
            }
            continue
        active_tasks[name] = cfg

    def _run_one(name: str, cfg: dict):
        t0 = time.perf_counter()
        kind = cfg.get("kind", "")
        url = cfg["url"]
        fallbacks = list(cfg.get("fallback_urls", []))
        body = fetch_text(url, timeout=timeout, fallback_urls=fallbacks, proxy=proxy)
        ms = int((time.perf_counter() - t0) * 1000)

        if kind == "dmitea":
            return "plans", parse_dmitea_html(body), ms
        if kind == "qixi":
            return "plans", parse_qixi_dmit_html(body), ms
        if kind == "bwh91":
            return "plans", parse_bwh91_html(body), ms
        if kind == "bwh_official":
            return "plans", parse_bwh_official_cart_html(body), ms
        if kind == "bwgnet_api":
            return "plans", parse_bwgnet_api_json(body), ms
        if kind == "zgocloud":
            return "plans", parse_zgocloud_cart_html(body, name, url), ms
        if kind == "telegram":
            return (
                "feed",
                parse_telegram_channel_html(
                    body,
                    source_name=name,
                    channel=str(cfg.get("channel") or name),
                    channel_role=str(cfg.get("channel_role") or "aggregator"),
                ),
                ms,
            )
        if kind == "nodeseek_rss":
            return "feed", parse_nodeseek_rss(body), ms
        return "plans", [], ms

    with ThreadPoolExecutor(max_workers=max(1, min(max_workers, len(active_tasks) or 1))) as pool:
        fut_map = {pool.submit(_run_one, name, cfg): (name, cfg) for name, cfg in active_tasks.items()}
        for fut in as_completed(fut_map):
            name, cfg = fut_map[fut]
            vg = cfg.get("vendor_group", "other")
            try:
                kind, data, ms = fut.result()
                if kind == "plans":
                    raw_plans.extend(data)
                else:
                    feed_alerts.extend(data)
                run_metrics[name] = {
                    "ok": True,
                    "skipped_circuit": False,
                    "error": "",
                    "count": len(data),
                    "latency_ms": ms,
                    "vendor_group": vg,
                }
            except Exception as exc:
                run_metrics[name] = {
                    "ok": False,
                    "skipped_circuit": False,
                    "error": f"{type(exc).__name__}: {exc}",
                    "count": 0,
                    "latency_ms": 0,
                    "vendor_group": vg,
                }

    return merge_canonical_plans(raw_plans), feed_alerts, run_metrics


# ---------------------------------------------------------------------------
# State Transition, Dedup, Circuit-Breaker & Vendor-Outage Health Engine
# ---------------------------------------------------------------------------

def _is_stale_iso_datetime(iso_str: str, now_ts: float, max_age_hours: int) -> bool:
    if not iso_str or max_age_hours <= 0:
        return False
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (now_ts - dt.timestamp()) > max_age_hours * 3600
    except Exception:
        return False


def evaluate_diff(
    plans: list[PlanItem],
    feed_alerts: list[FeedAlert],
    state: dict,
    *,
    now_ts: float,
    cooldown_minutes: int,
    channel_semantic_cooldown_minutes: int = 30,
    max_feed_age_hours: int = 24,
    run_metrics: dict[str, dict] | None = None,
    circuit_breaker_threshold: int = 3,
    circuit_breaker_minutes: int = 15,
    health_alert_cooldown_minutes: int = 120,
    seed_only: bool = False,
) -> tuple[dict, list[dict]]:
    """Compute next state and notifications. Preserves unseen/failed sources safely."""
    prev_plans: dict = dict(state.get("plans", {}))
    seen_feeds: dict = dict(state.get("seen_feeds", state.get("seen_rss", {})))
    semantic_seen: dict = dict(state.get("semantic_seen", {}))
    prev_health: dict = dict(state.get("source_health", {}))
    group_alert_ts: dict = dict(state.get("vendor_health_alert_ts", {}))
    alert_history: list = list(state.get("recent_alerts", []))
    seeded_sources: set[str] = set(state.get("seeded_sources", []))
    # Treat schema mismatch as full re-seed to avoid migration alert storms
    if state.get("initialized_at") and int(state.get("schema_version", 1)) < 2:
        seed_only = True

    cooldown_sec = max(60, cooldown_minutes * 60)
    sem_cooldown_sec = max(60, channel_semantic_cooldown_minutes * 60)
    health_cooldown_sec = max(300, health_alert_cooldown_minutes * 60)

    notifications: list[dict] = []
    next_plans = dict(prev_plans)

    # 1. Canonical Inventory Transitions (Active-Active Merged)
    for item in plans:
        prev = prev_plans.get(item.key)
        last_alert_ts = float(prev.get("last_alert_ts", 0)) if prev else 0.0
        was_in_stock = bool(prev.get("in_stock", False)) if prev else None
        item_srcs = set(item.sources or [s for s in item.source.split(",") if s])
        is_new_unseeded_source = bool(seeded_sources) and bool(item_srcs) and item_srcs.isdisjoint(seeded_sources)

        should_alert = False
        reason = ""
        if not seed_only and not is_new_unseeded_source and item.in_stock:
            if prev is None:
                should_alert = True
                reason = "新品上架"
            elif was_in_stock is False and (last_alert_ts <= 0 or (now_ts - last_alert_ts) >= cooldown_sec):
                should_alert = True
                reason = "补货有货"

        if should_alert:
            last_alert_ts = now_ts
            note_suffix = f" ({item.extra})" if (item.extra and item.extra not in item.name) else ""
            price_part = f" | {item.price}" if (item.price and item.price not in item.name) else ""
            src_count = len([s for s in item.source.split(",") if s])
            corroborated = f" [{src_count}源确认]" if src_count >= 2 else ""
            title = f"{item.vendor} {reason}{corroborated}"
            msg = f"{item.name}{price_part}{note_suffix} — 直达: {item.url}"
            evt = {
                "ts": datetime.fromtimestamp(now_ts).strftime("%Y-%m-%d %H:%M:%S"),
                "level": "critical",
                "vendor": item.vendor,
                "title": title,
                "message": msg,
                "key": item.key,
                "url": item.url,
            }
            notifications.append(evt)
            alert_history.append(evt)

        next_plans[item.key] = {
            **asdict(item),
            "sources": list(item.sources),
            "last_seen_ts": now_ts,
            "last_alert_ts": last_alert_ts,
        }

    # 2. Telegram Channels & NodeSeek RSS (with Per-Source Auto-Seed, Freshness & Semantic Dedup)
    for post in feed_alerts:
        if post.key in seen_feeds:
            continue
        seen_feeds[post.key] = {
            "title": post.title,
            "url": post.url,
            "source": post.source,
            "ts": now_ts,
        }
        source_unseeded = bool(seeded_sources) and (post.source not in seeded_sources)
        is_stale = post.source.startswith("tg_") and _is_stale_iso_datetime(post.pub_date, now_ts, max_feed_age_hours)
        if seed_only or source_unseeded or is_stale:
            if post.semantic_key:
                semantic_seen[post.semantic_key] = now_ts
            continue

        # Cross-channel semantic dedup: if another channel/inventory already alerted this same plan recently
        if post.semantic_key:
            prev_sem_ts = float(semantic_seen.get(post.semantic_key, 0.0))
            if prev_sem_ts > 0 and (now_ts - prev_sem_ts) < sem_cooldown_sec:
                continue
            semantic_seen[post.semantic_key] = now_ts

        level = "critical" if post.source.startswith("tg_") else "warn"
        evt = {
            "ts": datetime.fromtimestamp(now_ts).strftime("%Y-%m-%d %H:%M:%S"),
            "level": level,
            "vendor": post.vendor,
            "title": f"频道速报 · {post.vendor}",
            "message": f"{post.title} — {post.url}",
            "key": post.key,
            "url": post.url,
        }
        notifications.append(evt)
        alert_history.append(evt)

    # 3. Per-Source Circuit Breaker & Vendor-Wide Outage Self-Alerting
    next_health = dict(prev_health)
    if run_metrics:
        vendor_groups: dict[str, list[tuple[str, dict]]] = {}
        for src_name, m in run_metrics.items():
            old = dict(prev_health.get(src_name, {}))
            if m.get("ok"):
                entry = {
                    "ok": True,
                    "consecutive_failures": 0,
                    "circuit_open_until": 0.0,
                    "last_ok_ts": now_ts,
                    "last_error": "",
                    "last_count": m.get("count", 0),
                    "last_latency_ms": m.get("latency_ms", 0),
                    "vendor_group": m.get("vendor_group", "other"),
                }
            elif m.get("skipped_circuit"):
                entry = {
                    **old,
                    "ok": False,
                    "last_error": m.get("error", "circuit open"),
                    "vendor_group": m.get("vendor_group", old.get("vendor_group", "other")),
                }
            else:
                fails = int(old.get("consecutive_failures", 0)) + 1
                open_until = float(old.get("circuit_open_until", 0.0))
                if fails >= circuit_breaker_threshold:
                    open_until = now_ts + circuit_breaker_minutes * 60
                entry = {
                    "ok": False,
                    "consecutive_failures": fails,
                    "circuit_open_until": open_until,
                    "last_ok_ts": float(old.get("last_ok_ts", 0.0)),
                    "last_error": m.get("error", ""),
                    "last_count": 0,
                    "last_latency_ms": 0,
                    "vendor_group": m.get("vendor_group", "other"),
                }
            next_health[src_name] = entry
            vendor_groups.setdefault(entry["vendor_group"], []).append((src_name, entry))

        # Only alert when an ENTIRE vendor group has zero healthy mirrors AND all failed >= threshold
        if not seed_only:
            for vg, members in vendor_groups.items():
                if vg in ("TG频道", "社区RSS"):
                    # Alert TG group only if ALL TG channels fail simultaneously
                    if len(members) < 2:
                        continue
                all_down = all(
                    (not e.get("ok")) and int(e.get("consecutive_failures", 0)) >= circuit_breaker_threshold
                    for _, e in members
                )
                if all_down:
                    last_ga = float(group_alert_ts.get(vg, 0.0))
                    if last_ga <= 0 or (now_ts - last_ga) >= health_cooldown_sec:
                        group_alert_ts[vg] = now_ts
                        names = ", ".join(n for n, _ in members)
                        evt = {
                            "ts": datetime.fromtimestamp(now_ts).strftime("%Y-%m-%d %H:%M:%S"),
                            "level": "warn",
                            "title": f"监控源异常 · {vg} 全源离线",
                            "message": f"{vg} 全部镜像源连续失败({names})，已触发熔断降级并将自动重试，请检查网络或运行 doctor。",
                            "key": f"health:{vg}",
                            "url": "",
                        }
                        notifications.append(evt)
                        alert_history.append(evt)

    # Prune old feed/semantic records (> 14 days) so state.json stays compact
    cutoff = now_ts - 14 * 86400
    seen_feeds = {k: v for k, v in seen_feeds.items() if float(v.get("ts", now_ts)) >= cutoff}
    semantic_seen = {k: v for k, v in semantic_seen.items() if float(v) >= cutoff}

    if run_metrics:
        for src_name, m in run_metrics.items():
            if m.get("ok"):
                seeded_sources.add(src_name)
    else:
        for item in plans:
            for s in (item.sources or (item.source,)):
                if s:
                    seeded_sources.add(s)
        for post in feed_alerts:
            if post.source:
                seeded_sources.add(post.source)

    next_state = {
        "schema_version": 2,
        "initialized_at": state.get("initialized_at") or datetime.now(timezone.utc).isoformat(),
        "last_run_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "seeded_sources": sorted(seeded_sources),
        "plans": next_plans,
        "seen_feeds": seen_feeds,
        "semantic_seen": semantic_seen,
        "source_health": next_health,
        "vendor_health_alert_ts": group_alert_ts,
        "recent_alerts": alert_history[-40:],
    }
    return next_state, notifications


# ---------------------------------------------------------------------------
# Persistence & VetroBox Notification
# ---------------------------------------------------------------------------

def load_json(path: Path, default: dict) -> dict:
    if not path.exists():
        return json.loads(json.dumps(default))
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return json.loads(json.dumps(default))


def save_json_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def find_vb_executable() -> str | None:
    found = shutil.which("vb") or shutil.which("vetrobox")
    if found:
        return found
    candidate = Path.home() / "AppData" / "Local" / "whiteboxlab" / "VetroBox" / "data" / "bin" / "vb.exe"
    if candidate.exists():
        return str(candidate)
    return None


def send_vetrobox_notify(
    title: str,
    message: str,
    level: str = "critical",
    agent: str = "antigravity",
) -> tuple[bool, str]:
    vb = find_vb_executable()
    if not vb:
        return False, "vb executable not found in PATH"
    cmd = [vb, "--agent", agent, "notify", message, "--title", title, "--level", level, "--json"]
    kwargs: dict = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": 15,
    }
    if os.name == "nt":
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    try:
        proc = subprocess.run(cmd, **kwargs)
        if proc.returncode == 0:
            return True, proc.stdout.strip()
        return False, (proc.stderr or proc.stdout).strip()
    except Exception as exc:
        return False, str(exc)


# ---------------------------------------------------------------------------
# CLI Commands
# ---------------------------------------------------------------------------

def cmd_init(config: dict, state_path: Path, log_path: Path) -> int:
    now_ts = time.time()
    plans, feed_alerts, metrics = fetch_all_sources(config, {}, now_ts=now_ts, ignore_circuit_breaker=True)
    next_state, _ = evaluate_diff(
        plans,
        feed_alerts,
        {},
        now_ts=now_ts,
        cooldown_minutes=int(config.get("cooldown_minutes", 60)),
        channel_semantic_cooldown_minutes=int(config.get("channel_semantic_cooldown_minutes", 30)),
        max_feed_age_hours=int(config.get("max_feed_age_hours", 24)),
        run_metrics=metrics,
        circuit_breaker_threshold=int(config.get("circuit_breaker_threshold", 3)),
        circuit_breaker_minutes=int(config.get("circuit_breaker_minutes", 15)),
        health_alert_cooldown_minutes=int(config.get("health_alert_cooldown_minutes", 120)),
        seed_only=True,
    )
    save_json_atomic(state_path, next_state)
    ok_src = sum(1 for m in metrics.values() if m["ok"])
    in_stock = sum(1 for p in plans if p.in_stock)
    log_line(
        f"INIT ok: sources={ok_src}/{len(metrics)}, canonical_plans={len(plans)} "
        f"(in={in_stock}, oos={len(plans)-in_stock}), feed_seeded={len(feed_alerts)}",
        log_path,
    )
    for name, m in sorted(metrics.items()):
        if not m["ok"]:
            log_line(f"  source error [{name}]: {m['error']}", log_path)
    return 0


def cmd_check(
    config: dict,
    state_path: Path,
    lock_path: Path,
    log_path: Path,
    dry_run: bool = False,
    sink: str = "auto",
    json_out: bool = False,
) -> int:
    if not dry_run and not acquire_lock(lock_path):
        if json_out:
            print(json.dumps({"ok": True, "skipped": True, "reason": "lock_held", "alerts": []}, ensure_ascii=False))
        else:
            log_line("CHECK skipped: another instance holds watch.lock", log_path)
        return 0
    try:
        state = load_json(state_path, {})
        seed_only = not bool(state.get("initialized_at"))
        now_ts = time.time()
        plans, feed_alerts, metrics = fetch_all_sources(config, state, now_ts=now_ts)
        next_state, notifications = evaluate_diff(
            plans,
            feed_alerts,
            state,
            now_ts=now_ts,
            cooldown_minutes=int(config.get("cooldown_minutes", 60)),
            channel_semantic_cooldown_minutes=int(config.get("channel_semantic_cooldown_minutes", 30)),
            max_feed_age_hours=int(config.get("max_feed_age_hours", 24)),
            run_metrics=metrics,
            circuit_breaker_threshold=int(config.get("circuit_breaker_threshold", 3)),
            circuit_breaker_minutes=int(config.get("circuit_breaker_minutes", 15)),
            health_alert_cooldown_minutes=int(config.get("health_alert_cooldown_minutes", 120)),
            seed_only=seed_only,
        )
        if not dry_run:
            save_json_atomic(state_path, next_state)

        effective_sink = sink
        if effective_sink == "auto":
            effective_sink = "vetrobox" if find_vb_executable() else "stdout"

        agent = str(config.get("notify_agent", "antigravity"))
        sent = 0
        for evt in notifications:
            if dry_run:
                if not json_out:
                    log_line(f"[DRY-RUN] {evt['level']} | {evt['title']} | {evt['message']}", log_path)
                continue
            if effective_sink in ("vetrobox", "both"):
                ok, detail = send_vetrobox_notify(evt["title"], evt["message"], level=evt["level"], agent=agent)
                if ok:
                    sent += 1
                    log_line(f"NOTIFY sent: {evt['title']} | {evt['message']}", log_path)
                else:
                    log_line(f"NOTIFY failed: {evt['title']} | {detail}", log_path)
            if effective_sink in ("stdout", "both") and not json_out:
                sent += 1
                log_line(f"ALERT [{evt['level']}] {evt['title']} | {evt['message']}", log_path)

        ok_src = sum(1 for m in metrics.values() if m["ok"])
        err_src = sum(1 for m in metrics.values() if not m["ok"])
        in_stock = sum(1 for p in plans if p.in_stock)
        mode = "SEED" if seed_only else ("DRY" if dry_run else "CHECK")
        summary_line = (
            f"{mode} done: sources={ok_src}/{len(metrics)} (err={err_src}), "
            f"plans={len(plans)} (in={in_stock}, oos={len(plans)-in_stock}), "
            f"alerts={len(notifications)} (sent={sent})"
        )
        if json_out:
            ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            try:
                log_path.parent.mkdir(parents=True, exist_ok=True)
                with open(log_path, "a", encoding="utf-8") as fh:
                    fh.write(f"[{ts}] {summary_line}\n")
            except OSError:
                pass
            print(
                json.dumps(
                    {
                        "ok": True,
                        "mode": mode,
                        "sources_ok": ok_src,
                        "sources_total": len(metrics),
                        "sources_err": err_src,
                        "plans_total": len(plans),
                        "plans_in_stock": in_stock,
                        "plans_oos": len(plans) - in_stock,
                        "alerts": notifications,
                    },
                    ensure_ascii=False,
                )
            )
        else:
            log_line(summary_line, log_path)
            for name, m in sorted(metrics.items()):
                if not m["ok"]:
                    log_line(f"  source warn [{name}]: {m['error']}", log_path)
        return 0
    finally:
        if not dry_run:
            release_lock(lock_path)


def cmd_status(state_path: Path) -> int:
    state = load_json(state_path, {})
    if not state.get("initialized_at"):
        print("尚未初始化，请先运行: uv run --no-project python vps_watch.py init")
        return 1
    plans = list(state.get("plans", {}).values())
    health = state.get("source_health", {})
    ok_src = sum(1 for h in health.values() if h.get("ok"))
    print(f"上次检查: {state.get('last_run_at', '-')}")
    print(f"数据源健康: {ok_src}/{len(health)} 正常")
    print(
        f"监控套餐(已去重归并): {len(plans)} "
        f"(有货 {sum(1 for p in plans if p['in_stock'])} / 无货 {sum(1 for p in plans if not p['in_stock'])})"
    )

    print("\n--- 多路数据源状态 ---")
    for name, h in sorted(health.items(), key=lambda kv: (kv[1].get("vendor_group", ""), kv[0])):
        flag = "[OK] " if h.get("ok") else "[ERR]"
        vg = h.get("vendor_group", "-")
        extra = (
            f"{h.get('last_count', 0)}条 | {h.get('last_latency_ms', 0)}ms"
            if h.get("ok")
            else f"连败{h.get('consecutive_failures', 0)}次 | {h.get('last_error', '')[:60]}"
        )
        print(f"  {flag} [{vg:7s}] {name:16s} -> {extra}")

    print("\n--- 重点无货待补美西套餐 ---")
    oos_plans = [p for p in plans if not p["in_stock"]]
    for p in sorted(oos_plans, key=lambda x: (x["vendor"], x["name"])):
        price = f" {p['price']}" if (p.get("price") and p["price"] not in p["name"]) else ""
        srcs = p.get("sources") or [p.get("source", "")]
        mirror_tag = f" ({len(srcs)}源)" if len(srcs) >= 2 else ""
        print(f"  [无货] [{p['vendor']}] {p['name']}{price}{mirror_tag}")

    recent = state.get("recent_alerts") or []
    if recent:
        print("\n--- 最近提醒记录 ---")
        for a in recent[-6:]:
            print(f"  {a['ts']} | {a['title']} | {a['message']}")
    return 0


def cmd_doctor(config: dict) -> int:
    print("=== VPS Watch 全链路体检 (Doctor) ===")
    vb = find_vb_executable()
    print(f"VetroBox CLI: {'OK -> ' + vb if vb else 'MISSING (未找到 vb.exe)'}")
    proxy = resolve_proxy(config)
    print(f"代理配置: {proxy if proxy else '直连/系统TUN'}")
    t0 = time.perf_counter()
    plans, feeds, metrics = fetch_all_sources(config, {}, now_ts=time.time(), ignore_circuit_breaker=True)
    elapsed = int((time.perf_counter() - t0) * 1000)

    by_group: dict[str, list[bool]] = {}
    for name, m in sorted(metrics.items(), key=lambda kv: (kv[1]["vendor_group"], kv[0])):
        by_group.setdefault(m["vendor_group"], []).append(m["ok"])
        mark = "OK " if m["ok"] else "ERR"
        detail = f"parsed={m['count']:2d} | {m['latency_ms']:4d}ms" if m["ok"] else m["error"][:75]
        print(f"  [{mark}] [{m['vendor_group']:7s}] {name:16s} | {detail}")

    print(f"\n总耗时: {elapsed}ms | 归并后美西套餐: {len(plans)} | 命中情报流: {len(feeds)}")
    degraded_groups = [vg for vg, vals in by_group.items() if not any(vals)]
    if degraded_groups:
        print(f"警告：以下厂商分组无可用源 -> {degraded_groups}")
        return 1
    print("容灾判定: 所有厂商分组均有可用健康源 (PASS)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HA multi-source US-West VPS restock & Christmas monitor")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE_PATH)
    parser.add_argument("--lock", type=Path, default=DEFAULT_LOCK_PATH)
    parser.add_argument("--log", type=Path, default=DEFAULT_LOG_PATH)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="Seed baseline state from all live sources without alerting")
    p_check = sub.add_parser("check", help="Run one check cycle and emit alerts")
    p_check.add_argument("--dry-run", action="store_true", help="Do not persist state or notify")
    p_check.add_argument(
        "--sink",
        choices=("auto", "vetrobox", "stdout", "both"),
        default="auto",
        help="Alert sink (auto uses VetroBox if vb is installed, else stdout)",
    )
    p_check.add_argument("--json", dest="json_out", action="store_true", help="Emit machine-readable JSON to stdout")
    sub.add_parser("status", help="Show multi-source health, tracked plans, and recent alerts")
    sub.add_parser("doctor", help="Run live end-to-end diagnostics on all sources and VetroBox")
    sub.add_parser("test-notify", help="Send a test alert via VetroBox")

    args = parser.parse_args(argv)
    ensure_stdio_for_pythonw(args.log)
    config = load_json(args.config, {})

    if args.cmd == "init":
        return cmd_init(config, args.state, args.log)
    if args.cmd == "check":
        return cmd_check(
            config,
            args.state,
            args.lock,
            args.log,
            dry_run=args.dry_run,
            sink=args.sink,
            json_out=args.json_out,
        )
    if args.cmd == "status":
        return cmd_status(args.state)
    if args.cmd == "doctor":
        return cmd_doctor(config)
    if args.cmd == "test-notify":
        ok, detail = send_vetrobox_notify(
            "VPS 多路容灾监控已升级",
            "13 路源（搬瓦工3源 + DMIT2源 + ZgoCloud2源 + 5个公开TG频道 + NodeSeek RSS）已全通并接入 VetroBox 提醒。",
            level="info",
            agent=str(config.get("notify_agent", "antigravity")),
        )
        print("OK" if ok else f"FAIL: {detail}")
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
