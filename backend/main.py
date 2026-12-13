"""DEV.STUDIO Mini App backend: FastAPI + SQLite + Telegram Bot API."""
import base64, hashlib, hmac, html, json, os, sqlite3, time
from urllib.parse import parse_qsl

import httpx
from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

BOT_TOKEN = os.environ["BOT_TOKEN"]
OWNER_CHAT_ID = os.environ["OWNER_CHAT_ID"]
ALLOWED_ORIGINS = [o.strip() for o in os.getenv("ALLOWED_ORIGIN", "*").split(",")]
DB_PATH = os.getenv("DB_PATH", "orders.db")
API = f"https://api.telegram.org/bot{BOT_TOKEN}"

app = FastAPI(title="DEV.STUDIO API")
app.add_middleware(CORSMiddleware, allow_origins=ALLOWED_ORIGINS,
                   allow_methods=["POST", "GET"], allow_headers=["*"])


def db():
    con = sqlite3.connect(DB_PATH)
    con.execute("""CREATE TABLE IF NOT EXISTS orders(
        id INTEGER PRIMARY KEY AUTOINCREMENT, created INTEGER,
        tg_id INTEGER, tg_username TEXT, name TEXT, email TEXT, instagram TEXT,
        type TEXT, budget TEXT, deadline TEXT, description TEXT, photos INTEGER,
        status TEXT DEFAULT 'new')""")
    return con


def verify_init_data(init_data: str) -> dict:
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    got_hash = pairs.pop("hash", None)
    if not got_hash:
        raise HTTPException(401, "no hash")
    check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    calc = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc, got_hash):
        raise HTTPException(401, "bad signature")
    if time.time() - int(pairs.get("auth_date", 0)) > 86400:
        raise HTTPException(401, "init data expired")
    return json.loads(pairs["user"])


class Order(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    email: str = Field(default="", max_length=120)
    instagram: str = Field(default="", max_length=60)
    type: str = Field(max_length=30)
    budget: str = Field(max_length=30)
    when: str = Field(max_length=40)
    description: str = Field(min_length=10, max_length=3000)
    photos: list[str] = Field(default_factory=list, max_length=3)


async def tg(client: httpx.AsyncClient, method: str, **kw):
    try:
        r = await client.post(f"{API}/{method}", timeout=20, **kw)
        return r.json()
    except Exception as e:
        print("telegram error:", e)
        return {"ok": False}


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/api/order")
async def create_order(order: Order, x_init_data: str = Header(default="")):
    user = verify_init_data(x_init_data)
    imgs = []
    for b64 in order.photos:
        raw = base64.b64decode(b64.split(",")[-1], validate=False)
        if len(raw) > 3_000_000:
            raise HTTPException(413, "photo too large")
        imgs.append(raw)

    con = db()
    cur = con.execute(
        "INSERT INTO orders(created,tg_id,tg_username,name,email,instagram,type,budget,deadline,description,photos)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (int(time.time()), user["id"], user.get("username", ""), order.name, order.email,
         order.instagram, order.type, order.budget, order.when, order.description, len(imgs)))
    con.commit()
    oid = cur.lastrowid
    con.close()

    e = html.escape
    uname = f"@{user['username']}" if user.get("username") else f"<a href=\"tg://user?id={user['id']}\">профіль</a>"
    text = (f"🆕 <b>Нове замовлення #{oid}</b>\n\n"
            f"👤 {e(order.name)} ({uname}, id <code>{user['id']}</code>)\n"
            f"✉ {e(order.email) or '—'}\n📷 {e(order.instagram) or '—'}\n\n"
            f"🧩 Тип: <b>{e(order.type)}</b>\n💰 Бюджет: <b>{e(order.budget)}</b>\n"
            f"⏱ Терміни: <b>{e(order.when)}</b>\n\n📝 {e(order.description)}")
    async with httpx.AsyncClient() as c:
        await tg(c, "sendMessage", data={"chat_id": OWNER_CHAT_ID, "text": text, "parse_mode": "HTML"})
        for i, raw in enumerate(imgs):
            await tg(c, "sendPhoto", data={"chat_id": OWNER_CHAT_ID, "caption": f"#{oid} фото {i+1}"},
                     files={"photo": (f"{oid}_{i}.jpg", raw, "image/jpeg")})
        await tg(c, "sendMessage", data={
            "chat_id": user["id"],
            "text": f"✅ Дякуємо, {order.name}! Замовлення #{oid} прийнято. Я напишу вам тут найближчим часом."})
    return {"ok": True, "id": oid}
