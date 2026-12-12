"""API และหน้าเว็บจัด Tier หุ้นจากราคาย้อนหลัง

ติดตั้ง:  pip install yfinance
รัน:      python stock_tier_api.py
หน้าเว็บ: http://127.0.0.1:8000
API:      http://127.0.0.1:8000/api/tier?symbols=PTT.BK,AOT.BK,AAPL

ราคามาจาก Yahoo Finance ผ่านไลบรารี yfinance (ไม่ใช่บริการทางการ อาจล่าช้าหรือใช้ไม่ได้บางช่วง)
หุ้นไทยเติม .BK ท้ายชื่อ  สัญญาณมาจากกฎทางเทคนิคอย่างง่าย ไม่ใช่คำแนะนำการลงทุน
"""
import html
import json
import os
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

DEFAULT = "PTT.BK,AOT.BK,CPALL.BK,ADVANC.BK,KBANK.BK,BDMS.BK,SCC.BK,GULF.BK"
CACHE, CACHE_SECONDS = {}, 900


def sma(values, n):
    return sum(values[-n:]) / n


def rsi(closes, n=14):
    """RSI แบบ Wilder"""
    changes = [b - a for a, b in zip(closes, closes[1:])]
    gain = sum(max(c, 0) for c in changes[:n]) / n
    loss = sum(max(-c, 0) for c in changes[:n]) / n
    for c in changes[n:]:
        gain = (gain * (n - 1) + max(c, 0)) / n
        loss = (loss * (n - 1) + max(-c, 0)) / n
    if loss == 0:
        return 100.0 if gain else 50.0
    return 100 - 100 / (1 + gain / loss)


def atr(highs, lows, closes, n=14):
    """ช่วงแกว่งเฉลี่ยต่อวัน ใช้วางจุดตัดขาดทุน"""
    ranges = [max(h - l, abs(h - p), abs(l - p))
              for h, l, p in zip(highs[1:], lows[1:], closes[:-1])]
    return sum(ranges[-n:]) / n


def analyze(closes, highs, lows):
    if len(closes) < 200:
        raise ValueError("ข้อมูลราคาน้อยกว่า 200 วัน")
    price, s20, s50, s200 = closes[-1], sma(closes, 20), sma(closes, 50), sma(closes, 200)
    r, a = rsi(closes), atr(highs, lows, closes)
    ret3m = (price / closes[-64] - 1) * 100

    score = (25 * (price > s50) + 25 * (s50 > s200) + 15 * (price > s20)
             + 15 * (45 <= r <= 70) + 20 * (ret3m > 0))
    tier = "S" if score >= 85 else "A" if score >= 70 else "B" if score >= 50 else "C" if score >= 30 else "D"

    if price < s50:
        signal, why = "ควรออก / เลี่ยง", "ราคาต่ำกว่าเส้นเฉลี่ย 50 วัน"
    elif s50 > s200 and r > 70:
        signal, why = "รอย่อ", "ขาขึ้นแต่ RSI สูงกว่า 70"
    elif s50 > s200 and price > s20 and 40 <= r <= 70:
        signal, why = "เข้าได้", "ขาขึ้น ราคาเหนือเส้น 20 วัน และ RSI ไม่ร้อนเกิน"
    else:
        signal, why = "รอ", "แนวโน้มยังไม่ครบเงื่อนไข"

    result = {"price": round(price, 2), "score": score, "tier": tier, "signal": signal,
              "reason": why, "rsi": round(r, 1), "sma20": round(s20, 2), "sma50": round(s50, 2),
              "sma200": round(s200, 2), "return_3m_pct": round(ret3m, 1)}
    if signal == "เข้าได้":
        result["stop"] = round(price - 2 * a, 2)
        result["target"] = round(price + 4 * a, 2)
    return result


def fetch(symbol):
    hit = CACHE.get(symbol)
    if hit and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1]
    import yfinance as yf
    df = yf.Ticker(symbol).history(period="2y", auto_adjust=True).dropna(subset=["Close", "High", "Low"])
    if df.empty:
        raise ValueError("ไม่พบข้อมูล ตรวจชื่อหุ้น หรือลองใหม่ภายหลัง")
    result = analyze(df["Close"].tolist(), df["High"].tolist(), df["Low"].tolist())
    result = {"symbol": symbol, "date": df.index[-1].strftime("%Y-%m-%d"), **result}
    CACHE[symbol] = (time.time(), result)
    return result


def tier_list(text):
    symbols = list(dict.fromkeys(s.strip().upper() for s in text.split(",") if s.strip()))[:30]
    rows, errors = [], []
    for s in symbols:
        try:
            if not re.fullmatch(r"[A-Z0-9.\-^=&]{1,15}", s):
                raise ValueError("ชื่อหุ้นไม่ถูกต้อง")
            rows.append(fetch(s))
        except Exception as e:
            errors.append({"symbol": s, "error": str(e)})
    rows.sort(key=lambda x: (-x["score"], -x["return_3m_pct"]))
    return {"stocks": rows, "errors": errors}


def page(text):
    data, e = tier_list(text), html.escape
    blocks = ""
    for t in "SABCD":
        cards = "".join(
            f"<li><b>{e(x['symbol'])}</b> {x['price']:,} · <strong>{x['signal']}</strong><br>"
            f"<small>{x['reason']} · คะแนน {x['score']} · RSI {x['rsi']} · 3 เดือน {x['return_3m_pct']:+}% · ณ {x['date']}"
            + (f"<br>ตัดขาดทุน {x['stop']:,} · เป้าขาย {x['target']:,}" if "stop" in x else "")
            + "</small></li>"
            for x in data["stocks"] if x["tier"] == t)
        blocks += f"<section><h2 class='{t}'>{t}</h2><ul>{cards or '<li>—</li>'}</ul></section>"
    errors = "".join(f"<p>{e(x['symbol'])}: {e(x['error'])}</p>" for x in data["errors"])
    return f"""<!doctype html><html lang="th"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Tier list หุ้น</title>
<style>body{{font-family:system-ui,sans-serif;max-width:720px;margin:auto;padding:16px}}
form{{display:flex;gap:8px}}input{{flex:1;min-width:0;padding:8px}}
section{{display:flex;gap:12px;border-top:1px solid #ccc;padding:8px 0}}
h2{{width:48px;height:48px;text-align:center;line-height:48px;margin:0;border-radius:8px;color:#fff;background:#666}}
.S{{background:#0f7a4f}}.A{{background:#3d8b37}}.B{{background:#8a6d00}}.C{{background:#b35c00}}.D{{background:#bd2f3c}}
ul{{list-style:none;margin:0;padding:0;flex:1}}li{{margin-bottom:8px}}</style>
<h1>Tier list หุ้น</h1>
<form><input name="symbols" value="{e(text)}"><button>จัดอันดับ</button></form>
{errors}{blocks}
<p><small>สัญญาณจากกฎทางเทคนิคอย่างง่าย ยังไม่ได้ทดสอบย้อนหลัง ไม่ใช่คำแนะนำการลงทุน</small></p></html>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlparse(self.path)
        text = parse_qs(url.query).get("symbols", [DEFAULT])[0]
        if url.path == "/api/tier":
            body, kind = json.dumps(tier_list(text), ensure_ascii=False), "application/json"
        elif url.path == "/":
            body, kind = page(text), "text/html"
        else:
            return self.send_error(404)
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    # โฮสต์ออนไลน์จะกำหนด PORT ให้ ถ้ารันในเครื่องจะเปิดเฉพาะเครื่องตัวเอง
    port = os.environ.get("PORT")
    print(f"เปิดที่พอร์ต {port or 8000}  (กด Ctrl+C เพื่อหยุด)", flush=True)
    ThreadingHTTPServer(("0.0.0.0" if port else "127.0.0.1", int(port or 8000)), Handler).serve_forever()
