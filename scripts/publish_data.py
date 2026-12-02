"""Validate oil prices and publish the dashboard and any local design previews."""
import argparse
import json
import math
import os
import re
import tempfile
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "design-demos"
PAGE = DEMO / "加油计算器.html"
INDEX = ROOT / "index.html"
GALLERY = ROOT / "三案预览.html"
GRADES = {"92", "95"}


def read_record(name):
    return json.loads((ROOT / "data" / (name + ".json")).read_text())


def require(condition, message):
    if not condition:
        raise ValueError(message)


def web_url(url):
    require(isinstance(url, str) and urlsplit(url).scheme == "https" and urlsplit(url).hostname, f"来源链接无效 {url}")


def build_snapshot():
    market, retail, forecast = [read_record(key) for key in ("market", "retail", "forecast")]
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    verified = date.fromisoformat(retail["checkedOn"])
    effective = date.fromisoformat(retail["effectiveOn"])
    require(effective <= verified <= today, "广东价表日期无效")
    require(set(retail["current"]) == GRADES, "缺少广东汽油标号")
    require(all(type(c) is int and c > 0 for c in retail["current"].values()), "广东限价须为每升整数分")
    web_url(retail["url"])
    if retail.get("tableCopy"):
        web_url(retail["tableCopy"]["url"])
    if retail["nextWindow"]:
        require(effective <= date.fromisoformat(retail["nextWindow"]), "下次窗口早于现价生效日")
        web_url(retail["windowUrl"])
    require(set(market["market"]) == {"brent", "wti"} and market["kind"] == "期货结算价", "国际报价口径不完整")
    for code, item in market["market"].items():
        observed = date.fromisoformat(item["date"])
        require(observed <= today and item["contract"] and item["source"], f"{code} 日期或合约缺失")
        web_url(item["url"])
        price, change, percent = (item[k] for k in ("price", "change", "percent"))
        require(all(math.isfinite(v) for v in (price,change,percent)), f"{code} 价格异常")
        previous = item["previousSettlement"]
        require(abs(previous + change - price) < .011 and previous != 0, f"{code} 同合约涨跌不一致")
        require(abs(change / abs(previous) * 100 - percent) <= .021, f"{code} 涨跌幅不一致")
        history = item["history"]
        if history:
            web_url(item["historyUrl"])
            days = [date.fromisoformat(h["date"]) for h in history]
            require(days == sorted(set(days)) and days[-1] == observed, f"{code} 历史日期无效")
            require(all(math.isfinite(h["price"]) for h in history), f"{code} 历史价格无效")
            require(abs(history[-1]["price"] - price) < .005, f"{code} 走势端点与结算价不一致")
    if forecast:
        published = date.fromisoformat(forecast["published"])
        window = date.fromisoformat(forecast["target"])
        require(published <= today and published <= window and forecast["source"] and forecast["method"], "估算缺少有效日期或方法")
        web_url(forecast["url"])
        for url in forecast.get("extraUrls", []):
            web_url(url)
        require(set(forecast["delta"]) == GRADES and all(v is None or type(v) is int for v in forecast["delta"].values()), "预估调幅须为整数分或 null")
        for grade, delta in forecast["delta"].items():
            require(delta is None or retail["current"][grade] + delta > 0, "预计油价无效")
    return {"verifiedOn":retail["checkedOn"],"market":market,"retail":retail,"forecast":forecast}


def embed(html, block, data):
    tag = f'<script type="application/json" id="{block}">'
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace("<", r"\u003c")
    updated, count = re.subn(re.escape(tag) + r".*?</script>", lambda _: tag + payload + "</script>", html, flags=re.S)
    require(count == 1, f"找不到唯一的数据块 {block}")
    return updated


def write_if_changed(path, content):
    if path.exists() and path.read_text() == content:
        return
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(content)
            f.flush()
            os.fchmod(f.fileno(), (path.stat().st_mode & 0o777) if path.exists() else 0o644)
            os.fsync(f.fileno())
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Verify the existing rendered snapshots without writing")
    args = parser.parse_args()
    snapshot = build_snapshot()
    source = PAGE if PAGE.is_file() else INDEX
    require(source.is_file(), "缺少首页 index.html 或计算器模板")
    page = embed(source.read_text(), "verified-data", snapshot)
    live_data = "window.dispatchEvent(new CustomEvent('guangdong-oil-data',{detail:" + json.dumps(snapshot, ensure_ascii=False, allow_nan=False, separators=(",",":")) + "}));\n"
    outputs = [(INDEX, page), (ROOT / "data" / "current.js", live_data)]
    if PAGE.is_file():
        outputs.append((PAGE, page))
    if GALLERY.is_file():
        designs = [(DEMO / (title + ".html")).read_text() for title in ("行情台", "调价周期")] + [page]
        outputs.append((GALLERY, embed(GALLERY.read_text(), "designs", designs)))
    for path, rendered in outputs:
        if args.check:
            require(path.is_file() and path.read_text() == rendered, f"尚未发布 {path.name}")
        else:
            write_if_changed(path, rendered)
    print(f'{snapshot["verifiedOn"]} 核对的行情、广东限价与调价预估已通过校验。')


if __name__ == "__main__":
    main()
