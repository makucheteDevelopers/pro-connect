# =====================================================================
#  ProConnect — Real Website (single file)
#  Save as app.py  →  python app.py  →  http://127.0.0.1:5000
#
#  First run creates:  proconnect.db  +  uploads/
#  Admin login printed in terminal (or set ADMIN_PHONE / ADMIN_PASSWORD)
# =====================================================================
import os, sqlite3, secrets
from datetime import datetime
from functools import wraps

from flask import (Flask, request, redirect, url_for, session, g, abort,
                   send_from_directory, flash, render_template_string)
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("DATABASE", os.path.join(BASE, "proconnect.db"))
UPLOAD_DIR = os.environ.get("UPLOAD_DIR", os.path.join(BASE, "uploads"))
os.makedirs(UPLOAD_DIR, exist_ok=True)

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-this-secret-in-production")
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024   # 8 MB uploads

DOC_EXT = {"pdf", "png", "jpg", "jpeg", "webp"}
IMG_EXT = {"png", "jpg", "jpeg", "webp"}

# ------------------------------------------------------------------ HELPERS
def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M")

def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db

@app.teardown_appcontext
def _close(exc=None):
    d = g.pop("db", None)
    if d:
        d.close()

def rows(sql, args=()):
    return db().execute(sql, args).fetchall()

def row(sql, args=()):
    return db().execute(sql, args).fetchone()

def run(sql, args=()):
    cur = db().execute(sql, args)
    db().commit()
    return cur.lastrowid

def money(v):
    try:
        return f"${float(v):,.0f}"
    except Exception:
        return "$0"

def like(q):
    return f"%{q}%"

def log_admin(action, target=""):
    u = current_user()
    if u and u["role"] == "admin":
        run("INSERT INTO audit_log(admin_id,action,target,created_at) VALUES(?,?,?,?)",
            (u["id"], action, target, now()))

def setting(key, default=""):
    r = row("SELECT value FROM settings WHERE key=?", (key,))
    return r["value"] if r else default

def set_setting(key, value):
    run("INSERT INTO settings(key,value) VALUES(?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

def wa_link(phone):
    digits = "".join(c for c in str(phone or "") if c.isdigit())
    if digits.startswith("0"):
        digits = setting("whatsapp_country", "263") + digits[1:]
    return f"https://wa.me/{digits}"

# ------------------------------------------------------------------ SCHEMA
SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  role TEXT NOT NULL DEFAULT 'client',          -- client | pro | admin
  first_name TEXT NOT NULL,
  surname TEXT NOT NULL,
  profession TEXT,
  id_number TEXT,
  phone TEXT NOT NULL UNIQUE,
  email TEXT,
  address TEXT,
  dob TEXT,
  password_hash TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',       -- pending | approved | rejected
  is_blocked INTEGER NOT NULL DEFAULT 0,
  rating REAL NOT NULL DEFAULT 0,
  rating_count INTEGER NOT NULL DEFAULT 0,
  id_doc TEXT, cert_doc TEXT, selfie TEXT,
  verification_note TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS categories(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE,
  icon TEXT, grp TEXT,
  base_price REAL NOT NULL DEFAULT 10,
  active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS jobs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  client_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title TEXT NOT NULL, category TEXT, city TEXT,
  description TEXT, budget TEXT, phone TEXT,
  status TEXT NOT NULL DEFAULT 'open',          -- open | assigned | in_progress | completed | cancelled
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bookings(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  pro_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  client_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  amount REAL NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'offer',         -- offer | agreed | payment_submitted | paid | completed | declined
  note TEXT, payment_ref TEXT, paid_amount REAL,
  submitted_at TEXT, decided_at TEXT, decided_by INTEGER,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  receiver_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  job_id INTEGER, body TEXT NOT NULL,
  created_at TEXT NOT NULL, read_at TEXT
);
CREATE TABLE IF NOT EXISTS ratings(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rater_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  rated_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  score INTEGER NOT NULL, comment TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  admin_id INTEGER, action TEXT NOT NULL, target TEXT, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_users_role ON users(role,status);
CREATE INDEX IF NOT EXISTS ix_jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS ix_msg ON messages(sender_id,receiver_id);
"""

# 60+ professions across 10 sectors — (name, icon, group, base price)
CATEGORY_SEED = [
 ("Plumber","🔧","Home & Trades",15),("Electrician","⚡","Home & Trades",20),
 ("Builder","🧱","Home & Trades",25),("Painter","🎨","Home & Trades",12),
 ("Carpenter","🪚","Home & Trades",15),("Welder","🔥","Home & Trades",18),
 ("Roofer","🏠","Home & Trades",20),("Tiler","🧱","Home & Trades",16),
 ("Aircon Technician","❄️","Home & Trades",25),("Solar Installer","☀️","Home & Trades",30),
 ("Borehole Technician","💧","Home & Trades",35),("Gardener","🌿","Home & Trades",8),
 ("Cleaner","🧽","Home & Trades",8),("Pest Control","🐜","Home & Trades",20),
 ("Locksmith","🔑","Home & Trades",15),("Appliance Repair","🧺","Home & Trades",15),
 ("Generator Repair","🔌","Home & Trades",20),("Handyman","🛠️","Home & Trades",10),

 ("IT Technician","💻","Tech & Digital",15),("Web Developer","🌐","Tech & Digital",25),
 ("App Developer","📱","Tech & Digital",35),("Graphic Designer","🎨","Tech & Digital",15),
 ("Social Media Manager","📣","Tech & Digital",12),("Digital Marketer","📈","Tech & Digital",18),
 ("Data Entry Clerk","⌨️","Tech & Digital",6),("Virtual Assistant","🗂️","Tech & Digital",8),
 ("Content Writer","✍️","Tech & Digital",10),("Video Editor","🎬","Tech & Digital",20),
 ("Cybersecurity Consultant","🔐","Tech & Digital",40),("Network Engineer","🌐","Tech & Digital",30),

 ("Doctor","🩺","Health",10),("Nurse","💉","Health",8),("Dentist","🦷","Health",25),
 ("Pharmacist","💊","Health",10),("Physiotherapist","🦵","Health",20),
 ("Counsellor","🧠","Health",15),("Nutritionist","🥗","Health",12),("Caregiver","🤲","Health",10),

 ("Lawyer","⚖️","Legal & Finance",30),("Accountant","🧾","Legal & Finance",20),
 ("Bookkeeper","📒","Legal & Finance",12),("Tax Consultant","💰","Legal & Finance",25),
 ("Auditor","📊","Legal & Finance",30),("Insurance Broker","🛡️","Legal & Finance",18),

 ("Tutor","📚","Education",5),("Exam Coach","📝","Education",8),
 ("Language Teacher","🗣️","Education",8),("Music Teacher","🎵","Education",10),
 ("Computer Trainer","🖥️","Education",10),("Driving Instructor","🚗","Education",12),

 ("Photographer","📷","Creative & Media",30),("Videographer","🎥","Creative & Media",40),
 ("DJ","🎧","Creative & Media",50),("Makeup Artist","💄","Creative & Media",20),
 ("Hair Stylist","💇","Creative & Media",15),("Interior Designer","🛋️","Creative & Media",25),

 ("Caterer","🍲","Events",50),("Decorator","🎈","Events",40),
 ("Event Planner","🗓️","Events",60),("Security Guard","🛡️","Events",15),

 ("Courier","🚚","Transport",10),("Driver","🚗","Transport",15),("Mover","📦","Transport",25),
 ("Mechanic","🔧","Transport",20),("Panel Beater","🚙","Transport",25),("Car Wash","🧼","Transport",8),

 ("Business Consultant","💼","Business",40),("Project Manager","📋","Business",35),
 ("HR Consultant","👥","Business",30),("Sales Agent","📞","Business",10),
]

DEFAULT_SETTINGS = [
 ("site_name","ProConnect"),
 ("ecocash_number",""),
 ("ecocash_name",""),
 ("whatsapp_country","263"),
 ("deposit_percent","50"),
 ("support_phone",""),
 ("payment_note","Send the amount to the EcoCash number above, then paste the confirmation code below."),
]

def init_db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    if con.execute("SELECT COUNT(*) c FROM categories").fetchone()["c"] == 0:
        con.executemany("INSERT INTO categories(name,icon,grp,base_price,active) VALUES(?,?,?,?,1)",
                        CATEGORY_SEED)
    if con.execute("SELECT COUNT(*) c FROM settings").fetchone()["c"] == 0:
        con.executemany("INSERT INTO settings(key,value) VALUES(?,?)", DEFAULT_SETTINGS)
    if con.execute("SELECT COUNT(*) c FROM users WHERE role='admin'").fetchone()["c"] == 0:
        phone = os.environ.get("ADMIN_PHONE", "0770000000")
        pwd = os.environ.get("ADMIN_PASSWORD", "admin123")
        con.execute("INSERT INTO users(role,first_name,surname,phone,email,password_hash,status,created_at)"
                    " VALUES('admin','Site','Administrator',?,?,?,'approved',?)",
                    (phone, "admin@proconnect.local", generate_password_hash(pwd), now()))
        print("\n" + "="*60)
        print("  ADMIN ACCOUNT CREATED")
        print(f"  Phone:    {phone}")
        print(f"  Password: {pwd}")
        print("  ⚠  Change this immediately in /profile after first login")
        print("="*60 + "\n")
    con.commit()
    con.close()

# ------------------------------------------------------------------ AUTH
def current_user():
    if "uid" not in session:
        return None
    if "cu" not in g:
        g.cu = row("SELECT * FROM users WHERE id=?", (session["uid"],))
        if g.cu and g.cu["is_blocked"]:
            session.clear()
            g.cu = None
    return g.cu

def login_required(*roles):
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            u = current_user()
            if not u:
                flash("Please log in to continue.", "err")
                return redirect(url_for("login", nxt=request.path))
            if roles and u["role"] not in roles:
                abort(403)
            return fn(*a, **kw)
        return wrapper
    return deco

def save_upload(file, prefix, allowed):
    if not file or not file.filename:
        return None
    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in allowed:
        raise ValueError(f"{file.filename}: only {', '.join(sorted(allowed))} allowed")
    name = f"{prefix}_{secrets.token_hex(8)}.{ext}"
    file.save(os.path.join(UPLOAD_DIR, secure_filename(name)))
    return name

# ------------------------------------------------------------------ STYLE
CSS = """
*{margin:0;padding:0;box-sizing:border-box;font-family:'Segoe UI',Arial,sans-serif}
body{background:#f5f7fb;color:#0a1a3c;font-size:14.5px}
a{color:#0a1a3c;text-decoration:none}
header.top{background:#fff;padding:12px 4%;display:flex;justify-content:space-between;align-items:center;
  gap:14px;flex-wrap:wrap;border-bottom:3px solid #f5b301;position:sticky;top:0;z-index:99;
  box-shadow:0 2px 10px rgba(10,26,60,.06)}
.logo{font-size:23px;font-weight:900}.logo span{color:#f5b301}
nav.main{display:flex;flex-wrap:wrap;gap:4px}
nav.main a{margin:0 8px;font-weight:600;font-size:13.5px;padding:4px 0}
nav.main a:hover{color:#b8860b}
.hsearch{display:flex;gap:6px;align-items:center}
.hsearch input{padding:8px 12px;border:1px solid #d7dfea;border-radius:20px;font-size:13px;width:170px;font-family:inherit}
.btn{background:#f5b301;color:#0a1a3c;padding:10px 20px;border-radius:22px;font-weight:800;
  border:none;cursor:pointer;font-size:13.5px;display:inline-block;font-family:inherit;text-align:center}
.btn:hover{filter:brightness(1.05)}
.btn-dark{background:#0a1a3c;color:#fff}
.btn-red{background:#c62828;color:#fff}
.btn-green{background:#1e8e3e;color:#fff}
.btn-ghost{background:transparent;border:2px solid #f5b301;color:#0a1a3c}
.btn-sm{padding:6px 12px;font-size:12px;border-radius:14px}
.wrap{max-width:1100px;margin:0 auto;padding:24px 4%}
.panel{background:#fff;border:1px solid #e3e9f2;border-radius:14px;padding:20px;
  margin-bottom:18px;box-shadow:0 2px 10px rgba(10,26,60,.05)}
.panel h2{font-size:19px;margin-bottom:6px}
.panel h3{font-size:15.5px;margin-bottom:6px}
.sub{color:#5a6b86;font-size:13px;line-height:1.5}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:14px}
.stat{background:#fff;border:1px solid #e3e9f2;border-radius:14px;padding:16px}
.stat b{display:block;font-size:26px;margin:4px 0}
.stat small{color:#5a6b86;font-size:11.5px;font-weight:700;text-transform:uppercase;letter-spacing:.5px}
label.lbl{display:block;font-size:12.5px;font-weight:700;color:#43536e;margin-top:11px}
.field{width:100%;padding:11px;margin-top:5px;border:1px solid #d7dfea;border-radius:9px;
  font-size:14px;background:#fbfcfe;color:#0a1a3c;font-family:inherit}
.field:focus{outline:2px solid #f5b301;outline-offset:1px}
textarea.field{resize:vertical}
.two{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.three{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}
table{width:100%;border-collapse:collapse;font-size:13px}
th{text-align:left;background:#eef2f8;padding:9px;font-size:11.5px;text-transform:uppercase;
  letter-spacing:.4px;color:#43536e;white-space:nowrap}
td{padding:9px;border-bottom:1px solid #eef2f8;vertical-align:top}
tr:hover td{background:#fafcff}
.tag{display:inline-block;background:#eef2f8;font-size:11px;font-weight:800;
  padding:3px 9px;border-radius:12px;margin:2px 4px 2px 0;white-space:nowrap}
.tag.ok{background:#e7f7ee;color:#0a7a3d}.tag.warn{background:#fff4d6;color:#8a6100}
.tag.bad{background:#fdecec;color:#b3261e}.tag.info{background:#e8f0fe;color:#1257c4}
.msg{padding:11px 15px;border-radius:10px;font-weight:600;font-size:13.5px;margin-bottom:14px;
  background:#e7f7ee;color:#0a7a3d;border:1px solid #b9e6cc}
.msg.err{background:#fdecec;color:#b3261e;border-color:#f7c9c6}
.msg.info{background:#e8f0fe;color:#1257c4;border-color:#c3d7fb}
.empty{text-align:center;color:#6b7a94;padding:26px;font-size:14px}
.avatar{width:44px;height:44px;border-radius:50%;background:#0a1a3c;color:#f5b301;
  display:flex;align-items:center;justify-content:center;font-weight:900;flex:0 0 44px}
.pro-top{display:flex;gap:12px;align-items:center}
.wa{background:#25D366;color:#fff !important;padding:8px 14px;border-radius:20px;
  font-weight:800;font-size:12.5px;display:inline-block;margin:4px 4px 0 0}
.bubble{background:#fff;border:1px solid #e3e9f2;border-radius:12px;padding:11px 14px;
  margin-bottom:9px;max-width:78%;font-size:13.5px;line-height:1.5}
.bubble.me{background:#0a1a3c;color:#fff;margin-left:auto}
.bubble .t{display:block;font-size:10.5px;opacity:.65;margin-top:5px}
.thread{display:flex;flex-direction:column;max-height:460px;overflow-y:auto;padding:6px 2px}
/* hero */
.hero{background:#232323;color:#fff;display:flex;align-items:center;padding:0 4%;min-height:560px;
  position:relative;overflow:hidden;flex-wrap:wrap}
.hero-left{flex:1;z-index:2;max-width:520px;min-width:280px;padding:34px 0}
.hero-left h1{font-size:50px;line-height:1.05;font-weight:900}
.hero-left h1 span{color:#f5b301}
.hero-left p{margin:16px 0 22px;font-size:15.5px;opacity:.9;line-height:1.5}
.hero-man{flex:1;display:flex;justify-content:center;z-index:1;min-width:240px}
.hero-man img{width:100%;max-width:480px;height:520px;object-fit:cover;object-position:top;
  mask-image:linear-gradient(to right,transparent 0%,black 15%);
  -webkit-mask-image:linear-gradient(to right,transparent 0%,black 15%)}
.calc{width:340px;flex:0 0 340px;background:#1e1e1e;border-radius:16px;padding:20px;
  box-shadow:0 10px 40px rgba(0,0,0,.5);border:1px solid #333;z-index:2;margin:20px 0 20px 20px}
.calc h3{color:#fff}
.calc label{display:block;margin-top:13px;font-size:12.5px;color:#ccc;font-weight:600}
.calc select,.calc input{width:100%;padding:12px;margin-top:6px;border-radius:10px;
  border:1px solid #444;background:#2a2a2a;color:#fff;font-size:14.5px;font-family:inherit}
.calc .total{background:#f5b301;color:#0a1a3c;padding:14px;border-radius:10px;
  margin-top:14px;text-align:center;font-weight:900;font-size:14px;line-height:1.45}
.cat-card{background:#fff;border:1px solid #e3e9f2;border-radius:14px;padding:16px;
  text-align:center;transition:.18s}
.cat-card:hover{transform:translateY(-3px);box-shadow:0 10px 24px rgba(10,26,60,.12)}
.cat-card .ico{font-size:34px}
.cat-card .from{font-weight:800;color:#0a7a3d;font-size:13px;margin-top:6px}
.sec-title{font-size:24px;text-align:center;margin-bottom:6px}
footer{background:#111;color:#aaa;text-align:center;padding:20px;font-size:12.5px;margin-top:20px}
@media(max-width:900px){
 .hero{flex-direction:column;padding:0 4%}.hero-left h1{font-size:34px}
 .hero-man img{height:300px;mask-image:none;-webkit-mask-image:none}
 .calc{width:100%;flex:1 1 auto;margin:10px 0 24px}
 .two,.three{grid-template-columns:1fr}
 .hsearch input{width:120px}
 nav.main a{margin:0 6px;font-size:12.5px}
}
"""

def flash_html():
    out = ""
    for cat, msg in get_flashed():
        cls = "err" if cat == "err" else ("info" if cat == "info" else "")
        out += f'<div class="msg {cls}">{msg}</div>'
    return out

def get_flashed():
    from flask import get_flashed_messages
    return get_flashed_messages(with_categories=True)

def nav(u):
    if not u:
        links = [("/","Home"),("/pros","Find a Pro"),("/jobs","Open Jobs"),("/register","Become a Pro")]
        right = '<a href="/login" style="font-weight:700;margin-right:12px">Login</a>' \
                '<a class="btn" href="/post-job">Post a Job</a>'
    elif u["role"] == "admin":
        links = [("/admin","Dashboard"),("/admin/approvals","Approvals"),
                 ("/admin/payments","Payments"),("/admin/users","Users"),
                 ("/admin/prices","Prices"),("/admin/settings","Settings"),
                 ("/admin/logs","Audit Log"),("/messages","Messages")]
        right = '<a class="btn btn-sm btn-dark" href="/logout">Logout</a>'
    elif u["role"] == "pro":
        links = [("/dashboard","Dashboard"),("/jobs","Find Jobs"),("/my-jobs","My Jobs"),
                 ("/messages","Messages"),("/profile","Profile")]
        right = '<a class="btn btn-sm btn-dark" href="/logout">Logout</a>'
    else:
        links = [("/dashboard","Dashboard"),("/post-job","Post a Job"),("/my-jobs","My Jobs"),
                 ("/messages","Messages"),("/profile","Profile")]
        right = '<a class="btn btn-sm btn-dark" href="/logout">Logout</a>'

    lh = "".join(f'<a href="{h}">{t}</a>' for h, t in links)
    search = ""
    if u:
        search = f"""<form class="hsearch" method="GET" action="/search">
          <input name="q" placeholder="Search anything…" value="{request.args.get('q','')}">
          <button class="btn btn-sm" type="submit">Go</button></form>"""
    return f"""<header class="top">
      <a href="/" class="logo">Pro<span>Connect</span></a>
      <nav class="main">{lh}</nav>
      {search}
      <div>{right}</div>
    </header>"""

def layout(body, title="ProConnect"):
    u = current_user()
    site = setting("site_name", "ProConnect")
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} — {site}</title><style>{CSS}</style></head><body>
{nav(u)}{flash_html()}{body}
<footer>{site} © {datetime.now().year} • Harare • Bulawayo • Gweru • Mutare &nbsp;|&nbsp;
Data stored locally in proconnect.db</footer></body></html>"""

def badge(status):
    m = {"pending": "warn", "approved": "ok", "rejected": "bad", "open": "info",
         "assigned": "warn", "in_progress": "info", "completed": "ok", "cancelled": "bad",
         "offer": "warn", "agreed": "info", "payment_submitted": "warn",
         "paid": "ok", "declined": "bad"}
    return f'<span class="tag {m.get(status,"")}">{status.replace("_"," ")}</span>'

# ------------------------------------------------------------------ HOME
@app.route("/")
def home():
    cats = rows("SELECT * FROM categories WHERE active=1 ORDER BY grp,name")
    groups = {}
    for c in cats:
        groups.setdefault(c["grp"], []).append(c)

    cat = request.args.get("cat", "Plumber")
    city = request.args.get("city", "Harare")
    sel = row("SELECT * FROM categories WHERE name=?", (cat,))
    if not sel:
        sel = row("SELECT * FROM categories WHERE active=1 ORDER BY name LIMIT 1")
        cat = sel["name"] if sel else "Plumber"
    price = sel["base_price"] if sel else 15

    options = "".join(
        f'<option{" selected" if c["name"]==cat else ""}>{c["name"]}</option>'
        for c in cats)
    cities = ["Harare","Bulawayo","Gweru","Mutare","Remote / Online"]
    city_opts = "".join(
        f'<option{" selected" if c==city else ""}>{c}</option>' for c in cities)

    cat_html = ""
    for grp, items in groups.items():
        cat_html += f'<h3 style="margin:20px 0 4px;font-size:15px;color:#43536e">{grp}</h3><div class="grid">'
        for c in items:
            cat_html += f"""<a class="cat-card" href="/pros?category={c['name']}">
              <div class="ico">{c['icon']}</div><h3 style="font-size:14.5px">{c['name']}</h3>
              <div class="from">From {money(c['base_price'])}</div></a>"""
        cat_html += "</div>"

    open_jobs = rows("""SELECT j.*, u.first_name, u.surname FROM jobs j
                        JOIN users u ON u.id=j.client_id
                        WHERE j.status='open' ORDER BY j.id DESC LIMIT 4""")
    job_html = "".join(f"""<div class="panel" style="margin:0">
        <h3>{j['title']}</h3>
        <div class="sub">{j['category']} • {j['city']} • {money(j['budget']) if j['budget'] else 'Open budget'} • {j['created_at']}</div>
        <p class="sub" style="margin-top:6px">{(j['description'] or '')[:140]}</p>
        <a class="btn btn-sm btn-dark" style="margin-top:10px" href="/job/{j['id']}">View job</a>
      </div>""" for j in open_jobs) or '<div class="empty">No jobs posted yet. Be the first!</div>'

    body = f"""
    <section class="hero">
      <div class="hero-left">
        <h1>Fast &amp;<br>Trusted<br><span>Professional<br>Services</span></h1>
        <p>Zimbabwe's verified marketplace for 60+ professions — trades, tech, health,
           legal, education and more. Every professional is ID-checked and admin-approved.</p>
        <a href="/pros" class="btn">Find a Pro Now →</a>
        <a href="/register" class="btn btn-ghost" style="background:transparent;border:2px solid #f5b301;color:#fff">Sign Up As Pro</a>
        <div style="display:flex;gap:16px;margin-top:18px;font-size:12.5px;opacity:.85;flex-wrap:wrap">
          <span>✓ Verified documents</span><span>✓ EcoCash payments</span><span>✓ Admin protected</span>
        </div>
      </div>
      <div class="hero-man">
        <img src="https://images.unsplash.com/photo-1622253692010-333f2da6031d?w=900&q=80" alt="Professional">
      </div>
      <form class="calc" method="GET" action="/">
        <h3>Find Your Pro</h3>
        <small style="color:#aaa">Instant estimate. No hidden fees.</small>
        <label>What do you need?</label>
        <select name="cat" onchange="this.form.submit()">{options}</select>
        <label>Where are you?</label>
        <select name="city" onchange="this.form.submit()">{city_opts}</select>
        <div class="total">Estimated from<br>
          <span style="font-size:22px">{money(price)} • Pay via EcoCash</span></div>
        <button class="btn" type="submit" formaction="/pros"
          style="width:100%;margin-top:14px;padding:14px;font-size:15px">Find {cat} Now →</button>
      </form>
    </section>

    <div class="wrap">
      <div class="panel">
        <h2 class="sec-title">Browse All Services</h2>
        <p class="sub" style="text-align:center">{len(cats)} professions available</p>
        {cat_html}
      </div>

      <div class="panel">
        <h2>Latest Open Jobs</h2>
        <p class="sub">Real requests from clients — pros can send an offer.</p>
        <div class="grid" style="margin-top:14px">{job_html}</div>
        <div style="text-align:center;margin-top:16px"><a class="btn btn-dark" href="/jobs">All open jobs →</a></div>
      </div>
    </div>"""
    return layout(body, "Home")

# ------------------------------------------------------------------ AUTH ROUTES
@app.route("/register", methods=["GET", "POST"])
def register():
    cats = rows("SELECT name FROM categories WHERE active=1 ORDER BY grp,name")
    prof_opts = "".join(f"<option>{c['name']}</option>" for c in cats)
    v = request.form

    if request.method == "POST":
        role = "pro" if v.get("role") == "pro" else "client"
        first = v.get("first_name","").strip()
        sur = v.get("surname","").strip()
        phone = v.get("phone","").strip()
        email = v.get("email","").strip()
        addr = v.get("address","").strip()
        dob = v.get("dob","").strip()
        idno = v.get("id_number","").strip()
        prof = v.get("profession","").strip()
        pwd = v.get("password","")
        pwd2 = v.get("password2","")

        err = None
        if len(first) < 2 or len(sur) < 2: err = "Enter your full name and surname."
        elif len(phone) < 9: err = "Enter a valid phone number."
        elif not email or "@" not in email: err = "Enter a valid email address."
        elif len(idno) < 4: err = "Enter your national ID number."
        elif not dob: err = "Enter your date of birth."
        elif len(addr) < 5: err = "Enter an address we can contact you at."
        elif len(pwd) < 6: err = "Password must be at least 6 characters."
        elif pwd != pwd2: err = "Passwords do not match."
        elif row("SELECT id FROM users WHERE phone=?", (phone,)): err = "That phone number is already registered."
        elif role == "pro" and not prof: err = "Select your profession."

        id_doc = cert_doc = selfie = None
        if not err and role == "pro":
            try:
                id_doc = save_upload(request.files.get("id_doc"), "id", DOC_EXT)
                cert_doc = save_upload(request.files.get("cert_doc"), "cert", DOC_EXT)
                selfie = save_upload(request.files.get("selfie"), "selfie", IMG_EXT)
            except ValueError as ex:
                err = str(ex)
            if not err and not (id_doc and cert_doc and selfie):
                err = "Professionals must upload: national ID, certificate of profession, and a selfie."

        if err:
            flash(err, "err")
        else:
            uid = run("""INSERT INTO users(role,first_name,surname,profession,id_number,phone,
                        email,address,dob,password_hash,status,id_doc,cert_doc,selfie,created_at)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (role, first, sur, prof if role=="pro" else None, idno, phone, email,
                       addr, dob, generate_password_hash(pwd),
                       "pending" if role == "pro" else "approved",
                       id_doc, cert_doc, selfie, now()))
            session["uid"] = uid
            if role == "pro":
                flash("Account created! Your documents are with the administrator for verification.", "info")
                return redirect(url_for("pro_dash"))
            flash("Welcome to ProConnect! You can post your first job now.")
            return redirect(url_for("client_dash"))

    body = f"""
    <div class="wrap"><div class="panel" style="max-width:660px;margin:0 auto">
      <h2>Create Your Account</h2>
      <p class="sub">Clients are approved instantly. Professionals need document verification by the administrator.</p>
      <form method="POST" enctype="multipart/form-data">
        <label class="lbl">I am registering as</label>
        <select class="field" name="role" id="roleSel" onchange="document.getElementById('docs').style.display = this.value==='pro'?'block':'none'">
          <option value="client">A Client — I want to hire</option>
          <option value="pro">A Professional — I want work</option>
        </select>

        <div class="two">
          <div><label class="lbl">Name *</label>
            <input class="field" name="first_name" value="{v.get('first_name','')}" required></div>
          <div><label class="lbl">Surname *</label>
            <input class="field" name="surname" value="{v.get('surname','')}" required></div>
        </div>
        <div class="two">
          <div><label class="lbl">National ID number *</label>
            <input class="field" name="id_number" value="{v.get('id_number','')}" placeholder="63-1234567 A 00" required></div>
          <div><label class="lbl">Date of birth *</label>
            <input class="field" type="date" name="dob" value="{v.get('dob','')}" required></div>
        </div>
        <div class="two">
          <div><label class="lbl">Phone number *</label>
            <input class="field" name="phone" value="{v.get('phone','')}" placeholder="0771234567" required></div>
          <div><label class="lbl">Email *</label>
            <input class="field" type="email" name="email" value="{v.get('email','')}" required></div>
        </div>
        <label class="lbl">Address we can contact you at *</label>
        <input class="field" name="address" value="{v.get('address','')}" placeholder="House no, street, suburb, city" required>
        <label class="lbl">Profession (professionals only)</label>
        <select class="field" name="profession"><option value="">— select —</option>{prof_opts}</select>

        <div class="two">
          <div><label class="lbl">Password *</label>
            <input class="field" type="password" name="password" required></div>
          <div><label class="lbl">Confirm password *</label>
            <input class="field" type="password" name="password2" required></div>
        </div>

        <div id="docs" style="display:none;background:#f7f9fd;border:1px dashed #c9d5e8;
             border-radius:12px;padding:14px;margin-top:16px">
          <h3>📄 Verification Documents</h3>
          <p class="sub">All three are required. The administrator reviews them before your profile goes live.</p>
          <label class="lbl">National ID (PDF or image) *</label>
          <input class="field" type="file" name="id_doc" accept=".pdf,.png,.jpg,.jpeg,.webp">
          <label class="lbl">Certificate of profession (PDF or image) *</label>
          <input class="field" type="file" name="cert_doc" accept=".pdf,.png,.jpg,.jpeg,.webp">
          <label class="lbl">Selfie holding your ID (image) *</label>
          <input class="field" type="file" name="selfie" accept=".png,.jpg,.jpeg,.webp">
        </div>

        <button class="btn" type="submit" style="width:100%;margin-top:18px;padding:14px;font-size:15px">
          Create Account →</button>
      </form>
      <p class="sub" style="text-align:center;margin-top:14px">
        Already registered? <a href="/login" style="font-weight:800">Log in</a></p>
    </div></div>"""
    return layout(body, "Register")

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        phone = request.form.get("phone","").strip()
        pwd = request.form.get("password","")
        u = row("SELECT * FROM users WHERE phone=?", (phone,))
        if not u or not check_password_hash(u["password_hash"], pwd):
            flash("Wrong phone number or password.", "err")
        elif u["is_blocked"]:
            flash("This account has been blocked by the administrator.", "err")
        else:
            session.clear()
            session["uid"] = u["id"]
            flash(f"Welcome back, {u['first_name']}!")
            nxt = request.args.get("nxt")
            return redirect(nxt or url_for("dashboard"))
    body = """<div class="wrap"><div class="panel" style="max-width:400px;margin:0 auto">
      <h2>Login</h2><p class="sub">Use the phone number you registered with.</p>
      <form method="POST">
        <label class="lbl">Phone number</label>
        <input class="field" name="phone" placeholder="0771234567" required>
        <label class="lbl">Password</label>
        <input class="field" type="password" name="password" required>
        <button class="btn" type="submit" style="width:100%;margin-top:16px;padding:13px">Login →</button>
      </form>
      <p class="sub" style="text-align:center;margin-top:14px">
        No account? <a href="/register" style="font-weight:800">Register</a></p>
    </div></div>"""
    return layout(body, "Login")

@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("home"))

@app.route("/dashboard")
@login_required()
def dashboard():
    u = current_user()
    return redirect({"admin": "/admin", "pro": "/dashboard/pro", "client": "/dashboard/client"}[u["role"]])

# ------------------------------------------------------------------ CLIENT
@app.route("/dashboard/client")
@login_required("client")
def client_dash():
    u = current_user()
    my_jobs = rows("SELECT * FROM jobs WHERE client_id=? ORDER BY id DESC", (u["id"],))
    open_n = sum(1 for j in my_jobs if j["status"] == "open")
    offers = row("""SELECT COUNT(*) c FROM bookings b JOIN jobs j ON j.id=b.job_id
                    WHERE j.client_id=? AND b.status='offer'""", (u["id"],))["c"]
    to_pay = row("""SELECT COUNT(*) c FROM bookings WHERE client_id=? AND status='agreed'""",
                 (u["id"],))["c"]
    unread = row("SELECT COUNT(*) c FROM messages WHERE receiver_id=? AND read_at IS NULL",
                 (u["id"],))["c"]

    rows_html = "".join(f"""<tr><td><a href="/job/{j['id']}"><b>{j['title']}</b></a></td>
      <td>{j['category']}</td><td>{j['city']}</td><td>{money(j['budget']) if j['budget'] else 'Open'}</td>
      <td>{badge(j['status'])}</td><td>{j['created_at']}</td></tr>""" for j in my_jobs[:8]) \
      or '<tr><td colspan="6" class="empty">No jobs yet — post your first one!</td></tr>'

    body = f"""<div class="wrap">
      <h2 style="margin-bottom:4px">Client Dashboard</h2>
      <p class="sub">Hello {u['first_name']} {u['surname']} • {u['phone']}</p>
      <div class="grid" style="margin:16px 0">
        <div class="stat"><small>My Jobs</small><b>{len(my_jobs)}</b></div>
        <div class="stat"><small>Open Jobs</small><b>{open_n}</b></div>
        <div class="stat"><small>New Offers</small><b>{offers}</b></div>
        <div class="stat"><small>Awaiting Payment</small><b>{to_pay}</b></div>
        <div class="stat"><small>Unread Messages</small><b>{unread}</b></div>
      </div>
      <div class="panel">
        <h2>My Recent Jobs</h2>
        <table><tr><th>Job</th><th>Service</th><th>City</th><th>Budget</th><th>Status</th><th>Posted</th></tr>
        {rows_html}</table>
        <div style="margin-top:14px"><a class="btn" href="/post-job">+ Post a New Job</a></div>
      </div></div>"""
    return layout(body, "Client Dashboard")

@app.route("/post-job", methods=["GET", "POST"])
@login_required("client")
def post_job():
    u = current_user()
    cats = rows("SELECT name,icon,grp,base_price FROM categories WHERE active=1 ORDER BY grp,name")
    opts = "".join(f"<option>{c['name']}</option>" for c in cats)
    cities = ["Harare","Bulawayo","Gweru","Mutare","Remote / Online"]
    city_opts = "".join(f"<option>{c}</option>" for c in cities)

    if request.method == "POST":
        title = request.form.get("title","").strip()
        catg = request.form.get("category","").strip()
        city = request.form.get("city","").strip()
        desc = request.form.get("description","").strip()
        budget = request.form.get("budget","").strip()
        phone = request.form.get("phone","").strip() or u["phone"]
        if len(title) < 5:
            flash("Give the job a clear title (at least 5 characters).", "err")
        else:
            jid = run("""INSERT INTO jobs(client_id,title,category,city,description,budget,phone,
                         status,created_at) VALUES(?,?,?,?,?,?,?,'open',?)""",
                      (u["id"], title, catg, city, desc, budget, phone, now()))
            flash("Your job is live! Professionals can now send you offers.")
            return redirect(url_for("job_detail", jid=jid))

    body = f"""<div class="wrap"><div class="panel" style="max-width:600px;margin:0 auto">
      <h2>Post a Job — Free</h2>
      <p class="sub">Takes 60 seconds. Verified pros will send you offers with their price.</p>
      <form method="POST">
        <label class="lbl">Job title *</label>
        <input class="field" name="title" placeholder="e.g. My geyser is not heating" required>
        <div class="two">
          <div><label class="lbl">Service needed</label>
            <select class="field" name="category">{opts}</select></div>
          <div><label class="lbl">City</label>
            <select class="field" name="city">{city_opts}</select></div>
        </div>
        <div class="two">
          <div><label class="lbl">Budget (optional)</label>
            <input class="field" name="budget" placeholder="e.g. 25"></div>
          <div><label class="lbl">Contact phone</label>
            <input class="field" name="phone" value="{u['phone']}"></div>
        </div>
        <label class="lbl">Details</label>
        <textarea class="field" name="description" rows="4"
          placeholder="Describe the problem, access, timing…"></textarea>
        <button class="btn" type="submit" style="width:100%;margin-top:16px;padding:14px">Post Job →</button>
      </form></div></div>"""
    return layout(body, "Post a Job")

@app.route("/my-jobs")
@login_required()
def my_jobs():
    u = current_user()
    if u["role"] == "client":
        data = rows("""SELECT j.*, (SELECT COUNT(*) FROM bookings b WHERE b.job_id=j.id) offers
                       FROM jobs j WHERE j.client_id=? ORDER BY j.id DESC""", (u["id"],))
        head = "<tr><th>Job</th><th>Service</th><th>City</th><th>Status</th><th>Offers</th><th></th></tr>"
        body_rows = "".join(f"""<tr><td><b>{d['title']}</b></td><td>{d['category']}</td>
          <td>{d['city']}</td><td>{badge(d['status'])}</td><td>{d['offers']}</td>
          <td><a class="btn btn-sm btn-dark" href="/job/{d['id']}">Open</a></td></tr>""" for d in data) \
          or '<tr><td colspan="6" class="empty">No jobs posted yet.</td></tr>'
    else:
        data = rows("""SELECT b.*, j.title, j.city, j.status jstatus FROM bookings b
                       JOIN jobs j ON j.id=b.job_id WHERE b.pro_id=? ORDER BY b.id DESC""", (u["id"],))
        head = "<tr><th>Job</th><th>City</th><th>My Offer</th><th>Status</th><th></th></tr>"
        body_rows = "".join(f"""<tr><td><b>{d['title']}</b></td><td>{d['city']}</td>
          <td>{money(d['amount'])}</td><td>{badge(d['status'])}</td>
          <td><a class="btn btn-sm btn-dark" href="/job/{d['job_id']}">Open</a></td></tr>""" for d in data) \
          or '<tr><td colspan="5" class="empty">You have not sent any offers yet.</td></tr>'

    body = f"""<div class="wrap"><div class="panel">
      <h2>My {'Jobs' if u['role']=='client' else 'Offers & Jobs'}</h2>
      <p class="sub">Everything you have posted or offered on.</p>
      <table style="margin-top:12px">{head}{body_rows}</table>
      </div></div>"""
    return layout(body, "My Jobs")

# ------------------------------------------------------------------ JOBS
@app.route("/jobs")
def jobs():
    u = current_user()
    q = request.args.get("q","").strip()
    city = request.args.get("city","").strip()
    cat = request.args.get("category","").strip()

    sql = """SELECT j.*, u.first_name, u.surname FROM jobs j JOIN users u ON u.id=j.client_id
             WHERE j.status='open'"""
    args = []
    if q:
        sql += " AND (j.title LIKE ? OR j.description LIKE ?)"
        args += [like(q), like(q)]
    if city:
        sql += " AND j.city=?"; args.append(city)
    if cat:
        sql += " AND j.category=?"; args.append(cat)
    sql += " ORDER BY j.id DESC"
    data = rows(sql, args)

    cats = rows("SELECT name FROM categories WHERE active=1 ORDER BY name")
    cat_opts = "".join(f'<option{" selected" if c["name"]==cat else ""}>{c["name"]}</option>' for c in cats)
    cities = ["Harare","Bulawayo","Gweru","Mutare","Remote / Online"]
    city_opts = "".join(f'<option{" selected" if c==city else ""}>{c}</option>' for c in cities)

    cards = ""
    for j in data:
        act = ""
        if u and u["role"] == "pro":
            if u["status"] != "approved":
                act = '<span class="tag warn">Verify your account to send offers</span>'
            else:
                act = f'<a class="btn btn-sm" href="/job/{j["id"]}">Send an offer →</a>'
        elif not u:
            act = '<a class="btn btn-sm btn-ghost" href="/login">Log in to offer</a>'
        cards += f"""<div class="panel" style="margin:0">
          <h3>{j['title']}</h3>
          <div class="sub">{j['category']} • {j['city']} • {money(j['budget']) if j['budget'] else 'Open budget'} • {j['created_at']}</div>
          <p class="sub" style="margin:8px 0">{(j['description'] or '')[:200]}</p>
          <span class="tag info">{j['category']}</span><span class="tag">{j['city']}</span>
          <div style="margin-top:10px">{act}</div></div>"""

    body = f"""<div class="wrap">
      <h2 style="margin-bottom:4px">Open Jobs</h2>
      <p class="sub">{len(data)} job(s) available</p>
      <div class="panel"><form method="GET" style="display:flex;gap:10px;flex-wrap:wrap;align-items:flex-end">
        <div style="flex:1;min-width:150px"><label class="lbl">Search</label>
          <input class="field" name="q" value="{q}" placeholder="Title or keyword"></div>
        <div><label class="lbl">Service</label>
          <select class="field" name="category"><option value="">All</option>{cat_opts}</select></div>
        <div><label class="lbl">City</label>
          <select class="field" name="city"><option value="">Any</option>{city_opts}</select></div>
        <button class="btn" type="submit">Filter</button></form></div>
      <div class="grid" style="margin-top:6px">{cards or '<div class="empty">No jobs match your filter.</div>'}</div>
    </div>"""
    return layout(body, "Open Jobs")

@app.route("/job/<int:jid>")
@login_required()
def job_detail(jid):
    u = current_user()
    j = row("""SELECT j.*, u.first_name, u.surname, u.phone cphone FROM jobs j
               JOIN users u ON u.id=j.client_id WHERE j.id=?""", (jid,))
    if not j:
        abort(404)
    is_client = (u["id"] == j["client_id"])
    is_pro = (u["role"] == "pro")

    offers = rows("""SELECT b.*, u.first_name, u.surname, u.profession, u.phone, u.rating,
                     u.rating_count, u.status ustatus FROM bookings b
                     JOIN users u ON u.id=b.pro_id WHERE b.job_id=? ORDER BY b.id DESC""", (jid,))
    mine = next((o for o in offers if o["pro_id"] == u["id"]), None) if is_pro else None
    paid = next((o for o in offers if o["status"] in ("paid","completed")), None)

    # offer form for pros
    offer_box = ""
    if is_pro and not mine and j["status"] == "open":
        if u["status"] == "approved":
            offer_box = f"""<div class="panel"><h3>Send an Offer</h3>
              <form method="POST" action="/job/{jid}/offer">
                <div class="two"><div><label class="lbl">Your price (USD)</label>
                  <input class="field" name="amount" type="number" step="0.01" min="1" required></div>
                  <div><label class="lbl">Note (optional)</label>
                  <input class="field" name="note" placeholder="When can you start?"></div></div>
                <button class="btn" type="submit" style="margin-top:12px">Send Offer →</button>
              </form></div>"""
        else:
            offer_box = '<div class="msg info">Your account is not verified yet — the admin must approve your documents before you can send offers.</div>'

    # offers list for client
    offers_html = ""
    if is_client:
        for o in offers:
            actions = ""
            if o["status"] == "offer" and j["status"] == "open":
                actions = f"""<form method="POST" action="/booking/{o['id']}/accept" style="display:inline">
                  <button class="btn btn-sm btn-green">Accept</button></form>
                  <form method="POST" action="/booking/{o['id']}/decline" style="display:inline">
                  <button class="btn btn-sm btn-red">Decline</button></form>"""
            actions += f'<a class="btn btn-sm btn-dark" href="/messages/{o["pro_id"]}">Message</a>'
            actions += f'<a class="wa btn-sm" href="{wa_link(o["phone"])}" target="_blank">WhatsApp</a>'
            offers_html += f"""<div class="panel" style="margin:0">
              <div class="pro-top"><div class="avatar">{o['first_name'][:1]}{o['surname'][:1]}</div>
                <div><h3 style="margin:0">{o['first_name']} {o['surname']}</h3>
                <div class="sub">{o['profession']} • ★ {o['rating']:.1f} ({o['rating_count']})</div></div></div>
              <p class="sub" style="margin:10px 0">{o['note'] or '—'}</p>
              <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px">
                <b style="font-size:18px">{money(o['amount'])}</b>{badge(o['status'])}</div>
              <div style="margin-top:10px">{actions}</div></div>"""

    # payment box
    pay_box = ""
    if is_client:
        agreed = next((o for o in offers if o["status"] == "agreed"), None)
        if agreed:
            eco = setting("ecocash_number")
            eco_name = setting("ecocash_name")
            pay_box = f"""<div class="panel" style="border:2px solid #f5b301">
              <h3>💵 Pay via EcoCash</h3>
              <p class="sub">{setting('payment_note')}</p>
              <div style="background:#0a1a3c;color:#fff;padding:16px;border-radius:12px;margin:12px 0">
                <div style="font-size:12px;opacity:.75;text-transform:uppercase;letter-spacing:.5px">EcoCash Number</div>
                <div style="font-size:26px;font-weight:900;color:#f5b301">{eco or 'Not configured yet'}</div>
                <div style="font-size:13px;opacity:.85">{eco_name}</div>
                <div style="margin-top:10px;font-size:15px">Amount: <b>{money(agreed['amount'])}</b></div>
              </div>
              <form method="POST" action="/booking/{agreed['id']}/pay">
                <div class="two">
                  <div><label class="lbl">EcoCash confirmation code *</label>
                    <input class="field" name="ref" placeholder="e.g. MP260712.1234.A56789" required></div>
                  <div><label class="lbl">Amount sent (USD) *</label>
                    <input class="field" name="amount" type="number" step="0.01" value="{agreed['amount']}" required></div>
                </div>
                <button class="btn" type="submit" style="margin-top:12px">Submit Payment for Approval →</button>
              </form>
              <p class="sub" style="margin-top:8px">The administrator confirms the payment before the pro is released to start.</p>
            </div>"""
        for o in offers:
            if o["status"] == "payment_submitted":
                pay_box += f"""<div class="msg info">Payment of {money(o['paid_amount'])} submitted
                  (ref <b>{o['payment_ref']}</b>). Waiting for administrator approval.</div>"""
            if o["status"] == "paid":
                pay_box += f"""<div class="panel"><h3>✅ Payment approved</h3>
                  <p class="sub">The pro has been released to start work. Mark complete when done.</p>
                  <form method="POST" action="/booking/{o['id']}/complete">
                    <button class="btn btn-green">Mark Job Complete</button></form></div>"""
            if o["status"] == "completed" and not row(
                    "SELECT id FROM ratings WHERE rater_id=? AND rated_id=?", (u["id"], o["pro_id"])):
                pay_box += f"""<div class="panel"><h3>⭐ Rate {o['first_name']} {o['surname']}</h3>
                  <form method="POST" action="/booking/{o['id']}/rate">
                    <div class="two"><div><label class="lbl">Score</label>
                      <select class="field" name="score">
                        <option value="5">★★★★★ Excellent</option><option value="4">★★★★ Good</option>
                        <option value="3">★★★ Okay</option><option value="2">★★ Poor</option>
                        <option value="1">★ Bad</option></select></div>
                      <div><label class="lbl">Comment</label>
                      <input class="field" name="comment" placeholder="Optional"></div></div>
                    <button class="btn" type="submit" style="margin-top:12px">Submit Rating</button>
                  </form></div>"""

    body = f"""<div class="wrap">
      <div class="panel">
        <div style="display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap">
          <div><h2>{j['title']}</h2>
            <div class="sub">{j['category']} • {j['city']} • Posted {j['created_at']}</div></div>
          <div>{badge(j['status'])}</div>
        </div>
        <p style="margin-top:12px">{j['description'] or 'No extra details.'}</p>
        <div style="margin-top:12px">
          <span class="tag info">Budget: {money(j['budget']) if j['budget'] else 'Open'}</span>
          <span class="tag">Client: {j['first_name']} {j['surname']}</span>
        </div>
        {"<div style='margin-top:12px'><a class='btn btn-sm btn-dark' href='/messages/" + str(j['client_id']) + "'>Message client</a> <a class='btn btn-sm wa' target='_blank' href='" + wa_link(j['cphone']) + "'>WhatsApp client</a></div>" if u['id'] != j['client_id'] else ""}
      </div>

      {offer_box}
      {pay_box}

      {('<h3 style="margin:14px 0 8px">Offers received (' + str(len(offers)) + ')</h3><div class="grid">' + offers_html + '</div>') if is_client and offers else ''}
      {('<div class="empty">No offers yet.</div>') if is_client and not offers else ''}
    </div>"""
    return layout(body, j["title"])

@app.route("/job/<int:jid>/offer", methods=["POST"])
@login_required("pro")
def send_offer(jid):
    u = current_user()
    if u["status"] != "approved":
        flash("Your account must be verified before you can send offers.", "err")
        return redirect(url_for("job_detail", jid=jid))
    j = row("SELECT * FROM jobs WHERE id=?", (jid,))
    if not j or j["status"] != "open":
        flash("This job is no longer open.", "err")
        return redirect(url_for("jobs"))
    try:
        amt = float(request.form.get("amount", 0))
    except ValueError:
        amt = 0
    if amt <= 0:
        flash("Enter a valid price.", "err")
        return redirect(url_for("job_detail", jid=jid))
    run("""INSERT INTO bookings(job_id,pro_id,client_id,amount,status,note,created_at)
           VALUES(?,?,?,?,'offer',?,?)""",
        (jid, u["id"], j["client_id"], amt, request.form.get("note","").strip(), now()))
    run("INSERT INTO messages(sender_id,receiver_id,job_id,body,created_at) VALUES(?,?,?,?,?)",
        (u["id"], j["client_id"], jid,
         f"I sent an offer of {money(amt)} for '{j['title']}'.", now()))
    flash("Offer sent! The client will be notified.")
    return redirect(url_for("job_detail", jid=jid))

@app.route("/booking/<int:bid>/accept", methods=["POST"])
@login_required("client")
def accept_offer(bid):
    u = current_user()
    b = row("""SELECT b.*, j.client_id jc, j.id jid FROM bookings b JOIN jobs j ON j.id=b.job_id
               WHERE b.id=?""", (bid,))
    if not b or b["jc"] != u["id"]:
        abort(403)
    run("UPDATE bookings SET status='agreed', decided_at=? WHERE id=?", (now(), bid))
    run("UPDATE bookings SET status='declined' WHERE job_id=? AND id!=? AND status='offer'", (b["jid"], bid))
    run("UPDATE jobs SET status='assigned' WHERE id=?", (b["jid"],))
    run("INSERT INTO messages(sender_id,receiver_id,job_id,body,created_at) VALUES(?,?,?,?,?)",
        (u["id"], b["pro_id"], b["jid"], "Your offer was accepted. Please await payment confirmation.", now()))
    flash("Offer accepted. Now pay via EcoCash to release the pro.")
    return redirect(url_for("job_detail", jid=b["jid"]))

@app.route("/booking/<int:bid>/decline", methods=["POST"])
@login_required("client")
def decline_offer(bid):
    u = current_user()
    b = row("""SELECT b.*, j.client_id jc FROM bookings b JOIN jobs j ON j.id=b.job_id WHERE b.id=?""", (bid,))
    if not b or b["jc"] != u["id"]:
        abort(403)
    run("UPDATE bookings SET status='declined', decided_at=? WHERE id=?", (now(), bid))
    flash("Offer declined.", "info")
    return redirect(url_for("job_detail", jid=b["job_id"]))

@app.route("/booking/<int:bid>/pay", methods=["POST"])
@login_required("client")
def submit_payment(bid):
    u = current_user()
    b = row("SELECT * FROM bookings WHERE id=? AND client_id=?", (bid, u["id"]))
    if not b or b["status"] != "agreed":
        flash("This booking cannot be paid right now.", "err")
        return redirect(url_for("my_jobs"))
    ref = request.form.get("ref","").strip()
    try:
        amt = float(request.form.get("amount", 0))
    except ValueError:
        amt = 0
    if len(ref) < 4 or amt <= 0:
        flash("Enter the EcoCash confirmation code and the amount you sent.", "err")
        return redirect(url_for("job_detail", jid=b["job_id"]))
    run("""UPDATE bookings SET status='payment_submitted', payment_ref=?, paid_amount=?,
           submitted_at=? WHERE id=?""", (ref, amt, now(), bid))
    flash("Payment submitted. The administrator will confirm it shortly.", "info")
    return redirect(url_for("job_detail", jid=b["job_id"]))

@app.route("/booking/<int:bid>/complete", methods=["POST"])
@login_required("client")
def complete_job(bid):
    u = current_user()
    b = row("SELECT * FROM bookings WHERE id=? AND client_id=?", (bid, u["id"]))
    if not b or b["status"] != "paid":
        flash("Payment must be approved first.", "err")
        return redirect(url_for("my_jobs"))
    run("UPDATE bookings SET status='completed', decided_at=? WHERE id=?", (now(), bid))
    run("UPDATE jobs SET status='completed' WHERE id=?", (b["job_id"],))
    flash("Job marked complete. Please rate the professional.")
    return redirect(url_for("job_detail", jid=b["job_id"]))

@app.route("/booking/<int:bid>/rate", methods=["POST"])
@login_required("client")
def rate_pro(bid):
    u = current_user()
    b = row("SELECT * FROM bookings WHERE id=? AND client_id=?", (bid, u["id"]))
    if not b:
        abort(403)
    try:
        score = max(1, min(5, int(request.form.get("score", 5))))
    except ValueError:
        score = 5
    if row("SELECT id FROM ratings WHERE rater_id=? AND rated_id=?", (u["id"], b["pro_id"])):
        flash("You already rated this professional.", "info")
    else:
        run("INSERT INTO ratings(rater_id,rated_id,score,comment,created_at) VALUES(?,?,?,?,?)",
            (u["id"], b["pro_id"], score, request.form.get("comment","").strip(), now()))
        p = row("SELECT rating, rating_count FROM users WHERE id=?", (b["pro_id"],))
        new_count = p["rating_count"] + 1
        new_avg = (p["rating"] * p["rating_count"] + score) / new_count
        run("UPDATE users SET rating=?, rating_count=? WHERE id=?",
            (round(new_avg, 2), new_count, b["pro_id"]))
        flash("Thank you for rating!")
    return redirect(url_for("job_detail", jid=b["job_id"]))

# ------------------------------------------------------------------ PRO
@app.route("/dashboard/pro")
@login_required("pro")
def pro_dash():
    u = current_user()
    offers = row("SELECT COUNT(*) c FROM bookings WHERE pro_id=?", (u["id"],))["c"]
    won = row("SELECT COUNT(*) c FROM bookings WHERE pro_id=? AND status IN ('paid','completed')",
              (u["id"],))["c"]
    earned = row("""SELECT COALESCE(SUM(paid_amount),0) s FROM bookings
                    WHERE pro_id=? AND status IN ('paid','completed')""", (u["id"],))["s"]
    unread = row("SELECT COUNT(*) c FROM messages WHERE receiver_id=? AND read_at IS NULL",
                 (u["id"],))["c"]
    open_jobs = rows("""SELECT * FROM jobs WHERE status='open' AND category=?
                        ORDER BY id DESC LIMIT 5""", (u["profession"] or "",))

    verify = ""
    if u["status"] == "pending":
        verify = """<div class="msg info">⏳ Your documents are being reviewed by the administrator.
                    You cannot send offers until approved.</div>"""
    elif u["status"] == "rejected":
        verify = f"""<div class="msg err">✕ Your verification was rejected.
                     Reason: {u['verification_note'] or 'not specified'}. You may re-upload documents in your profile.</div>"""

    jl = "".join(f"""<div class="panel" style="margin:0"><h3>{j['title']}</h3>
      <div class="sub">{j['category']} • {j['city']} • {money(j['budget']) if j['budget'] else 'Open'}</div>
      <a class="btn btn-sm btn-dark" style="margin-top:8px" href="/job/{j['id']}">View & Offer</a></div>"""
      for j in open_jobs) or '<div class="empty">No open jobs in your profession right now.</div>'

    body = f"""<div class="wrap">
      <h2 style="margin-bottom:4px">Professional Dashboard</h2>
      <p class="sub">{u['first_name']} {u['surname']} • {u['profession']} • {u['phone']}</p>
      {verify}
      <div class="grid" style="margin:16px 0">
        <div class="stat"><small>Verification</small><b style="font-size:18px">{badge(u['status'])}</b></div>
        <div class="stat"><small>Offers Sent</small><b>{offers}</b></div>
        <div class="stat"><small>Jobs Won</small><b>{won}</b></div>
        <div class="stat"><small>Earned</small><b>{money(earned)}</b></div>
        <div class="stat"><small>Rating</small><b>{u['rating']:.1f} ★</b><small>{u['rating_count']} reviews</small></div>
        <div class="stat"><small>Unread Messages</small><b>{unread}</b></div>
      </div>
      <div class="panel"><h2>Jobs matching your profession</h2>
        <div class="grid" style="margin-top:12px">{jl}</div></div>
    </div>"""
    return layout(body, "Pro Dashboard")

# ------------------------------------------------------------------ MESSAGES
@app.route("/messages")
@login_required()
def messages():
    u = current_user()
    q = request.args.get("q","").strip()
    convs = rows("""SELECT u.id, u.first_name, u.surname, u.role, MAX(m.created_at) last,
                    COUNT(*) n, SUM(CASE WHEN m.receiver_id=? AND m.read_at IS NULL THEN 1 ELSE 0 END) unread
                    FROM messages m
                    JOIN users u ON u.id = CASE WHEN m.sender_id=? THEN m.receiver_id ELSE m.sender_id END
                    WHERE m.sender_id=? OR m.receiver_id=?
                    GROUP BY u.id ORDER BY last DESC""", (u["id"], u["id"], u["id"], u["id"]))

    if q:
        hits = rows("""SELECT m.*, s.first_name sf, s.surname ss FROM messages m
                       JOIN users s ON s.id=m.sender_id
                       WHERE (m.sender_id=? OR m.receiver_id=?) AND m.body LIKE ?
                       ORDER BY m.id DESC LIMIT 40""", (u["id"], u["id"], like(q)))
        hits_html = "".join(f"""<div class="panel" style="margin:0">
          <div class="sub">{h['created_at']} • from {h['sf']} {h['ss']}</div>
          <p>{h['body']}</p></div>""" for h in hits) or '<div class="empty">No messages match.</div>'
    else:
        hits_html = ""

    conv_html = "".join(f"""<div class="panel" style="margin:0">
      <div class="pro-top"><div class="avatar">{c['first_name'][:1]}{c['surname'][:1]}</div>
        <div style="flex:1"><b>{c['first_name']} {c['surname']}</b>
          <div class="sub">{c['role']} • {c['n']} message(s) • {c['last']}</div></div>
        {f'<span class="tag bad">{c["unread"]} new</span>' if c['unread'] else ''}
        <a class="btn btn-sm btn-dark" href="/messages/{c['id']}">Open</a></div></div>""" for c in convs) \
      or '<div class="empty">No conversations yet. Open a professional or job to start chatting.</div>'

    body = f"""<div class="wrap">
      <h2 style="margin-bottom:4px">Messages</h2>
      <p class="sub">Internal inbox — message clients and professionals directly.</p>
      <div class="panel"><form method="GET" style="display:flex;gap:10px;align-items:flex-end">
        <div style="flex:1"><label class="lbl">Search all messages</label>
        <input class="field" name="q" value="{q}" placeholder="Type a word…"></div>
        <button class="btn" type="submit">Search</button></form></div>
      {('<h3 style="margin:10px 0">Search results</h3><div class="grid">' + hits_html + '</div>') if q else ''}
      <div class="grid" style="margin-top:6px">{conv_html}</div>
    </div>"""
    return layout(body, "Messages")

@app.route("/messages/<int:other>", methods=["GET", "POST"])
@login_required()
def thread(other):
    u = current_user()
    o = row("SELECT * FROM users WHERE id=?", (other,))
    if not o or o["id"] == u["id"]:
        abort(404)
    if request.method == "POST":
        body_txt = request.form.get("body","").strip()
        if body_txt:
            run("INSERT INTO messages(sender_id,receiver_id,job_id,body,created_at) VALUES(?,?,?,?,?)",
                (u["id"], other, request.form.get("job_id") or None, body_txt, now()))
        return redirect(url_for("thread", other=other))

    run("UPDATE messages SET read_at=? WHERE receiver_id=? AND sender_id=? AND read_at IS NULL",
        (now(), u["id"], other))
    msgs = rows("""SELECT * FROM messages WHERE (sender_id=? AND receiver_id=?)
                   OR (sender_id=? AND receiver_id=?) ORDER BY id""",
                (u["id"], other, other, u["id"]))
    bubbles = "".join(f"""<div class="bubble {'me' if m['sender_id']==u['id'] else ''}">
      {m['body']}<span class="t">{m['created_at']}</span></div>""" for m in msgs) \
      or '<div class="empty">No messages yet — say hello 👋</div>'

    wa = f'<a class="wa" target="_blank" href="{wa_link(o["phone"])}">Chat on WhatsApp</a>' if o["phone"] else ""
    body = f"""<div class="wrap"><div class="panel" style="max-width:760px;margin:0 auto">
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px">
        <div class="pro-top"><div class="avatar">{o['first_name'][:1]}{o['surname'][:1]}</div>
          <div><h3 style="margin:0">{o['first_name']} {o['surname']}</h3>
            <div class="sub">{o['role']} • {o['profession'] or ''} • {o['phone']}</div></div></div>
        {wa}
      </div>
      <div class="thread" style="margin-top:14px">{bubbles}</div>
      <form method="POST" style="margin-top:12px;display:flex;gap:8px">
        <input class="field" name="body" placeholder="Type your message…" autofocus required>
        <button class="btn" type="submit">Send</button>
      </form>
      <div style="margin-top:10px"><a class="btn btn-sm btn-ghost" href="/messages">← All messages</a></div>
    </div></div>"""
    return layout(body, f"Chat with {o['first_name']}")

# ------------------------------------------------------------------ PROS LISTING & PROFILE
@app.route("/pros")
def pros():
    cat = request.args.get("category","").strip()
    city = request.args.get("city","").strip()
    q = request.args.get("q","").strip()

    sql = """SELECT * FROM users WHERE role='pro' AND status='approved' AND is_blocked=0"""
    args = []
    if cat:
        sql += " AND profession=?"; args.append(cat)
    if city and city != "Remote / Online":
        sql += " AND address LIKE ?"; args.append(like(city))
    if q:
        sql += " AND (first_name LIKE ? OR surname LIKE ? OR profession LIKE ?)"
        args += [like(q), like(q), like(q)]
    sql += " ORDER BY rating DESC, rating_count DESC, id DESC"
    data = rows(sql, args)

    cats = rows("SELECT name FROM categories WHERE active=1 ORDER BY grp,name")
    cat_opts = "".join(f'<option{" selected" if c["name"]==cat else ""}>{c["name"]}</option>' for c in cats)
    cities = ["Harare","Bulawayo","Gweru","Mutare","Remote / Online"]
    city_opts = "".join(f'<option{" selected" if c==city else ""}>{c}</option>' for c in cities)

    cards = ""
    for p in data:
        cards += f"""<div class="panel" style="margin:0">
          <div class="pro-top"><div class="avatar">{p['first_name'][:1]}{p['surname'][:1]}</div>
            <div><h3 style="margin:0">{p['first_name']} {p['surname']}
              <span class="tag ok">VERIFIED</span></h3>
              <div class="sub">{p['profession']} • {p['address'] or 'Zimbabwe'}</div></div></div>
          <p class="sub" style="margin:10px 0">★ {p['rating']:.1f} ({p['rating_count']} reviews)</p>
          <a class="btn btn-sm btn-dark" href="/pro/{p['id']}">View Profile</a>
          <a class="btn btn-sm" href="/messages/{p['id']}">Message</a>
          <a class="wa btn-sm" target="_blank" href="{wa_link(p['phone'])}">WhatsApp</a>
        </div>"""

    body = f"""<div class="wrap">
      <h2 style="margin-bottom:4px">{cat or 'All Professionals'}{(' in ' + city) if city else ''}</h2>
      <p class="sub">{len(data)} verified professional(s)</p>
      <div class="panel"><form method="GET" style="display:flex;gap:10px;flex-wrap:wrap;align-items:flex-end">
        <div style="flex:1;min-width:150px"><label class="lbl">Search</label>
          <input class="field" name="q" value="{q}" placeholder="Name or profession"></div>
        <div><label class="lbl">Service</label>
          <select class="field" name="category"><option value="">All</option>{cat_opts}</select></div>
        <div><label class="lbl">City</label>
          <select class="field" name="city"><option value="">Any</option>{city_opts}</select></div>
        <button class="btn" type="submit">Search</button></form></div>
      <div class="grid">{cards or '<div class="empty">No verified professionals match yet.</div>'}</div>
    </div>"""
    return layout(body, "Find a Pro")

@app.route("/pro/<int:pid>")
def pro_profile(pid):
    p = row("SELECT * FROM users WHERE id=? AND role='pro'", (pid,))
    if not p:
        abort(404)
    reviews = rows("""SELECT r.*, u.first_name, u.surname FROM ratings r
                      JOIN users u ON u.id=r.rater_id WHERE r.rated_id=?
                      ORDER BY r.id DESC LIMIT 10""", (pid,))
    rev_html = "".join(f"""<div class="panel" style="margin:0"><b>{'★'*r['score']}</b>
      <span class="sub"> by {r['first_name']} {r['surname']} • {r['created_at']}</span>
      <p class="sub">{r['comment'] or ''}</p></div>""" for r in reviews) \
      or '<div class="empty">No reviews yet.</div>'

    body = f"""<div class="wrap"><div class="panel">
      <div class="pro-top"><div class="avatar" style="width:64px;height:64px;flex:0 0 64px;font-size:22px">
        {p['first_name'][:1]}{p['surname'][:1]}</div>
        <div><h2 style="margin:0">{p['first_name']} {p['surname']}
          {badge(p['status'])}</h2>
          <div class="sub">{p['profession']} • {p['address'] or 'Zimbabwe'} • ★ {p['rating']:.1f} ({p['rating_count']})</div>
        </div></div>
      <div style="margin-top:14px">
        <a class="btn btn-sm btn-dark" href="/messages/{p['id']}">Send Message</a>
        <a class="wa" target="_blank" href="{wa_link(p['phone'])}">WhatsApp {p['phone']}</a>
        <a class="btn btn-sm" href="/post-job">Post a Job for {p['first_name']}</a>
      </div></div>
      <div class="panel"><h3>Reviews</h3><div class="grid" style="margin-top:10px">{rev_html}</div></div>
    </div>"""
    return layout(body, f"{p['first_name']} {p['surname']}")

# ------------------------------------------------------------------ PROFILE
@app.route("/profile", methods=["GET", "POST"])
@login_required()
def profile():
    u = current_user()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "details":
            run("""UPDATE users SET first_name=?, surname=?, email=?, address=?, profession=?
                   WHERE id=?""", (request.form.get("first_name","").strip(),
                                   request.form.get("surname","").strip(),
                                   request.form.get("email","").strip(),
                                   request.form.get("address","").strip(),
                                   request.form.get("profession","").strip() or u["profession"],
                                   u["id"]))
            flash("Profile updated.")
        elif action == "password":
            old = request.form.get("old","")
            new = request.form.get("new","")
            if not check_password_hash(u["password_hash"], old):
                flash("Current password is incorrect.", "err")
            elif len(new) < 6:
                flash("New password must be 6+ characters.", "err")
            else:
                run("UPDATE users SET password_hash=? WHERE id=?",
                    (generate_password_hash(new), u["id"]))
                flash("Password changed.")
        elif action == "docs" and u["role"] == "pro":
            try:
                i = save_upload(request.files.get("id_doc"), "id", DOC_EXT)
                c = save_upload(request.files.get("cert_doc"), "cert", DOC_EXT)
                s = save_upload(request.files.get("selfie"), "selfie", IMG_EXT)
            except ValueError as ex:
                flash(str(ex), "err"); return redirect(url_for("profile"))
            run("""UPDATE users SET id_doc=COALESCE(?,id_doc), cert_doc=COALESCE(?,cert_doc),
                   selfie=COALESCE(?,selfie), status='pending', verification_note=NULL
                   WHERE id=?""", (i, c, s, u["id"]))
            flash("Documents re-uploaded — waiting for administrator approval.", "info")
        return redirect(url_for("profile"))

    cats = rows("SELECT name FROM categories WHERE active=1 ORDER BY name")
    prof_opts = "".join(f'<option{" selected" if c["name"]==u["profession"] else ""}>{c["name"]}</option>' for c in cats)

    docs = ""
    if u["role"] == "pro":
        def doc_link(f, label):
            return (f'<a class="tag ok" href="/uploads/{f}" target="_blank">{label} ✓</a>'
                    if f else f'<span class="tag bad">{label} missing</span>')
        docs = f"""<div class="panel"><h3>Verification Documents</h3>
          <p class="sub">Status: {badge(u['status'])}
            {(' — ' + u['verification_note']) if u['verification_note'] else ''}</p>
          <div style="margin:10px 0">{doc_link(u['id_doc'],'National ID')}
            {doc_link(u['cert_doc'],'Certificate')}{doc_link(u['selfie'],'Selfie')}</div>
          <form method="POST" enctype="multipart/form-data">
            <input type="hidden" name="action" value="docs">
            <div class="three">
              <div><label class="lbl">ID document</label>
                <input class="field" type="file" name="id_doc" accept=".pdf,.png,.jpg,.jpeg,.webp"></div>
              <div><label class="lbl">Certificate</label>
                <input class="field" type="file" name="cert_doc" accept=".pdf,.png,.jpg,.jpeg,.webp"></div>
              <div><label class="lbl">Selfie</label>
                <input class="field" type="file" name="selfie" accept=".png,.jpg,.jpeg,.webp"></div>
            </div>
            <button class="btn" type="submit" style="margin-top:12px">Re-submit for Verification</button>
          </form></div>"""

    body = f"""<div class="wrap"><div class="panel">
      <h2>My Profile</h2>
      <p class="sub">Role: <b>{u['role']}</b> • Status: {badge(u['status'])} • Joined {u['created_at']}</p>
      <form method="POST"><input type="hidden" name="action" value="details">
        <div class="two">
          <div><label class="lbl">Name</label>
            <input class="field" name="first_name" value="{u['first_name']}" required></div>
          <div><label class="lbl">Surname</label>
            <input class="field" name="surname" value="{u['surname']}" required></div>
        </div>
        <div class="two">
          <div><label class="lbl">Phone (cannot change)</label>
            <input class="field" value="{u['phone']}" disabled></div>
          <div><label class="lbl">Email</label>
            <input class="field" name="email" value="{u['email'] or ''}"></div>
        </div>
        <label class="lbl">Address</label>
        <input class="field" name="address" value="{u['address'] or ''}">
        {f'<label class="lbl">Profession</label><select class="field" name="profession">{prof_opts}</select>' if u['role']=='pro' else ''}
        <button class="btn" type="submit" style="margin-top:14px">Save Changes</button>
      </form></div>

      <div class="panel"><h3>Change Password</h3>
        <form method="POST"><input type="hidden" name="action" value="password">
          <div class="two">
            <div><label class="lbl">Current password</label>
              <input class="field" type="password" name="old" required></div>
            <div><label class="lbl">New password</label>
              <input class="field" type="password" name="new" required></div>
          </div>
          <button class="btn btn-dark" type="submit" style="margin-top:12px">Update Password</button>
        </form></div>
      {docs}
    </div>"""
    return layout(body, "Profile")

# ------------------------------------------------------------------ UPLOADS (protected)
@app.route("/uploads/<path:filename>")
@login_required()
def uploads(filename):
    u = current_user()
    safe = secure_filename(filename)
    owner = row("SELECT id FROM users WHERE id_doc=? OR cert_doc=? OR selfie=?",
                (safe, safe, safe))
    if not (u["role"] == "admin" or (owner and owner["id"] == u["id"])):
        abort(403)
    return send_from_directory(UPLOAD_DIR, safe)

# ------------------------------------------------------------------ GLOBAL SEARCH
@app.route("/search")
@login_required()
def search():
    u = current_user()
    q = request.args.get("q","").strip()
    if not q:
        return layout('<div class="wrap"><div class="empty">Type something to search.</div></div>', "Search")
    L = like(q)
    out = f'<div class="wrap"><h2>Search results for “{q}”</h2>'

    if u["role"] == "admin":
        us = rows("""SELECT * FROM users WHERE first_name LIKE ? OR surname LIKE ? OR phone LIKE ?
                     OR email LIKE ? OR profession LIKE ? OR id_number LIKE ? ORDER BY id DESC LIMIT 50""",
                  (L,L,L,L,L,L))
        out += '<div class="panel"><h3>👥 Users (' + str(len(us)) + ')</h3><table>'
        out += "<tr><th>Name</th><th>Role</th><th>Profession</th><th>Phone</th><th>Status</th><th></th></tr>"
        for x in us:
            out += f"""<tr><td>{x['first_name']} {x['surname']}</td><td>{x['role']}</td>
              <td>{x['profession'] or '-'}</td><td>{x['phone']}</td>
              <td>{badge(x['status'])}{' <span class=tag bad>BLOCKED</span>' if x['is_blocked'] else ''}</td>
              <td><a class="btn btn-sm btn-dark" href="/admin/users?q={x['phone']}">Manage</a></td></tr>"""
        out += "</table></div>"

        js = rows("""SELECT j.* FROM jobs j WHERE j.title LIKE ? OR j.description LIKE ?
                     OR j.city LIKE ? OR j.category LIKE ? ORDER BY j.id DESC LIMIT 50""", (L,L,L,L))
        out += '<div class="panel"><h3>📋 Jobs (' + str(len(js)) + ')</h3><table>'
        out += "<tr><th>Title</th><th>Service</th><th>City</th><th>Status</th><th></th></tr>"
        for x in js:
            out += f"""<tr><td>{x['title']}</td><td>{x['category']}</td><td>{x['city']}</td>
              <td>{badge(x['status'])}</td><td><a class="btn btn-sm btn-dark" href="/job/{x['id']}">Open</a></td></tr>"""
        out += "</table></div>"

        bs = rows("""SELECT b.*, j.title FROM bookings b JOIN jobs j ON j.id=b.job_id
                     WHERE b.payment_ref LIKE ? OR b.status LIKE ? OR j.title LIKE ?
                     ORDER BY b.id DESC LIMIT 50""", (L,L,L))
        out += '<div class="panel"><h3>💵 Payments (' + str(len(bs)) + ')</h3><table>'
        out += "<tr><th>Job</th><th>Ref</th><th>Amount</th><th>Status</th></tr>"
        for x in bs:
            out += f"""<tr><td>{x['title']}</td><td>{x['payment_ref'] or '-'}</td>
              <td>{money(x['paid_amount'] or x['amount'])}</td><td>{badge(x['status'])}</td></tr>"""
        out += "</table></div>"

    # everyone: messages
    ms = rows("""SELECT m.*, s.first_name sf, s.surname ss FROM messages m
                 JOIN users s ON s.id=m.sender_id
                 WHERE (m.sender_id=? OR m.receiver_id=?) AND m.body LIKE ?
                 ORDER BY m.id DESC LIMIT 40""", (u["id"], u["id"], L))
    out += '<div class="panel"><h3>💬 My Messages (' + str(len(ms)) + ')</h3>'
    for x in ms:
        out += f"""<div class="bubble" style="max-width:100%"><b>{x['sf']} {x['ss']}</b>
          <span class="sub">{x['created_at']}</span><br>{x['body']}</div>"""
    if not ms:
        out += '<div class="empty">No messages match.</div>'
    out += "</div>"

    if u["role"] == "client":
        js = rows("""SELECT * FROM jobs WHERE client_id=? AND (title LIKE ? OR description LIKE ?)
                     ORDER BY id DESC""", (u["id"], L, L))
        out += '<div class="panel"><h3>📋 My Jobs (' + str(len(js)) + ')</h3><table>'
        out += "<tr><th>Title</th><th>Status</th><th></th></tr>"
        for x in js:
            out += f"""<tr><td>{x['title']}</td><td>{badge(x['status'])}</td>
              <td><a class="btn btn-sm btn-dark" href="/job/{x['id']}">Open</a></td></tr>"""
        out += "</table></div>"
        ps = rows("""SELECT * FROM users WHERE role='pro' AND status='approved'
                     AND (first_name LIKE ? OR surname LIKE ? OR profession LIKE ?) LIMIT 30""",
                  (L,L,L))
        out += '<div class="panel"><h3>👤 Professionals (' + str(len(ps)) + ')</h3><div class="grid">'
        for p in ps:
            out += f"""<div class="panel" style="margin:0"><b>{p['first_name']} {p['surname']}</b>
              <div class="sub">{p['profession']} • ★ {p['rating']:.1f}</div>
              <a class="btn btn-sm btn-dark" style="margin-top:8px" href="/pro/{p['id']}">View</a></div>"""
        out += "</div></div>"

    if u["role"] == "pro":
        js = rows("""SELECT * FROM jobs WHERE status='open' AND (title LIKE ? OR description LIKE ?
                     OR category LIKE ?) ORDER BY id DESC LIMIT 30""", (L,L,L))
        out += '<div class="panel"><h3>📋 Open Jobs (' + str(len(js)) + ')</h3><table>'
        out += "<tr><th>Title</th><th>Service</th><th>City</th><th></th></tr>"
        for x in js:
            out += f"""<tr><td>{x['title']}</td><td>{x['category']}</td><td>{x['city']}</td>
              <td><a class="btn btn-sm btn-dark" href="/job/{x['id']}">Open</a></td></tr>"""
        out += "</table></div>"

    out += "</div>"
    return layout(out, "Search")

# ------------------------------------------------------------------ ADMIN
@app.route("/admin")
@login_required("admin")
def admin_home():
    s = lambda sql, a=(): row(sql, a)["c"]
    stats = {
        "users": s("SELECT COUNT(*) c FROM users WHERE role!='admin'"),
        "pending": s("SELECT COUNT(*) c FROM users WHERE role='pro' AND status='pending'"),
        "blocked": s("SELECT COUNT(*) c FROM users WHERE is_blocked=1"),
        "pros": s("SELECT COUNT(*) c FROM users WHERE role='pro' AND status='approved'"),
        "jobs": s("SELECT COUNT(*) c FROM jobs"),
        "open_jobs": s("SELECT COUNT(*) c FROM jobs WHERE status='open'"),
        "payments": s("SELECT COUNT(*) c FROM bookings WHERE status='payment_submitted'"),
        "paid_total": row("SELECT COALESCE(SUM(paid_amount),0) t FROM bookings WHERE status IN ('paid','completed')")["t"],
        "msgs": s("SELECT COUNT(*) c FROM messages"),
    }
    recent = rows("SELECT * FROM users WHERE role!='admin' ORDER BY id DESC LIMIT 8")
    rj = "".join(f"""<tr><td>{r['first_name']} {r['surname']}</td><td>{r['role']}</td>
      <td>{r['profession'] or '-'}</td><td>{r['phone']}</td><td>{badge(r['status'])}</td>
      <td>{r['created_at']}</td></tr>""" for r in recent)

    body = f"""<div class="wrap">
      <h2 style="margin-bottom:4px">Administrator Dashboard</h2>
      <p class="sub">Full control of users, verification, payments and pricing.</p>
      <div class="grid" style="margin:16px 0">
        <div class="stat"><small>Total Users</small><b>{stats['users']}</b></div>
        <div class="stat"><small>Pending Approval</small><b style="color:#8a6100">{stats['pending']}</b></div>
        <div class="stat"><small>Verified Pros</small><b style="color:#0a7a3d">{stats['pros']}</b></div>
        <div class="stat"><small>Blocked</small><b style="color:#b3261e">{stats['blocked']}</b></div>
        <div class="stat"><small>Jobs</small><b>{stats['jobs']}</b><small>{stats['open_jobs']} open</small></div>
        <div class="stat"><small>Payments to Confirm</small><b style="color:#8a6100">{stats['payments']}</b></div>
        <div class="stat"><small>Total Received</small><b>{money(stats['paid_total'])}</b></div>
        <div class="stat"><small>Messages</small><b>{stats['msgs']}</b></div>
      </div>
      <div class="panel"><h3>Newest Registrations</h3>
        <table style="margin-top:10px">
          <tr><th>Name</th><th>Role</th><th>Profession</th><th>Phone</th><th>Status</th><th>Joined</th></tr>
          {rj or '<tr><td colspan="6" class="empty">No users yet.</td></tr>'}
        </table>
        <div style="margin-top:14px">
          <a class="btn" href="/admin/approvals">Review Approvals</a>
          <a class="btn btn-dark" href="/admin/payments">Confirm Payments</a>
          <a class="btn btn-ghost" href="/admin/users">All Users</a>
        </div>
      </div></div>"""
    return layout(body, "Admin")

@app.route("/admin/approvals")
@login_required("admin")
def admin_approvals():
    q = request.args.get("q","").strip()
    sql = "SELECT * FROM users WHERE role='pro' AND status='pending'"
    args = []
    if q:
        sql += " AND (first_name LIKE ? OR surname LIKE ? OR phone LIKE ? OR profession LIKE ?)"
        args = [like(q)]*4
    sql += " ORDER BY id"
    pend = rows(sql, args)

    cards = ""
    for p in pend:
        def dl(f, label):
            return f'<a class="tag info" target="_blank" href="/uploads/{f}">{label} ↗</a>' if f \
                else f'<span class="tag bad">{label} missing</span>'
        cards += f"""<div class="panel" style="margin:0">
          <div class="pro-top"><div class="avatar">{p['first_name'][:1]}{p['surname'][:1]}</div>
            <div><h3 style="margin:0">{p['first_name']} {p['surname']}</h3>
              <div class="sub">{p['profession']} • {p['phone']} • {p['email']}</div></div></div>
          <table style="margin-top:10px;font-size:12.5px">
            <tr><td><b>ID Number</b></td><td>{p['id_number'] or '-'}</td></tr>
            <tr><td><b>Date of birth</b></td><td>{p['dob'] or '-'}</td></tr>
            <tr><td><b>Address</b></td><td>{p['address'] or '-'}</td></tr>
            <tr><td><b>Registered</b></td><td>{p['created_at']}</td></tr>
          </table>
          <div style="margin:10px 0">{dl(p['id_doc'],'National ID')}
            {dl(p['cert_doc'],'Certificate')}{dl(p['selfie'],'Selfie')}</div>
          <form method="POST" action="/admin/approve/{p['id']}">
            <input class="field" name="note" placeholder="Note to the applicant (optional)">
            <div style="margin-top:8px">
              <button class="btn btn-sm btn-green" name="decision" value="approve">✓ Approve</button>
              <button class="btn btn-sm btn-red" name="decision" value="reject">✕ Reject</button>
              <a class="btn btn-sm btn-dark" href="/messages/{p['id']}">Message</a>
            </div>
          </form></div>"""

    body = f"""<div class="wrap">
      <h2 style="margin-bottom:4px">Pending Approvals</h2>
      <p class="sub">{len(pend)} professional(s) waiting for document verification</p>
      <div class="panel"><form method="GET" style="display:flex;gap:10px;align-items:flex-end">
        <div style="flex:1"><label class="lbl">Search pending</label>
          <input class="field" name="q" value="{q}" placeholder="Name, phone or profession"></div>
        <button class="btn" type="submit">Search</button></form></div>
      <div class="grid">{cards or '<div class="empty">Nothing to approve — all clear ✓</div>'}</div>
    </div>"""
    return layout(body, "Approvals")

@app.route("/admin/approve/<int:uid>", methods=["POST"])
@login_required("admin")
def admin_approve(uid):
    decision = request.form.get("decision")
    note = request.form.get("note","").strip()
    u = row("SELECT * FROM users WHERE id=?", (uid,))
    if not u:
        abort(404)
    if decision == "approve":
        run("UPDATE users SET status='approved', verification_note=? WHERE id=?", (note or None, uid))
        log_admin("APPROVE_USER", f"{u['first_name']} {u['surname']} (#{uid})")
        flash(f"{u['first_name']} {u['surname']} approved and now visible to clients.")
    else:
        run("UPDATE users SET status='rejected', verification_note=? WHERE id=?", (note or "Documents not valid", uid))
        log_admin("REJECT_USER", f"{u['first_name']} {u['surname']} (#{uid})")
        flash(f"{u['first_name']} {u['surname']} rejected.", "info")
    return redirect(url_for("admin_approvals"))

@app.route("/admin/payments")
@login_required("admin")
def admin_payments():
    q = request.args.get("q","").strip()
    status = request.args.get("status","payment_submitted")
    sql = """SELECT b.*, j.title jtitle, c.first_name cf, c.surname cs, c.phone cphone,
             p.first_name pf, p.surname ps FROM bookings b
             JOIN jobs j ON j.id=b.job_id JOIN users c ON c.id=b.client_id
             JOIN users p ON p.id=b.pro_id WHERE 1=1"""
    args = []
    if status:
        sql += " AND b.status=?"; args.append(status)
    if q:
        sql += " AND (b.payment_ref LIKE ? OR j.title LIKE ? OR c.phone LIKE ? OR p.phone LIKE ?)"
        args += [like(q)]*4
    sql += " ORDER BY b.id DESC LIMIT 200"
    data = rows(sql, args)

    trs = ""
    for b in data:
        act = ""
        if b["status"] == "payment_submitted":
            act = f"""<form method="POST" action="/admin/payments/{b['id']}" style="display:inline">
              <button class="btn btn-sm btn-green" name="d" value="approve">✓ Accept</button>
              <button class="btn btn-sm btn-red" name="d" value="reject">✕ Reject</button></form>"""
        trs += f"""<tr>
          <td>#{b['id']}</td><td><b>{b['jtitle']}</b></td>
          <td>{b['cf']} {b['cs']}<br><span class="sub">{b['cphone']}</span></td>
          <td>{b['pf']} {b['ps']}</td>
          <td>{money(b['paid_amount'] or b['amount'])}</td>
          <td>{b['payment_ref'] or '-'}</td>
          <td>{badge(b['status'])}<br><span class="sub">{b['submitted_at'] or ''}</span></td>
          <td>{act}</td></tr>"""

    opts = "".join(f'<option value="{s}"{" selected" if s==status else ""}>{s.replace("_"," ")}</option>'
                   for s in ["payment_submitted","paid","completed","agreed","offer","declined",""])

    body = f"""<div class="wrap">
      <h2 style="margin-bottom:4px">Payment Acceptance</h2>
      <p class="sub">Confirm EcoCash payments before pros start work.</p>
      <div class="panel"><form method="GET" style="display:flex;gap:10px;flex-wrap:wrap;align-items:flex-end">
        <div style="flex:1;min-width:150px"><label class="lbl">Search</label>
          <input class="field" name="q" value="{q}" placeholder="Ref, job, phone"></div>
        <div><label class="lbl">Status</label>
          <select class="field" name="status">{opts}</select></div>
        <button class="btn" type="submit">Filter</button></form></div>
      <div class="panel"><table>
        <tr><th>#</th><th>Job</th><th>Client</th><th>Pro</th><th>Amount</th><th>Ref</th><th>Status</th><th>Action</th></tr>
        {trs or '<tr><td colspan="8" class="empty">No payments in this view.</td></tr>'}
      </table></div></div>"""
    return layout(body, "Payments")

@app.route("/admin/payments/<int:bid>", methods=["POST"])
@login_required("admin")
def admin_decide_payment(bid):
    d = request.form.get("d")
    b = row("SELECT * FROM bookings WHERE id=?", (bid,))
    if not b:
        abort(404)
    admin = current_user()
    if d == "approve":
        run("UPDATE bookings SET status='paid', decided_at=?, decided_by=? WHERE id=?",
            (now(), admin["id"], bid))
        run("UPDATE jobs SET status='in_progress' WHERE id=?", (b["job_id"],))
        run("INSERT INTO messages(sender_id,receiver_id,job_id,body,created_at) VALUES(?,?,?,?,?)",
            (admin["id"], b["client_id"], b["job_id"],
             "✅ Your payment was confirmed. The professional may start work.", now()))
        log_admin("ACCEPT_PAYMENT", f"Booking #{bid} ref {b['payment_ref']}")
        flash("Payment accepted — pro released to start work.")
    else:
        run("UPDATE bookings SET status='agreed', decided_at=?, decided_by=?, payment_ref=NULL WHERE id=?",
            (now(), admin["id"], bid))
        log_admin("REJECT_PAYMENT", f"Booking #{bid}")
        flash("Payment rejected — client must resubmit.", "info")
    return redirect(request.referrer or url_for("admin_payments"))

@app.route("/admin/users")
@login_required("admin")
def admin_users():
    q = request.args.get("q","").strip()
    role = request.args.get("role","")
    status = request.args.get("status","")
    sql = "SELECT * FROM users WHERE role!='admin'"
    args = []
    if q:
        sql += """ AND (first_name LIKE ? OR surname LIKE ? OR phone LIKE ? OR email LIKE ?
                  OR profession LIKE ? OR id_number LIKE ?)"""
        args += [like(q)]*6
    if role:
        sql += " AND role=?"; args.append(role)
    if status:
        sql += " AND status=?"; args.append(status)
    sql += " ORDER BY id DESC LIMIT 300"
    data = rows(sql, args)

    trs = ""
    for x in data:
        star = "".join("★" if i < round(x["rating"]) else "☆" for i in range(1, 6))
        rate_form = f"""<form method="POST" action="/admin/users/{x['id']}/rate" style="display:inline">
          <select name="score" class="field" style="width:64px;padding:4px;display:inline-block;margin:0">
          {''.join(f'<option value="{i}">{i}</option>' for i in range(1,6))}</select>
          <button class="btn btn-sm">Rate</button></form>"""
        trs += f"""<tr>
          <td>#{x['id']}</td>
          <td><b>{x['first_name']} {x['surname']}</b><br>
              <span class="sub">{x['email'] or '-'}</span></td>
          <td>{x['role']}<br><span class="sub">{x['profession'] or '-'}</span></td>
          <td>{x['phone']}<br><span class="sub">{x['address'] or '-'}</span></td>
          <td>{badge(x['status'])}{'<br><span class="tag bad">BLOCKED</span>' if x['is_blocked'] else ''}</td>
          <td>{star}<br><span class="sub">{x['rating']:.1f} ({x['rating_count']})</span></td>
          <td style="white-space:nowrap">
            <a class="btn btn-sm btn-dark" href="/messages/{x['id']}">Msg</a>
            {rate_form}
            <form method="POST" action="/admin/users/{x['id']}/block" style="display:inline">
              <button class="btn btn-sm {'btn-green' if x['is_blocked'] else 'btn-red'}">
                {'Unblock' if x['is_blocked'] else 'Block'}</button></form>
            <form method="POST" action="/admin/users/{x['id']}/delete" style="display:inline"
                  onsubmit="return confirm('Delete {x['first_name']} {x['surname']} permanently?')">
              <button class="btn btn-sm btn-red">Delete</button></form>
          </td></tr>"""

    role_opts = "".join(f'<option value="{r}"{" selected" if r==role else ""}>{r or "all roles"}</option>'
                        for r in ["","client","pro"])
    st_opts = "".join(f'<option value="{s}"{" selected" if s==status else ""}>{s or "all status"}</option>'
                      for s in ["","pending","approved","rejected"])

    body = f"""<div class="wrap">
      <h2 style="margin-bottom:4px">User Management</h2>
      <p class="sub">{len(data)} user(s) shown • search, block, rate or delete any account</p>
      <div class="panel"><form method="GET" style="display:flex;gap:10px;flex-wrap:wrap;align-items:flex-end">
        <div style="flex:1;min-width:160px"><label class="lbl">Search any field</label>
          <input class="field" name="q" value="{q}" placeholder="Name, phone, email, ID…"></div>
        <div><label class="lbl">Role</label><select class="field" name="role">{role_opts}</select></div>
        <div><label class="lbl">Status</label><select class="field" name="status">{st_opts}</select></div>
        <button class="btn" type="submit">Search</button></form></div>
      <div class="panel" style="overflow-x:auto"><table>
        <tr><th>ID</th><th>Name</th><th>Role</th><th>Contact</th><th>Status</th><th>Rating</th><th>Actions</th></tr>
        {trs or '<tr><td colspan="7" class="empty">No users match.</td></tr>'}
      </table></div></div>"""
    return layout(body, "Users")

@app.route("/admin/users/<int:uid>/block", methods=["POST"])
@login_required("admin")
def admin_block(uid):
    u = row("SELECT * FROM users WHERE id=? AND role!='admin'", (uid,))
    if not u:
        abort(404)
    run("UPDATE users SET is_blocked=? WHERE id=?", (0 if u["is_blocked"] else 1, uid))
    log_admin("UNBLOCK_USER" if u["is_blocked"] else "BLOCK_USER",
              f"{u['first_name']} {u['surname']} (#{uid})")
    flash(f"{u['first_name']} {u['surname']} {'unblocked' if u['is_blocked'] else 'blocked'}.")
    return redirect(request.referrer or url_for("admin_users"))

@app.route("/admin/users/<int:uid>/rate", methods=["POST"])
@login_required("admin")
def admin_rate(uid):
    try:
        score = max(1, min(5, int(request.form.get("score", 5))))
    except ValueError:
        score = 5
    u = row("SELECT * FROM users WHERE id=?", (uid,))
    if not u:
        abort(404)
    run("UPDATE users SET rating=?, rating_count=? WHERE id=?",
        (float(score), max(u["rating_count"], 1), uid))
    log_admin("RATE_USER", f"{u['first_name']} {u['surname']} → {score}★")
    flash(f"Rating for {u['first_name']} set to {score}★.")
    return redirect(request.referrer or url_for("admin_users"))

@app.route("/admin/users/<int:uid>/delete", methods=["POST"])
@login_required("admin")
def admin_delete(uid):
    u = row("SELECT * FROM users WHERE id=? AND role!='admin'", (uid,))
    if not u:
        abort(404)
    run("DELETE FROM users WHERE id=?", (uid,))
    log_admin("DELETE_USER", f"{u['first_name']} {u['surname']} (#{uid})")
    flash(f"{u['first_name']} {u['surname']} deleted permanently.", "info")
    return redirect(url_for("admin_users"))

@app.route("/admin/prices", methods=["GET", "POST"])
@login_required("admin")
def admin_prices():
    if request.method == "POST":
        act = request.form.get("act")
        if act == "add":
            name = request.form.get("name","").strip()
            if name and not row("SELECT id FROM categories WHERE name=?", (name,)):
                run("INSERT INTO categories(name,icon,grp,base_price,active) VALUES(?,?,?,?,1)",
                    (name, request.form.get("icon","🛠️"), request.form.get("grp","Other"),
                     float(request.form.get("price") or 10)))
                log_admin("ADD_CATEGORY", name)
                flash(f"Service '{name}' added.")
            else:
                flash("That service already exists or is blank.", "err")
        elif act == "update":
            cid = request.form.get("id")
            run("UPDATE categories SET base_price=?, active=? WHERE id=?",
                (float(request.form.get("price") or 0),
                 1 if request.form.get("active") else 0, cid))
            log_admin("UPDATE_PRICE", f"Category #{cid}")
            flash("Price updated.")
        elif act == "delete":
            cid = request.form.get("id")
            run("DELETE FROM categories WHERE id=?", (cid,))
            log_admin("DELETE_CATEGORY", f"Category #{cid}")
            flash("Service removed.", "info")
        return redirect(url_for("admin_prices"))

    q = request.args.get("q","").strip()
    sql = "SELECT * FROM categories"
    args = []
    if q:
        sql += " WHERE name LIKE ? OR grp LIKE ?"; args = [like(q), like(q)]
    sql += " ORDER BY grp,name"
    cats = rows(sql, args)
    trs = "".join(f"""<tr>
      <td>{c['icon']} {c['name']}</td><td>{c['grp']}</td>
      <td><form method="POST" style="display:flex;gap:6px;align-items:center">
        <input type="hidden" name="act" value="update"><input type="hidden" name="id" value="{c['id']}">
        <input class="field" name="price" value="{c['base_price']:.0f}" style="width:80px;margin:0;padding:6px">
        <label style="font-size:12px"><input type="checkbox" name="active" {'checked' if c['active'] else ''}> on</label>
        <button class="btn btn-sm">Save</button></form></td>
      <td><form method="POST" onsubmit="return confirm('Remove {c['name']}?')">
        <input type="hidden" name="act" value="delete"><input type="hidden" name="id" value="{c['id']}">
        <button class="btn btn-sm btn-red">Delete</button></form></td></tr>""" for c in cats)

    body = f"""<div class="wrap">
      <h2 style="margin-bottom:4px">Service Prices</h2>
      <p class="sub">{len(cats)} services • update the starting price shown to clients</p>
      <div class="panel"><h3>Add a Service</h3>
        <form method="POST" style="display:flex;gap:10px;flex-wrap:wrap;align-items:flex-end">
          <input type="hidden" name="act" value="add">
          <div style="flex:2;min-width:160px"><label class="lbl">Service name</label>
            <input class="field" name="name" required></div>
          <div><label class="lbl">Icon</label><input class="field" name="icon" value="🛠️" style="width:70px"></div>
          <div><label class="lbl">Group</label><input class="field" name="grp" value="Other" style="width:130px"></div>
          <div><label class="lbl">Price $</label><input class="field" name="price" type="number" value="15" style="width:90px"></div>
          <button class="btn" type="submit">Add</button></form></div>
      <div class="panel"><form method="GET" style="display:flex;gap:10px;align-items:flex-end">
        <div style="flex:1"><label class="lbl">Search services</label>
        <input class="field" name="q" value="{q}"></div><button class="btn">Search</button></form></div>
      <div class="panel"><table><tr><th>Service</th><th>Group</th><th>Price / Active</th><th></th></tr>
        {trs}</table></div></div>"""
    return layout(body, "Prices")

@app.route("/admin/settings", methods=["GET", "POST"])
@login_required("admin")
def admin_settings():
    if request.method == "POST":
        for k in ["site_name","ecocash_number","ecocash_name","whatsapp_country",
                  "deposit_percent","support_phone","payment_note"]:
            set_setting(k, request.form.get(k,"").strip())
        log_admin("UPDATE_SETTINGS", "site settings")
        flash("Settings saved.")
        return redirect(url_for("admin_settings"))

    body = f"""<div class="wrap"><div class="panel" style="max-width:640px;margin:0 auto">
      <h2>Admin Settings</h2>
      <p class="sub">The EcoCash number here is shown to every client at checkout.</p>
      <form method="POST">
        <label class="lbl">Site name</label>
        <input class="field" name="site_name" value="{setting('site_name','ProConnect')}">

        <h3 style="margin-top:18px">💵 EcoCash Payment Details</h3>
        <div class="two">
          <div><label class="lbl">Personal EcoCash number *</label>
            <input class="field" name="ecocash_number" value="{setting('ecocash_number')}"
              placeholder="0771234567"></div>
          <div><label class="lbl">EcoCash registered name</label>
            <input class="field" name="ecocash_name" value="{setting('ecocash_name')}"
              placeholder="e.g. T Moyo"></div>
        </div>
        <label class="lbl">Deposit percentage (%)</label>
        <input class="field" name="deposit_percent" value="{setting('deposit_percent','50')}">
        <label class="lbl">Payment instructions shown to clients</label>
        <textarea class="field" rows="3" name="payment_note">{setting('payment_note')}</textarea>

        <h3 style="margin-top:18px">📞 Contact & WhatsApp</h3>
        <div class="two">
          <div><label class="lbl">Support phone</label>
            <input class="field" name="support_phone" value="{setting('support_phone')}"></div>
          <div><label class="lbl">WhatsApp country code</label>
            <input class="field" name="whatsapp_country" value="{setting('whatsapp_country','263')}"></div>
        </div>
        <button class="btn" type="submit" style="width:100%;margin-top:18px;padding:13px">
          Save Settings</button>
      </form></div></div>"""
    return layout(body, "Settings")

@app.route("/admin/logs")
@login_required("admin")
def admin_logs():
    q = request.args.get("q","").strip()
    sql = "SELECT * FROM audit_log"
    args = []
    if q:
        sql += " WHERE action LIKE ? OR target LIKE ?"; args = [like(q), like(q)]
    sql += " ORDER BY id DESC LIMIT 300"
    data = rows(sql, args)
    trs = "".join(f"""<tr><td>#{l['id']}</td><td>{l['action']}</td>
      <td>{l['target']}</td><td>{l['created_at']}</td></tr>""" for l in data)
    body = f"""<div class="wrap">
      <h2 style="margin-bottom:4px">Audit Log</h2>
      <p class="sub">Every admin action is recorded permanently.</p>
      <div class="panel"><form method="GET" style="display:flex;gap:10px;align-items:flex-end">
        <div style="flex:1"><label class="lbl">Search log</label>
        <input class="field" name="q" value="{q}"></div><button class="btn">Search</button></form></div>
      <div class="panel"><table><tr><th>#</th><th>Action</th><th>Target</th><th>When</th></tr>
        {trs or '<tr><td colspan="4" class="empty">No admin actions yet.</td></tr>'}</table></div>
    </div>"""
    return layout(body, "Audit Log")

# ------------------------------------------------------------------ ERRORS
@app.errorhandler(403)
def e403(err):
    return layout('<div class="wrap"><div class="panel"><h2>403 — Not allowed</h2>'
                  '<p class="sub">You do not have permission to view this page.</p>'
                  '<a class="btn" href="/">Go home</a></div></div>', "403"), 403

@app.errorhandler(404)
def e404(err):
    return layout('<div class="wrap"><div class="panel"><h2>404 — Not found</h2>'
                  '<p class="sub">That page or record does not exist.</p>'
                  '<a class="btn" href="/">Go home</a></div></div>', "404"), 404

@app.errorhandler(413)
def e413(err):
    flash("File too large — maximum 8 MB per upload.", "err")
    return redirect(url_for("register"))

# ------------------------------------------------------------------ START
with app.app_context():
    init_db()

if __name__ == "__main__":
    print("ProConnect running → http://127.0.0.1:5000")
    app.run(debug=True, host="0.0.0.0", port=5000)
