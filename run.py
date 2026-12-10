import os, json, time, hashlib, subprocess, textwrap, io, datetime as dt
import requests
from PIL import Image, ImageDraw, ImageFont

E = os.environ
CFG = json.load(open("config.json", encoding="utf-8"))
DB = "docs/data.json"

def shopee(keyword):
    q = ('{productOfferV2(keyword:%s,sortType:2,page:1,limit:50){nodes{itemId productName '
         'priceMin sales ratingStar commissionRate sellerCommissionRate imageUrl offerLink}}}'
         % json.dumps(keyword, ensure_ascii=False))
    body = json.dumps({"query": q}, ensure_ascii=False)
    app, ts = E["SHOPEE_APP_ID"], str(int(time.time()))
    sig = hashlib.sha256((app + ts + body + E["SHOPEE_SECRET"]).encode()).hexdigest()
    r = requests.post("https://open-api.affiliate.shopee.co.th/graphql", data=body.encode(), timeout=60,
        headers={"Content-Type": "application/json",
                 "Authorization": f"SHA256 Credential={app}, Timestamp={ts}, Signature={sig}"})
    j = r.json()
    if j.get("errors"): raise SystemExit(j["errors"])
    return j["data"]["productOfferV2"]["nodes"]

def pick(posts):
    cutoff = (dt.date.today() - dt.timedelta(days=30)).isoformat()
    used = {p["itemId"] for p in posts if p["date"] >= cutoff}
    good = []
    for kw in CFG["keywords"]:
        for p in shopee(kw):
            if (str(p["itemId"]) in used
                or any(b in p["productName"].lower() for b in CFG["block"])
                or int(p["sales"] or 0) < CFG["min_sales"]
                or float(p["ratingStar"] or 0) < CFG["min_rating"]
                or float(p["sellerCommissionRate"] or 0) <= 0   # เอาเฉพาะที่ร้านให้คอมเพิ่ม
                or float(p["commissionRate"] or 0) < CFG["min_commission"]):
                continue
            p["score"] = int(p["sales"]) * float(p["priceMin"]) * float(p["commissionRate"])
            good.append(p)
    if not good: raise SystemExit("ไม่มีสินค้าผ่านเกณฑ์ ให้ปรับ config.json")
    return max(good, key=lambda p: p["score"])

def caption(p):
    prompt = ("เขียนแคปชันขายของภาษาไทยไม่เกิน 4 บรรทัด จากชื่อสินค้านี้: "
              f"{p['productName']} ราคาเริ่มต้น {p['priceMin']} บาท "
              "ห้ามอ้างว่าเคยใช้เอง ห้ามอ้างสรรพคุณที่ไม่มีในชื่อ ตอบเฉพาะแคปชัน")
    r = requests.post("https://api.anthropic.com/v1/messages", timeout=90,
        headers={"x-api-key": E["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01"},
        json={"model": "claude-haiku-5-5", "max_tokens": 500,
              "messages": [{"role": "user", "content": prompt}]})
    r.raise_for_status()
    text = "".join(c.get("text", "") for c in r.json()["content"])
    return f"{text}\n\nพิกัด: {p['offerLink']}\n(ลิงก์นายหน้า เราได้ค่าคอมเมื่อมีการซื้อ)\n#ShopeeAffiliate"

def video(p, name):
    img = Image.open(io.BytesIO(requests.get(p["imageUrl"], timeout=60).content)).convert("RGB")
    img = img.resize((1000, 1000))
    canvas = Image.new("RGB", (1080, 1920), "#0b1430")
    canvas.paste(img, (40, 330))
    d = ImageDraw.Draw(canvas)
    font = lambda s: ImageFont.truetype("/usr/share/fonts/truetype/tlwg/Loma-Bold.ttf", s)
    for i, line in enumerate(textwrap.wrap(p["productName"], 28)[:3]):
        d.text((540, 100 + i * 70), line, font=font(52), fill="white", anchor="ma")
    d.text((540, 1400), f"เริ่มต้น {p['priceMin']} บาท", font=font(90), fill="#ffb020", anchor="ma")
    d.text((540, 1550), "ดูพิกัดที่ลิงก์สินค้า", font=font(56), fill="white", anchor="ma")
    canvas.save("/tmp/f.png")
    os.makedirs("docs/out", exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-loop", "1", "-i", "/tmp/f.png", "-f", "lavfi", "-i", "anullsrc",
        "-t", "10", "-r", "30", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
        f"docs/{name}"], check=True)

def facebook(name, text):
    r = requests.post(f"https://graph.facebook.com/{E['FB_PAGE_ID']}/videos", timeout=300,
        data={"description": text, "access_token": E["FB_PAGE_TOKEN"]},
        files={"source": open(f"docs/{name}", "rb")})
    if not r.ok: print("Facebook:", r.text)
    return r.ok

posts = json.load(open(DB, encoding="utf-8"))
p = pick(posts)
now = dt.datetime.now(dt.timezone(dt.timedelta(hours=7)))
name = f"out/{now:%Y%m%d-%H%M}-{p['itemId']}.mp4"
text = caption(p)
video(p, name)
fb = E.get("AUTO_POST_FB") == "true" and facebook(name, text)
posts.append({"itemId": str(p["itemId"]), "date": now.date().isoformat(), "time": f"{now:%H:%M}",
    "name": p["productName"], "image": p["imageUrl"], "sales": p["sales"],
    "commission": float(p["commissionRate"]), "caption": text, "video": name, "facebook": bool(fb)})
json.dump(posts, open(DB, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
