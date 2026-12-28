import os
import sys
import csv
import json
import time
import socket
import sqlite3
import webbrowser
import threading
from datetime import datetime
from functools import wraps
from flask import Flask, request, jsonify, session, render_template_string, redirect, url_for

APP_NAME = "四伯收银"
AUTHOR = "四伯"
PORT = 8888
DEFAULT_PASSWORD = os.environ.get("SIBO_PASS", "sibo8888")

if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

DATA_DIR = os.path.join(BASE_DIR, "四伯收银数据")
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "sibo_pos.db")

app = Flask(__name__)
app.secret_key = "sibo_pos_secret_key_2026_local_only"
failed_attempts = {}


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS products (
                barcode TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                price REAL NOT NULL,
                cost REAL DEFAULT 0,
                stock INTEGER DEFAULT 0,
                updated_at TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_no TEXT NOT NULL,
                total_amount REAL NOT NULL,
                profit REAL DEFAULT 0,
                pay_method TEXT NOT NULL,
                items_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)


def get_lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def is_local_machine():
    return request.remote_addr in ("127.0.0.1", "::1", "localhost")


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if is_local_machine() or session.get("authed"):
            return f(*args, **kwargs)
        if request.path.startswith("/api/"):
            return jsonify({"ok": False, "msg": "未登录，请刷新页面输入密码"}), 401
        return redirect(url_for("login_page"))
    return decorated
def export_daily_csv(date_str):
    csv_path = os.path.join(DATA_DIR, f"账单明细_{date_str}.csv")
    with get_db() as conn:
        rows = conn.execute(
            "SELECT order_no, total_amount, profit, pay_method, items_json, created_at FROM orders WHERE created_at LIKE ? ORDER BY id ASC",
            (f"{date_str}%",)
        ).fetchall()
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["单号", "实收金额(元)", "毛利润(元)", "收款方式", "商品明细", "收款时间"])
        for r in rows:
            items = json.loads(r["items_json"])
            desc = " | ".join([f"{i['name']}x{i['qty']}(¥{i['price']})" for i in items])
            writer.writerow([r["order_no"], f"{r['total_amount']:.2f}", f"{r['profit']:.2f}", r["pay_method"], desc, r["created_at"]])


@app.route("/login", methods=["GET", "POST"])
def login_page():
    if is_local_machine() or session.get("authed"):
        return redirect(url_for("index"))
    ip = request.remote_addr
    now = time.time()
    rec = failed_attempts.get(ip, {"count": 0, "until": 0})
    if rec["until"] > now:
        remain = int((rec["until"] - now) // 60) + 1
        return render_template_string(LOGIN_HTML, error=f"密码输错次数过多，请 {remain} 分钟后再试")

    error = ""
    if request.method == "POST":
        pwd = request.form.get("password", "").strip()
        if pwd == DEFAULT_PASSWORD:
            failed_attempts.pop(ip, None)
            session["authed"] = True
            return redirect(url_for("index"))
        else:
            rec["count"] += 1
            if rec["count"] >= 5:
                rec["until"] = now + 1800
                error = "连续输错 5 次，已锁定 30 分钟"
            else:
                error = f"密码错误（还剩 {5 - rec['count']} 次机会）"
            failed_attempts[ip] = rec
    return render_template_string(LOGIN_HTML, error=error)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login_page"))


@app.route("/")
@login_required
def index():
    return render_template_string(
        MAIN_HTML,
        app_name=APP_NAME,
        author=AUTHOR,
        lan_url=f"http://{get_lan_ip()}:{PORT}",
        is_local=is_local_machine(),
        data_dir=DATA_DIR
    )


@app.route("/api/product/<barcode>")
@login_required
def get_product(barcode):
    barcode = barcode.strip()
    with get_db() as conn:
        row = conn.execute("SELECT * FROM products WHERE barcode = ?", (barcode,)).fetchone()
    if row:
        return jsonify({"ok": True, "found": True, "product": dict(row)})
    return jsonify({"ok": True, "found": False, "barcode": barcode})


@app.route("/api/products", methods=["GET", "POST"])
@login_required
def manage_products():
    if request.method == "GET":
        kw = request.args.get("q", "").strip()
        with get_db() as conn:
            if kw:
                rows = conn.execute(
                    "SELECT * FROM products WHERE barcode LIKE ? OR name LIKE ? ORDER BY updated_at DESC LIMIT 100",
                    (f"%{kw}%", f"%{kw}%")
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM products ORDER BY updated_at DESC LIMIT 100").fetchall()
        return jsonify({"ok": True, "products": [dict(r) for r in rows]})

    data = request.json or {}
    barcode = str(data.get("barcode", "")).strip()
    name = str(data.get("name", "")).strip()
    price = float(data.get("price", 0))
    cost = float(data.get("cost", 0))
    stock = int(data.get("stock", 0))
    if not barcode or not name or price < 0:
        return jsonify({"ok": False, "msg": "条码、名称和售价不能为空"})
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_db() as conn:
        conn.execute("""
            INSERT INTO products (barcode, name, price, cost, stock, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(barcode) DO UPDATE SET
                name=excluded.name, price=excluded.price, cost=excluded.cost,
                stock=excluded.stock, updated_at=excluded.updated_at
        """, (barcode, name, price, cost, stock, now_str))
    return jsonify({"ok": True})


@app.route("/api/checkout", methods=["POST"])
@login_required
def checkout():
    data = request.json or {}
    items = data.get("items", [])
    total = float(data.get("total", 0))
    pay_method = str(data.get("pay_method", "微信"))
    if not items:
        return jsonify({"ok": False, "msg": "购物车为空"})

    now = datetime.now()
    order_no = now.strftime("%Y%m%d%H%M%S")
    created_at = now.strftime("%Y-%m-%d %H:%M:%S")
    date_str = now.strftime("%Y-%m-%d")

    total_cost = sum(float(i.get("cost", 0)) * int(i.get("qty", 1)) for i in items)
    profit = round(total - total_cost, 2)

    with get_db() as conn:
        conn.execute(
            "INSERT INTO orders (order_no, total_amount, profit, pay_method, items_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (order_no, round(total, 2), profit, pay_method, json.dumps(items, ensure_ascii=False), created_at)
        )
        for i in items:
            if i.get("barcode") and not str(i["barcode"]).startswith("MANUAL_"):
                conn.execute("UPDATE products SET stock = MAX(0, stock - ?) WHERE barcode = ?", (int(i["qty"]), i["barcode"]))

    try:
        export_daily_csv(date_str)
    except Exception:
        pass
    return jsonify({"ok": True, "order_no": order_no})


@app.route("/api/summary")
@login_required
def summary():
    today = datetime.now().strftime("%Y-%m-%d")
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM orders WHERE created_at LIKE ? ORDER BY id DESC", (f"{today}%",)).fetchall()
    total_sales = sum(r["total_amount"] for r in rows)
    total_profit = sum(r["profit"] for r in rows)
    by_method = {"微信": 0.0, "支付宝": 0.0, "现金": 0.0}
    orders_list = []
    for r in rows:
        m = r["pay_method"]
        by_method[m] = by_method.get(m, 0.0) + r["total_amount"]
        orders_list.append({
            "order_no": r["order_no"],
            "total": r["total_amount"],
            "profit": r["profit"],
            "pay_method": m,
            "items": json.loads(r["items_json"]),
            "time": r["created_at"][11:]
        })
    return jsonify({
        "ok": True,
        "date": today,
        "count": len(rows),
        "total_sales": round(total_sales, 2),
        "total_profit": round(total_profit, 2),
        "by_method": {k: round(v, 2) for k, v in by_method.items()},
        "orders": orders_list[:50]
    })
