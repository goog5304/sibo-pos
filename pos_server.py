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
