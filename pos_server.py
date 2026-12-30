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
PASS_FILE = os.path.join(DATA_DIR, "password.txt")
def get_password():
    if os.path.exists(PASS_FILE):
        p = open(PASS_FILE, encoding="utf-8").read().strip()
        if p: return p
    return DEFAULT_PASSWORD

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
        for sql in [
            "ALTER TABLE products ADD COLUMN box_price REAL DEFAULT 0",
            "ALTER TABLE products ADD COLUMN low_stock INTEGER DEFAULT 0"
        ]:
            try: conn.execute(sql)
            except Exception: pass

def lookup_cn_barcode(code):
    import urllib.request
    try:
        host = "https://www.mxnzp.com"
        path = "/api/barcode/goods/details"
        url = f"{host}{path}?barcode={code}&app_id=lvtmpbpljcpkyilt&app_secret=rbiCpJDJuyPdgFcoNMM0QWH3xkbavvef"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        data = json.loads(urllib.request.urlopen(req, timeout=5).read().decode("utf-8"))
        return data.get("data", {}).get("goodsName", "").strip()
    except Exception:
        return ""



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
                if pwd == get_password():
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
@app.route("/api/password", methods=["POST"])
@login_required
def set_password():
    pw = str((request.json or {}).get("password", "")).strip()
    if len(pw) < 4: return jsonify({"ok": False, "msg": "密码至少4位"})
    open(PASS_FILE, "w", encoding="utf-8").write(pw)
    return jsonify({"ok": True})

@app.route("/api/products/<barcode>", methods=["DELETE"])
@login_required
def delete_product(barcode):
    with get_db() as conn:
        conn.execute("DELETE FROM products WHERE barcode = ?", (barcode.strip(),))
    return jsonify({"ok": True})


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


@app.route("/api/lookup/<barcode>")
@login_required
def api_lookup(barcode):
    return jsonify({"ok": True, "name": lookup_cn_barcode(barcode.strip())})

@app.route("/api/products/<barcode>/restock", methods=["POST"])
@login_required
def api_toggle_restock(barcode):
    with get_db() as conn:
        conn.execute("UPDATE products SET low_stock = 1 - COALESCE(low_stock, 0) WHERE barcode = ?", (barcode.strip(),))
    return jsonify({"ok": True})

@app.route("/api/products", methods=["GET", "POST"])
@login_required
def manage_products():
    if request.method == "GET":
        kw = request.args.get("q", "").strip()
        with get_db() as conn:
            if kw:
                rows = conn.execute("SELECT * FROM products WHERE barcode LIKE ? OR name LIKE ? ORDER BY updated_at DESC LIMIT 200", (f"%{kw}%", f"%{kw}%")).fetchall()
            else:
                rows = conn.execute("SELECT * FROM products ORDER BY updated_at DESC LIMIT 200").fetchall()
        return jsonify({"ok": True, "products": [dict(r) for r in rows]})
    data = request.json or {}
    barcode, name = str(data.get("barcode", "")).strip(), str(data.get("name", "")).strip()
    price, box_price, cost = float(data.get("price", 0)), float(data.get("box_price", 0)), float(data.get("cost", 0))
    if not barcode or not name or price < 0:
        return jsonify({"ok": False, "msg": "条码、名称和零售价不能为空"})
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_db() as conn:
        conn.execute("INSERT INTO products (barcode, name, price, box_price, cost, stock, updated_at) VALUES (?, ?, ?, ?, ?, 0, ?) ON CONFLICT(barcode) DO UPDATE SET name=excluded.name, price=excluded.price, box_price=excluded.box_price, cost=excluded.cost, updated_at=excluded.updated_at", (barcode, name, price, box_price, cost, now_str))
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
LOGIN_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>四伯收银 - 安全验证</title>
<style>
body{margin:0;background:#111827;color:#f9fafb;font-family:system-ui,sans-serif;display:flex;align-items:center;justify-content:center;height:100vh}
.box{background:#1f2937;padding:28px;border-radius:14px;width:90%;max-width:340px;box-shadow:0 10px 25px rgba(0,0,0,.5);text-align:center}
h2{margin:0 0 8px;font-size:22px;color:#34d399}
p{margin:0 0 20px;font-size:13px;color:#9ca3af}
input{width:100%;box-sizing:border-box;padding:12px;border-radius:8px;border:1px solid #374151;background:#111827;color:#fff;font-size:16px;margin-bottom:14px;text-align:center}
button{width:100%;padding:12px;border:none;border-radius:8px;background:#10b981;color:#fff;font-size:16px;font-weight:bold;cursor:pointer}
.err{color:#f87171;font-size:13px;margin-bottom:12px}
</style>
</head>
<body>
<div class="box">
  <h2>四伯收银</h2>
  <p>局域网远程看店 / 查账安全验证</p>
  {% if error %}<div class="err">{{ error }}</div>{% endif %}
  <form method="post">
    <input type="password" name="password" placeholder="请输入看店密码" autofocus required>
    <button type="submit">进入收银台</button>
  </form>
</div>
</body>
</html>"""

MAIN_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{{ app_name }} - 电脑/手机双端收银系统</title>
<style>
*{box-sizing:border-box;font-family:system-ui,-apple-system,sans-serif}
body{margin:0;background:#0f172a;color:#f8fafb}
.topbar{background:#1e293b;padding:12px 18px;display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #334155;flex-wrap:wrap;gap:8px}
.brand{font-size:20px;font-weight:bold;color:#34d399}
.sub{font-size:12px;color:#94a3b8}
.tabs{display:flex;gap:8px}
.tab{padding:8px 14px;border-radius:8px;border:none;background:#334155;color:#e2e8f0;cursor:pointer;font-weight:bold}
.tab.active{background:#10b981;color:#fff}
.container{max-width:1100px;margin:0 auto;padding:16px}
.grid{display:grid;grid-template-columns:1.4fr 1fr;gap:16px}
@media(max-width:768px){.grid{grid-template-columns:1fr}}
.card{background:#1e293b;border-radius:12px;padding:16px;border:1px solid #334155}
.scan-box{display:flex;gap:8px;margin-bottom:12px}
input,select{padding:11px 12px;border-radius:8px;border:1px solid #475569;background:#0f172a;color:#fff;font-size:15px}
.scan-input{flex:1;font-size:17px;border-color:#10b981}
.btn{padding:10px 14px;border:none;border-radius:8px;font-weight:bold;cursor:pointer;font-size:14px;color:#fff}
.btn-green{background:#10b981}.btn-blue{background:#3b82f6}.btn-amber{background:#f59e0b}.btn-red{background:#ef4444}.btn-gray{background:#475569}
table{width:100%;border-collapse:collapse;font-size:14px}
th,td{padding:10px 8px;border-bottom:1px solid #334155;text-align:left}
.total-bar{font-size:28px;font-weight:bold;color:#34d399;margin:12px 0;display:flex;justify-content:space-between;align-items:center}
.pay-grid{display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px;margin-top:10px}
.pay-btn{padding:14px;font-size:16px;border-radius:10px;border:none;font-weight:bold;color:#fff;cursor:pointer}
.stat-cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px;margin-bottom:14px}
.stat{background:#0f172a;padding:12px;border-radius:10px;border:1px solid #334155}
.stat-val{font-size:20px;font-weight:bold;color:#34d399;margin-top:4px}
.modal{display:none;position:fixed;inset:0;background:rgba(0,0,0,.7);align-items:center;justify-content:center;z-index:99}
.modal-box{background:#1e293b;padding:20px;border-radius:12px;width:90%;max-width:380px}
.modal-box input{width:100%;margin-bottom:10px}
.hidden{display:none}
</style>
</head>
<body>
<div class="topbar">
  <div>
    <div class="brand">{{ app_name }} <span class="sub">作者：{{ author }}</span></div>
    <div class="sub">手机局域网访问地址: <b>{{ lan_url }}</b> (密码: ****)</div>
  </div>
<div class="tabs">
    <button class="tab active" onclick="switchTab('pos',this)">收银台</button>
    <button class="tab" onclick="switchTab('goods',this)">商品库</button>
    <button class="tab" onclick="switchTab('restock',this)">待进货</button>
    <button class="tab" onclick="switchTab('cost',this)">进价查询</button>
    <button class="tab" onclick="switchTab('report',this)">今日账单</button>
    <button class="tab" style="background:#6366f1" onclick="openPwdModal()">改密码</button>

    {% if not is_local %}<a href="/logout"><button class="tab" style="background:#ef4444">退出</button></a>{% endif %}
  </div>
</div>

<div class="container">
  <div id="tab-pos" class="grid">
    <div class="card">
      <div class="scan-box">
        <input id="scanInput" class="scan-input" placeholder="扫码枪扫条码 / 输入回车" autofocus>
        <button class="btn btn-green" onclick="triggerPhoneCam()">手机扫码</button>
        <button class="btn btn-blue" onclick="openManualModal()">无码商品</button>
        <input type="file" id="camFileInput" accept="image/*" capture="environment" style="display:none" onchange="handleCamPhoto(this)">
      </div>
      <table>
        <thead><tr><th>商品名称</th><th>单价/整件</th><th>数量</th><th>小计</th><th>操作</th></tr></thead>
        <tbody id="cartBody"></tbody>
      </table>
    </div>
    <div class="card">
      <div style="color:#94a3b8;font-size:13px">应收合计（支持一键抹零）</div>
      <div class="total-bar">
        <span>¥ <span id="totalText">0.00</span></span>
        <button class="btn btn-amber" onclick="wipeZero()">一键抹零</button>
      </div>
      <div style="display:flex;gap:8px;margin-bottom:10px">
        <button class="btn btn-gray" style="flex:1" onclick="clearCart()">清空重来</button>
      </div>
      <div class="pay-grid">
        <button class="pay-btn" style="background:#10b981" onclick="doCheckout('微信')">微信收款</button>
        <button class="pay-btn" style="background:#0ea5e9" onclick="doCheckout('支付宝')">支付宝收款</button>
        <button class="pay-btn" style="background:#f59e0b" onclick="doCheckout('现金')">现金收款</button>
      </div>
      <div style="margin-top:14px;font-size:12px;color:#94a3b8">
        数据实时保存于：{{ data_dir }}（自动生成每日 Excel 表格）
      </div>
    </div>
  </div>

  <div id="tab-goods" class="card hidden">
    <div class="scan-box">
      <input id="searchGoods" placeholder="输入条码或商品名称搜索..." oninput="loadProducts()">
      <button class="btn btn-green" onclick="openProductModal('')">+ 新增商品</button>
    </div>
    <table>
      <thead><tr><th>条形码</th><th>商品名称</th><th>零售价</th><th>整件价</th><th>状态/操作</th></tr></thead>
      <tbody id="goodsBody"></tbody>
    </table>
  </div>

  <div id="tab-restock" class="card hidden">
    <div style="margin-bottom:12px;color:#f59e0b;font-weight:bold">急需补货清单（在商品库点击“标记缺货”即可加入此处）</div>
    <table>
      <thead><tr><th>条形码</th><th>商品名称</th><th>零售价</th><th>进货参考价</th><th>操作</th></tr></thead>
      <tbody id="restockBody"></tbody>
    </table>
  </div>

  <div id="tab-cost" class="card hidden">
    <div class="scan-box">
      <input id="searchCost" placeholder="输入条码或商品名查询进价..." oninput="loadCostList()">
    </div>
    <table>
      <thead><tr><th>条形码</th><th>商品名称</th><th>进货底价</th><th>零售价</th><th>整件价</th><th>操作</th></tr></thead>
      <tbody id="costBody"></tbody>
    </table>
  </div>

  <div id="tab-report" class="card hidden">
    <div class="stat-cards">
      <div class="stat"><div class="sub">今日总营业额</div><div class="stat-val" id="statSales">¥0.00</div></div>
      <div class="stat"><div class="sub">今日预估毛利</div><div class="stat-val" id="statProfit">¥0.00</div></div>
      <div class="stat"><div class="sub">微信收款</div><div class="stat-val" id="statWx">¥0.00</div></div>
      <div class="stat"><div class="sub">支付宝收款</div><div class="stat-val" id="statAli">¥0.00</div></div>
      <div class="stat"><div class="sub">现金收款</div><div class="stat-val" id="statCash">¥0.00</div></div>
    </div>
    <table>
      <thead><tr><th>时间</th><th>单号</th><th>收款方式</th><th>金额</th><th>商品明细</th></tr></thead>
      <tbody id="ordersBody"></tbody>
    </table>
  </div>
</div>

<div id="prodModal" class="modal">
  <div class="modal-box">
    <h3 style="margin-top:0">商品建档 / 修改价格</h3>
    <input id="mBarcode" placeholder="扫码或输入商品条形码" onkeydown="if(event.key==='Enter'){event.preventDefault();autoFillName(this.value);}">
    <input id="mName" placeholder="商品名称（扫条码自动查询填入）">
    <input id="mPrice" type="number" step="0.01" placeholder="单品零售价（元）">
    <input id="mBoxPrice" type="number" step="0.01" placeholder="整件价格（元，选填，没有填0）">
    <input id="mCost" type="number" step="0.01" placeholder="进货价（元，选填，在进价查询中查看）">
    <div style="display:flex;gap:8px;justify-content:flex-end">
      <button class="btn btn-gray" onclick="closeModal('prodModal')">取消</button>
      <button class="btn btn-green" onclick="saveProduct()">保存入库</button>
    </div>
  </div>
</div>


<div id="manualModal" class="modal">
  <div class="modal-box">
    <h3 style="margin-top:0">无码商品快捷计价</h3>
    <input id="manName" value="散装/无码商品" placeholder="商品名称">
    <input id="manPrice" type="number" step="0.01" placeholder="输入金额（元）">
    <div style="display:flex;gap:8px;justify-content:flex-end">
      <button class="btn btn-gray" onclick="closeModal('manualModal')">取消</button>
      <button class="btn btn-green" onclick="addManualItem()">加入账单</button>
    </div>
  </div>
</div>
<div id="pwdModal" class="modal">
  <div class="modal-box">
    <h3 style="margin-top:0">修改手机看店密码</h3>
    <input id="newPwdInput" type="text" placeholder="输入新密码（至少4位）">
    <div style="display:flex;gap:8px;justify-content:flex-end">
      <button class="btn btn-gray" onclick="closeModal('pwdModal')">取消</button>
      <button class="btn btn-green" onclick="saveNewPwd()">保存新密码</button>
    </div>
  </div>
</div>

<script>
let cart = [];
let customTotal = null;

function speak(text){
  try{ const u = new SpeechSynthesisUtterance(text); u.lang = 'zh-CN'; window.speechSynthesis.speak(u); }catch(e){}
}

function switchTab(name, btn){
  document.querySelectorAll('.tab').forEach(b=>b.classList.remove('active'));
  btn.classList.add('active');
  ['pos','goods','restock','cost','report'].forEach(t=>document.getElementById('tab-'+t).classList.add('hidden'));
  document.getElementById('tab-'+name).classList.remove('hidden');
  if(name==='goods') loadProducts();
  if(name==='restock') loadRestockList();
  if(name==='cost') loadCostList();
  if(name==='report') loadSummary();
  if(name==='pos') document.getElementById('scanInput').focus();
}

async function autoFillName(code){
  code = (code || '').trim();
  if(!code) return;
  const nameInput = document.getElementById('mName');
  nameInput.placeholder = '正在查询商品名称...';
  try{
    const res = await fetch('/api/lookup/' + encodeURIComponent(code));
    const data = await res.json();
    if(data.name && !nameInput.value.trim()){ nameInput.value = data.name; }
  }catch(e){}
  nameInput.placeholder = '商品名称（扫条码自动查询填入）';
}

async function handleBarcodeValue(code){
  code = (code || '').trim();
  if(!code) return;
  const res = await fetch('/api/product/' + encodeURIComponent(code));
  const data = await res.json();
  if(data.found){ addToCart(data.product); speak(data.product.name + data.product.price + '元'); }
  else { openProductModal(code); }
}

function triggerPhoneCam(){ document.getElementById('camFileInput').click(); }

async function handleCamPhoto(input){
  const file = input.files && input.files[0]; input.value = '';
  if(!file) return;
  try{
    if('BarcodeDetector' in window){
      const detector = new BarcodeDetector({formats: ['ean_13','ean_8','code_128','code_39','upc_a','upc_e','qr_code']});
      const bmp = await createImageBitmap(file);
      const codes = await detector.detect(bmp);
      if(codes.length > 0){ await handleBarcodeValue(codes[0].rawValue); return; }
    }
    alert('未识别到清晰条码，请对准商品条形码重新拍一张');
  }catch(e){ alert('当前浏览器不支持原生条码识别，请使用 Chrome / Edge / 系统自带浏览器'); }
}

document.getElementById('scanInput').addEventListener('keydown', async function(e){
  if(e.key === 'Enter'){ const code = this.value.trim(); this.value = ''; await handleBarcodeValue(code); }
});

function addToCart(p){
  customTotal = null;
  const exist = cart.find(i=>i.barcode === p.barcode && !i.isBox);
  if(exist){ exist.qty += 1; }
  else{ cart.push({barcode:p.barcode, name:p.name, unitPrice:p.price, boxPrice:p.box_price||0, price:p.price, isBox:false, cost:p.cost||0, qty:1}); }
  renderCart();
}

function toggleBoxMode(idx){
  customTotal = null;
  const item = cart[idx];
  if(!item.boxPrice || item.boxPrice <= 0) return alert('该商品未设置整件价，请先在商品库设置');
  item.isBox = !item.isBox;
  item.price = item.isBox ? item.boxPrice : item.unitPrice;
  renderCart();
}

function changeQty(idx, delta){
  customTotal = null;
  cart[idx].qty += delta;
  if(cart[idx].qty <= 0) cart.splice(idx, 1);
  renderCart();
}

function clearCart(){ cart = []; customTotal = null; renderCart(); document.getElementById('scanInput').focus(); }

function wipeZero(){
  const raw = cart.reduce((s,i)=>s + i.price * i.qty, 0);
  if(raw <= 0) return;
  customTotal = Math.floor(raw);
  renderCart();
}

function renderCart(){
  const tbody = document.getElementById('cartBody');
  tbody.innerHTML = cart.map((item, idx)=>`
    <tr>
      <td>${item.name}${item.isBox ? ' <span style="color:#f59e0b;font-weight:bold">[整件]</span>' : ''}</td>
      <td>¥${item.price.toFixed(2)} ${item.boxPrice > 0 ? `<button class="btn btn-amber" style="padding:2px 6px;font-size:12px" onclick="toggleBoxMode(${idx})">${item.isBox?'切单品':'切整件'}</button>` : ''}</td>
      <td>
        <button class="btn btn-gray" style="padding:2px 8px" onclick="changeQty(${idx},-1)">-</button>
        <span style="margin:0 6px">${item.qty}</span>
        <button class="btn btn-gray" style="padding:2px 8px" onclick="changeQty(${idx},1)">+</button>
      </td>
      <td>¥${(item.price*item.qty).toFixed(2)}</td>
      <td><button class="btn btn-red" style="padding:4px 8px" onclick="changeQty(${idx},-999)">删</button></td>
    </tr>
  `).join('');
  const sum = cart.reduce((s,i)=>s + i.price * i.qty, 0);
  const finalVal = customTotal !== null ? customTotal : sum;
  document.getElementById('totalText').innerText = finalVal.toFixed(2);
}
async function doCheckout(method){
  if(!cart.length) return alert('购物车为空');
  const total = customTotal !== null ? customTotal : cart.reduce((s,i)=>s + i.price*i.qty, 0);
  const res = await fetch('/api/checkout', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({items:cart, total, pay_method:method})});
  if((await res.json()).ok){ speak(method + '收款' + total + '元'); clearCart(); }
}
function openProductModal(code){
  ['mBarcode','mName','mPrice','mBoxPrice','mCost'].forEach(id=>document.getElementById(id).value='');
  document.getElementById('mBarcode').value = code || '';
  document.getElementById('prodModal').style.display = 'flex';
  if(code) autoFillName(code);
}
function openManualModal(){ document.getElementById('manPrice').value = ''; document.getElementById('manualModal').style.display = 'flex'; }
function closeModal(id){ document.getElementById(id).style.display = 'none'; document.getElementById('scanInput').focus(); }
function addManualItem(){
  const name = document.getElementById('manName').value.trim() || '无码商品', price = parseFloat(document.getElementById('manPrice').value);
  if(isNaN(price) || price <= 0) return alert('请输入正确金额');
  addToCart({barcode:'MANUAL_'+Date.now(), name, price, box_price:0, cost:0}); closeModal('manualModal');
}

async function saveProduct(){
  const barcode = document.getElementById('mBarcode').value.trim(), name = document.getElementById('mName').value.trim(), price = parseFloat(document.getElementById('mPrice').value), box_price = parseFloat(document.getElementById('mBoxPrice').value)||0, cost = parseFloat(document.getElementById('mCost').value)||0;
  if(!barcode || !name || isNaN(price)) return alert('请填写完整条码、名称和零售价');
  const res = await fetch('/api/products', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({barcode, name, price, box_price, cost})});
  if((await res.json()).ok){ closeModal('prodModal'); addToCart({barcode, name, price, box_price, cost}); loadProducts(); loadCostList(); }
}
function editProd(p){ ['mBarcode','mName','mPrice','mBoxPrice','mCost'].forEach((id,k)=>document.getElementById(id).value=p[['barcode','name','price','box_price','cost'][k]]||''); document.getElementById('prodModal').style.display='flex'; }
function openPwdModal(){ document.getElementById('newPwdInput').value=''; document.getElementById('pwdModal').style.display='flex'; }
async function saveNewPwd(){
  const password = document.getElementById('newPwdInput').value.trim();
  const res = await (await fetch('/api/password', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({password})})).json();
  if(res.ok){ alert('密码修改成功，手机下次登录请用新密码'); closeModal('pwdModal'); } else { alert(res.msg); }
}
async function delProd(code, name){
  if(!confirm('确定要永久删除【' + name + '】吗？')) return;
  await fetch('/api/products/' + encodeURIComponent(code), {method:'DELETE'}); loadProducts(); loadCostList();
}

async function toggleRestock(code){ await fetch('/api/products/'+encodeURIComponent(code)+'/restock',{method:'POST'}); loadProducts(); loadRestockList(); }
async function loadProducts(){
  const d = await (await fetch('/api/products?q='+encodeURIComponent(document.getElementById('searchGoods').value.trim()))).json();
  document.getElementById('goodsBody').innerHTML = d.products.map(p=>`<tr><td>${p.barcode}</td><td>${p.name}</td><td>¥${p.price.toFixed(2)}</td><td>${p.box_price>0?'¥'+p.box_price.toFixed(2):'-'}</td><td><button class="btn btn-blue" style="padding:4px 8px" onclick='editProd(${JSON.stringify(p)})'>改价</button> <button class="btn ${p.low_stock?'btn-red':'btn-amber'}" style="padding:4px 8px" onclick="toggleRestock('${p.barcode}')">${p.low_stock?'取消缺货':'标记缺货'}</button> <button class="btn btn-red" style="padding:4px 8px" onclick="delProd('${p.barcode}','${p.name.replace(/'/g,'')}')">删除</button></td></tr>`).join('');
}

async function loadRestockList(){
  const d = await (await fetch('/api/products')).json();
  document.getElementById('restockBody').innerHTML = d.products.filter(p=>p.low_stock).map(p=>`<tr><td>${p.barcode}</td><td>${p.name}</td><td>¥${p.price.toFixed(2)}</td><td>¥${(p.cost||0).toFixed(2)}</td><td><button class="btn btn-green" style="padding:4px 8px" onclick="toggleRestock('${p.barcode}')">已补货(移出)</button></td></tr>`).join('');
}
async function loadCostList(){
  const d = await (await fetch('/api/products?q='+encodeURIComponent(document.getElementById('searchCost').value.trim()))).json();
  document.getElementById('costBody').innerHTML = d.products.map(p=>`<tr><td>${p.barcode}</td><td>${p.name}</td><td style="color:#f59e0b;font-weight:bold">¥${(p.cost||0).toFixed(2)}</td><td>¥${p.price.toFixed(2)}</td><td>${p.box_price>0?'¥'+p.box_price.toFixed(2):'-'}</td><td><button class="btn btn-blue" style="padding:4px 8px" onclick='editProd(${JSON.stringify(p)})'>改价</button></td></tr>`).join('');
}
async function loadSummary(){
  const d = await (await fetch('/api/summary')).json();
  ['Sales','Profit'].forEach(k=>document.getElementById('stat'+k).innerText='¥'+d['total_'+k.toLowerCase()].toFixed(2));
  [['Wx','微信'],['Ali','支付宝'],['Cash','现金']].forEach(([id,m])=>document.getElementById('stat'+id).innerText='¥'+(d.by_method[m]||0).toFixed(2));
  document.getElementById('ordersBody').innerHTML = d.orders.map(o=>`<tr><td>${o.time}</td><td>${o.order_no}</td><td>${o.pay_method}</td><td>¥${o.total.toFixed(2)}</td><td>${o.items.map(i=>i.name+'x'+i.qty).join(', ')}</td></tr>`).join('');
}
</script>

</body>
</html>
"""

def open_browser_later():
    time.sleep(1.2)
    webbrowser.open(f"http://127.0.0.1:{PORT}")

if __name__ == "__main__":
    init_db()
    print("========================================")
    print(f"  {APP_NAME} (作者: {AUTHOR}) 已启动！")
    print(f"  本机收银地址: http://127.0.0.1:{PORT}")
    print(f"  手机看店地址: http://{get_lan_ip()}:{PORT}")
    print(f"  局域网密码:   {get_password()}")
    print("========================================")
    threading.Thread(target=open_browser_later, daemon=True).start()
    app.run(host="0.0.0.0", port=PORT, debug=False)
