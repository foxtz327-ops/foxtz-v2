import os, uuid
from functools import wraps
from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for, session, flash, abort
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
import cloudinary, cloudinary.uploader
try:
    import psycopg2
    import psycopg2.extras
except ImportError:
    psycopg2 = None

import sqlite3

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-secret")

DATABASE_URL = os.environ.get("DATABASE_URL")
DATABASE = os.environ.get("DATABASE", "foxtz.db")
UPLOAD_FOLDER = "static/uploads"
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024
ALLOWED_EXT = {"jpg", "jpeg", "png", "webp"}

if os.environ.get("CLOUDINARY_CLOUD_NAME"):
    cloudinary.config(
        cloud_name=os.environ.get("CLOUDINARY_CLOUD_NAME"),
        api_key=os.environ.get("CLOUDINARY_API_KEY"),
        api_secret=os.environ.get("CLOUDINARY_API_SECRET"),
    )
    CLOUDINARY_ENABLED = True
elif os.environ.get("CLOUDINARY_URL"):
    cloudinary.config()
    CLOUDINARY_ENABLED = True
else:
    CLOUDINARY_ENABLED = False

BEI_USAJILI = {
    "mteja": 0, "muuzaji": 15000, "mfanyabiashara": 15000, "dereva": 10000,
}

def is_pg():
    return bool(DATABASE_URL and psycopg2 is not None)

class PGConnection:
    def __init__(self, connection):
        self.connection = connection

    def execute(self, query, params=None):
        cur = self.connection.cursor()
        if params is None:
            cur.execute(query)
        else:
            cur.execute(query, params)
        return cur

    def __getattr__(self, name):
        return getattr(self.connection, name)


def get_db():
    if is_pg():
        con = psycopg2.connect(
            DATABASE_URL,
            cursor_factory=psycopg2.extras.RealDictCursor
        )
        return PGConnection(con)

    con = sqlite3.connect(DATABASE)
    con.row_factory = sqlite3.Row
    return con

def sql(q):
    return q.replace("?", "%s") if is_pg() else q

def init_db():
    con = get_db()
    cur = con.cursor()
    if is_pg():
        cur.execute("""
        CREATE TABLE IF NOT EXISTS watumiaji (
            id SERIAL PRIMARY KEY, jina TEXT NOT NULL, email TEXT UNIQUE NOT NULL,
            simu TEXT, eneo TEXT, neno_la_siri TEXT NOT NULL,
            role TEXT DEFAULT 'mteja', ameshalipa INTEGER DEFAULT 0,
            kumbukumbu TEXT, tarehe TEXT NOT NULL
        )""")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS bidhaa (
            id SERIAL PRIMARY KEY, jina TEXT NOT NULL, maelezo TEXT,
            bei REAL NOT NULL, picha TEXT, muuzaji_id INTEGER, tarehe TEXT NOT NULL
        )""")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS oda (
            id SERIAL PRIMARY KEY, mteja_id INTEGER NOT NULL, bidhaa_id INTEGER NOT NULL,
            kiasi INTEGER DEFAULT 1, eneo TEXT, simu TEXT, hali TEXT DEFAULT 'mpya',
            muuzaji_id INTEGER, dereva_id INTEGER, tarehe TEXT NOT NULL
        )""")
    else:
        cur.executescript("""
        CREATE TABLE IF NOT EXISTS watumiaji (
            id INTEGER PRIMARY KEY AUTOINCREMENT, jina TEXT NOT NULL, email TEXT UNIQUE NOT NULL,
            simu TEXT, eneo TEXT, neno_la_siri TEXT NOT NULL,
            role TEXT DEFAULT 'mteja', ameshalipa INTEGER DEFAULT 0,
            kumbukumbu TEXT, tarehe TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS bidhaa (
            id INTEGER PRIMARY KEY AUTOINCREMENT, jina TEXT NOT NULL, maelezo TEXT,
            bei REAL NOT NULL, picha TEXT, muuzaji_id INTEGER, tarehe TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS oda (
            id INTEGER PRIMARY KEY AUTOINCREMENT, mteja_id INTEGER NOT NULL, bidhaa_id INTEGER NOT NULL,
            kiasi INTEGER DEFAULT 1, eneo TEXT, simu TEXT, hali TEXT DEFAULT 'mpya',
            muuzaji_id INTEGER, dereva_id INTEGER, tarehe TEXT NOT NULL
        );
        """)
    # Ongeza aina ya bidhaa bila kufuta taarifa za zamani
    if is_pg():
        cur.execute("ALTER TABLE bidhaa ADD COLUMN IF NOT EXISTS aina TEXT DEFAULT 'bidhaa'")
    else:
        columns = [row[1] for row in cur.execute("PRAGMA table_info(bidhaa)").fetchall()]
        if "aina" not in columns:
            cur.execute("ALTER TABLE bidhaa ADD COLUMN aina TEXT DEFAULT 'bidhaa'")

    # Tambua chakula cha zamani kwa kutumia akaunti ya muuzaji
    cur.execute("""
        UPDATE bidhaa SET aina='chakula'
        WHERE muuzaji_id IN (
            SELECT id FROM watumiaji WHERE role='muuzaji'
        )
    """)

    con.commit()
    try:
        cur.execute("ALTER TABLE watumiaji ADD COLUMN IF NOT EXISTS referral_code TEXT UNIQUE")
        cur.execute("ALTER TABLE watumiaji ADD COLUMN IF NOT EXISTS referred_by INTEGER")
        cur.execute("ALTER TABLE watumiaji ADD COLUMN IF NOT EXISTS wallet REAL DEFAULT 0")
        cur.execute("ALTER TABLE bidhaa ADD COLUMN IF NOT EXISTS picha_nyingine TEXT DEFAULT ''")
        cur.execute("ALTER TABLE bidhaa ADD COLUMN IF NOT EXISTS saizi TEXT DEFAULT ''")
        cur.execute("ALTER TABLE bidhaa ADD COLUMN IF NOT EXISTS rangi TEXT DEFAULT ''")
        con.commit()
    except Exception:
        pass
    con.close()

init_db()

def picha_url(path):
    if not path: return "https://via.placeholder.com/400x300?text=Hakuna+Picha"
    if path.startswith("http"): return path
    path = path.lstrip("/")
    if not path.startswith("static/"): path = "static/" + path
    return "/" + path

def picha_ni_sahihi(fs, ext):
    h = fs.read(16); fs.seek(0)
    if ext in ("jpg", "jpeg"): return h.startswith(b"\xff\xd8\xff")
    if ext == "png": return h.startswith(b"\x89PNG\r\n\x1a\n")
    if ext == "webp": return len(h) >= 12 and h[:4] == b"RIFF" and h[8:12] == b"WEBP"
    return False

def hifadhi_picha(file):
    if not file or not file.filename: return None
    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in ALLOWED_EXT: raise ValueError("Aina ya faili haikubaliwi.")
    if not picha_ni_sahihi(file.stream, ext): raise ValueError("Faili si picha halali.")
    if CLOUDINARY_ENABLED:
        r = cloudinary.uploader.upload(file.stream, folder="foxtz", resource_type="image")
        return r["secure_url"]
    fn = secure_filename(uuid.uuid4().hex + "." + ext)
    file.save(os.path.join(app.config["UPLOAD_FOLDER"], fn))
    return "static/uploads/" + fn

def login_required(f):
    @wraps(f)
    def w(*a, **k):
        if not session.get("user_id"):
            flash("Ingia kwanza.", "warning")
            return redirect(url_for("login"))
        return f(*a, **k)
    return w

def admin_required(f):
    @wraps(f)
    def w(*a, **k):
        if session.get("role") != "admin": abort(403)
        return f(*a, **k)
    return w

def muuzaji_required(f):
    @wraps(f)
    def w(*a, **k):
        if session.get("role") not in ("muuzaji", "mfanyabiashara", "admin"): abort(403)
        return f(*a, **k)
    return w

def dereva_required(f):
    @wraps(f)
    def w(*a, **k):
        if session.get("role") != "dereva": abort(403)
        if not session.get("ameshalipa"):
            flash("Akaunti yako inasubiri uthibitisho wa malipo.", "warning")
            return redirect(url_for("lipa_ada"))
        return f(*a, **k)
    return w

@app.context_processor
def inject_globals():
    return {
        "picha_url": picha_url,
        "jina_la_mtumiaji": session.get("jina"),
        "role": session.get("role"),
        "ameshalipa": session.get("ameshalipa"),
        "BEI_USAJILI": BEI_USAJILI,
    }

@app.route("/")
def index():
    con = get_db()
    bidhaa = con.execute(sql("SELECT b.*, w.simu AS muuzaji_simu, w.jina AS muuzaji FROM bidhaa b LEFT JOIN watumiaji w ON b.muuzaji_id=w.id ORDER BY b.id DESC")).fetchall()
    con.close()
    return render_template("index.html", bidhaa=bidhaa)

@app.route("/bidhaa")
def bidhaa_list():
    q = request.args.get("q", "").strip()
    con = get_db()
    if q:
        bidhaa = con.execute(sql("SELECT * FROM bidhaa WHERE jina LIKE ? ORDER BY id DESC"), (f"%{q}%",)).fetchall()
    else:
        bidhaa = con.execute(sql("SELECT * FROM bidhaa ORDER BY id DESC")).fetchall()
    con.close()
    return render_template("bidhaa.html", bidhaa=bidhaa, q=q)

@app.route("/chakula")
def chakula_list():
    q = request.args.get("q", "").strip()
    con = get_db()
    like = f"%{q}%" if q else "%"
    chakula = con.execute(sql("SELECT b.*, w.jina AS muuzaji FROM bidhaa b LEFT JOIN watumiaji w ON b.muuzaji_id=w.id WHERE b.aina='chakula' AND b.jina LIKE ? ORDER BY b.id DESC"), (like,)).fetchall()
    con.close()
    return render_template("chakula.html", chakula=chakula, q=q)

@app.route("/tafuta")
def tafuta():
    q = request.args.get("q", "").strip()
    con = get_db()
    like = f"%{q}%"
    matokeo = con.execute(sql("""
        SELECT b.*, w.jina AS muuzaji
        FROM bidhaa b
        LEFT JOIN watumiaji w ON b.muuzaji_id=w.id
        WHERE b.jina LIKE ? OR b.maelezo LIKE ?
        ORDER BY b.id DESC
    """), (like, like)).fetchall()
    con.close()
    return render_template("tafuta.html", matokeo=matokeo, q=q)


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        jina = request.form.get("jina", "").strip()
        email = request.form.get("email", "").strip().lower()
        simu = request.form.get("simu", "").strip()
        eneo = request.form.get("eneo", "").strip()
        siri = request.form.get("siri", "")
        role = request.form.get("role", "mteja")
        if role not in BEI_USAJILI: role = "mteja"
        if not jina or not email or len(siri) < 6:
            flash("Jaza taarifa zote.", "danger")
            return redirect(url_for("register"))
        con = get_db()
        ref_code = uuid.uuid4().hex[:8]
        ref = request.form.get("ref", "").strip()
        ref_user_id = None
        if ref:
            r = con.execute(sql("SELECT id FROM watumiaji WHERE referral_code=?"), (ref,)).fetchone()
            if r:
                ref_user_id = r["id"]
        try:
            con.execute(sql("INSERT INTO watumiaji (jina,email,simu,eneo,neno_la_siri,role,ameshalipa,referral_code,referred_by,wallet,tarehe) VALUES (?,?,?,?,?,?,?,?,?,?,?)"),
                        (jina, email, simu, eneo, generate_password_hash(siri), role, 0, ref_code, ref_user_id, 0, datetime.now().isoformat()))
            if ref_user_id:
                cnt = con.execute(sql("SELECT COUNT(*) AS c FROM watumiaji WHERE referred_by=?"), (ref_user_id,)).fetchone()["c"]
                if cnt == 5:
                    con.execute(sql("UPDATE watumiaji SET wallet = COALESCE(wallet,0) + 20 WHERE id=?"), (ref_user_id,))
            con.commit()
        except Exception:
            con.close()
            flash("Email imesajiliwa.", "danger")
            return redirect(url_for("register"))
        con.close()
        flash("Usajili umefanikiwa. Ingia sasa.", "success")
        return redirect(url_for("login"))
    return render_template("register.html")

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        siri = request.form.get("siri", "")
        con = get_db()
        m = con.execute(sql("SELECT * FROM watumiaji WHERE email=?"), (email,)).fetchone()
        con.close()
        if m and check_password_hash(m["neno_la_siri"], siri):
            session["user_id"] = m["id"]; session["jina"] = m["jina"]
            session["role"] = m["role"]; session["ameshalipa"] = bool(m["ameshalipa"])
            if m["role"] in ("muuzaji", "mfanyabiashara", "dereva") and not m["ameshalipa"]:
                flash("Tafadhali lipa ada na usubiri uthibitisho wa Admin.", "warning")
                return redirect(url_for("lipa_ada"))
            pending_id = session.pop("pending_bidhaa_id", None)
            pending_kiasi = session.pop("pending_kiasi", 1)
            if pending_id and m["role"] == "mteja":
                con2 = get_db()
                b = con2.execute(sql("SELECT * FROM bidhaa WHERE id=?"), (pending_id,)).fetchone()
                con2.execute(sql("INSERT INTO oda (mteja_id,bidhaa_id,kiasi,eneo,simu,hali,muuzaji_id,tarehe) VALUES (?,?,?,?,?,?,?,?)"),
                             (m["id"], pending_id, pending_kiasi, m["eneo"], m["simu"], "mpya", b["muuzaji_id"] if b else None, datetime.now().isoformat()))
                con2.commit(); con2.close()
                return redirect(url_for("oda_zangu"))
            return redirect(url_for("index"))
        flash("Taarifa si sahihi.", "danger")
    return render_template("login.html")

@app.route("/logout")
def logout():
    session.clear(); return redirect(url_for("index"))

@app.route("/lipa-ada", methods=["GET", "POST"])
@login_required
def lipa_ada():
    role = session.get("role")
    if role not in ("muuzaji", "mfanyabiashara", "dereva"): return redirect(url_for("index"))
    bei = BEI_USAJILI[role]
    if request.method == "POST":
        kumbukumbu = request.form.get("kumbukumbu", "").strip()
        if not kumbukumbu:
            flash("Weka namba ya muamala.", "danger"); return redirect(url_for("lipa_ada"))
        con = get_db()
        con.execute(sql("UPDATE watumiaji SET kumbukumbu=? WHERE id=?"), (kumbukumbu, session["user_id"]))
        con.commit(); con.close()
        flash("Taarifa zako zimetumwa. Subiri Admin athibitishe.", "success")
        return redirect(url_for("lipa_ada"))
    con = get_db()
    m = con.execute(sql("SELECT kumbukumbu, ameshalipa FROM watumiaji WHERE id=?"), (session["user_id"],)).fetchone()
    con.close()
    return render_template("lipa_ada.html", bei=bei, role=role, kumbukumbu=m["kumbukumbu"], ameshalipa=m["ameshalipa"])

@app.route("/admin/malipo")
@login_required
@admin_required
def admin_malipo():
    con = get_db()
    walioomba = con.execute(sql("SELECT * FROM watumiaji WHERE role IN ('muuzaji','mfanyabiashara','dereva') AND ameshalipa=0 AND kumbukumbu IS NOT NULL AND kumbukumbu != '' ORDER BY id DESC")).fetchall()
    con.close()
    return render_template("admin_malipo.html", walioomba=walioomba)

@app.route("/admin/malipo/thibitisha/<int:uid>", methods=["POST"])
@login_required
@admin_required
def admin_thibitisha(uid):
    con = get_db(); con.execute(sql("UPDATE watumiaji SET ameshalipa=1 WHERE id=?"), (uid,)); con.commit(); con.close()
    flash("Malipo yamethibitishwa.", "success"); return redirect(url_for("admin_malipo"))

@app.route("/admin/malipo/kataa/<int:uid>", methods=["POST"])
@login_required
@admin_required
def admin_kataa(uid):
    con = get_db(); con.execute(sql("UPDATE watumiaji SET kumbukumbu=NULL WHERE id=?"), (uid,)); con.commit(); con.close()
    flash("Ombi limekataliwa.", "success"); return redirect(url_for("admin_malipo"))

@app.route("/admin/oda")
@login_required
@admin_required
def admin_oda():
    con = get_db()
    oda = con.execute(sql("""
        SELECT o.*, b.jina AS bidhaa_jina, b.bei, m.jina AS mteja, d.jina AS dereva
        FROM oda o JOIN bidhaa b ON o.bidhaa_id=b.id JOIN watumiaji m ON o.mteja_id=m.id
        LEFT JOIN watumiaji d ON o.dereva_id=d.id ORDER BY o.id DESC
    """)).fetchall()
    jumla = sum((o["bei"] * o["kiasi"]) for o in oda if o["hali"] == "imekamilika")
    con.close()
    return render_template("admin_oda.html", oda=oda, jumla=jumla)

@app.route("/muuzaji/bidhaa", methods=["GET", "POST"])
@login_required
@muuzaji_required
def muuzaji_bidhaa():
    con = get_db()
    if request.method == "POST":
        jina = request.form.get("jina", "").strip()
        maelezo = request.form.get("maelezo", "").strip()
        try: bei = float(request.form.get("bei", "0"))
        except ValueError: flash("Bei si sahihi.", "danger"); return redirect(url_for("muuzaji_bidhaa"))
        try:
            picha = hifadhi_picha(request.files.get("picha"))
            p2 = hifadhi_picha(request.files.get("picha2")) or ""
            p3 = hifadhi_picha(request.files.get("picha3")) or ""
            p4 = hifadhi_picha(request.files.get("picha4")) or ""
            picha_nyingine = ",".join([x for x in [p2, p3, p4] if x])
        except Exception as e:
            flash("Picha imeshindwa: " + str(e)[:200], "danger"); return redirect(url_for("muuzaji_bidhaa"))
        saizi = request.form.get("saizi", "").strip()
        rangi = request.form.get("rangi", "").strip()
        aina = "chakula" if session.get("role") == "muuzaji" else "bidhaa"
        con.execute(sql("INSERT INTO bidhaa (jina,maelezo,bei,picha,picha_nyingine,saizi,rangi,muuzaji_id,tarehe,aina) VALUES (?,?,?,?,?,?,?,?,?,?)"),
                    (jina, maelezo, bei, picha, picha_nyingine, saizi, rangi, session["user_id"], datetime.now().isoformat(), aina))
        con.commit(); con.close()
        flash("Bidhaa imeongezwa.", "success"); return redirect(url_for("muuzaji_bidhaa"))
    bidhaa = con.execute(sql("SELECT * FROM bidhaa WHERE muuzaji_id=? ORDER BY id DESC"), (session["user_id"],)).fetchall()
    con.close()
    return render_template("muuzaji_bidhaa.html", bidhaa=bidhaa)

@app.route("/muuzaji/bidhaa/futa/<int:bidhaa_id>", methods=["POST"])
@login_required
@muuzaji_required
def muuzaji_futa_bidhaa(bidhaa_id):
    con = get_db(); con.execute(sql("DELETE FROM bidhaa WHERE id=? AND muuzaji_id=?"), (bidhaa_id, session["user_id"])); con.commit(); con.close()
    flash("Bidhaa imefutwa.", "success"); return redirect(url_for("muuzaji_bidhaa"))

@app.route("/admin/bidhaa/futa/<int:bidhaa_id>", methods=["POST"])
@login_required
@admin_required
def admin_futa_bidhaa(bidhaa_id):
    con = get_db(); con.execute(sql("DELETE FROM bidhaa WHERE id=?"), (bidhaa_id,)); con.commit(); con.close()
    flash("Bidhaa imefutwa na Admin.", "success"); return redirect(url_for("bidhaa_list"))

@app.route("/agiza/<int:bidhaa_id>", methods=["POST"])
def agiza(bidhaa_id):
    kiasi = int(request.form.get("kiasi", 1))
    if not session.get("user_id"):
        session["pending_bidhaa_id"] = bidhaa_id; session["pending_kiasi"] = kiasi
        flash("Tafadhali jisajili kwa bure ili kuagiza bidhaa hii.", "warning")
        return redirect(url_for("register"))
    if session.get("role") != "mteja":
        flash("Ni wateja tu wanaweza kufanya oda.", "warning"); return redirect(url_for("bidhaa_list"))
    con = get_db()
    b = con.execute(sql("SELECT * FROM bidhaa WHERE id=?"), (bidhaa_id,)).fetchone()
    m = con.execute(sql("SELECT * FROM watumiaji WHERE id=?"), (session["user_id"],)).fetchone()
    if not b: con.close(); abort(404)
    con.execute(sql("INSERT INTO oda (mteja_id,bidhaa_id,kiasi,eneo,simu,hali,muuzaji_id,tarehe) VALUES (?,?,?,?,?,?,?,?)"),
                (session["user_id"], bidhaa_id, kiasi, m["eneo"], m["simu"], "mpya", b["muuzaji_id"], datetime.now().isoformat()))
    con.commit(); con.close()
    flash("Oda yako imepokelewa! Utalipa ukifikiwa.", "success")
    return redirect(url_for("oda_zangu"))

@app.route("/oda-zangu")
@login_required
def oda_zangu():
    con = get_db()
    oda = con.execute(sql("""
        SELECT o.*, b.jina AS bidhaa_jina, b.bei, w.jina AS dereva
        FROM oda o JOIN bidhaa b ON o.bidhaa_id=b.id LEFT JOIN watumiaji w ON o.dereva_id=w.id
        WHERE o.mteja_id=? ORDER BY o.id DESC
    """), (session["user_id"],)).fetchall()
    con.close()
    return render_template("oda_zangu.html", oda=oda)

@app.route("/muuzaji/oda")
@login_required
@muuzaji_required
def muuzaji_oda():
    con = get_db()
    oda = con.execute(sql("""
        SELECT o.*, b.jina AS bidhaa_jina, m.jina AS mteja, m.simu AS mteja_simu
        FROM oda o JOIN bidhaa b ON o.bidhaa_id=b.id JOIN watumiaji m ON o.mteja_id=m.id
        WHERE o.muuzaji_id=? ORDER BY o.id DESC
    """), (session["user_id"],)).fetchall()
    con.close()
    return render_template("muuzaji_oda.html", oda=oda)

@app.route("/muuzaji/oda/tayari/<int:oda_id>", methods=["POST"])
@login_required
@muuzaji_required
def muuzaji_tayari(oda_id):
    con = get_db()
    con.execute(sql("UPDATE oda SET hali='tayari' WHERE id=? AND muuzaji_id=? AND hali='mpya'"), (oda_id, session["user_id"]))
    con.commit(); con.close()
    flash("Oda imewekwa tayari kwa dereva.", "success")
    return redirect(url_for("muuzaji_oda"))

@app.route("/dereva/oda")
@login_required
@dereva_required
def dereva_oda():
    con = get_db()
    oda = con.execute(sql("""
        SELECT o.*, b.jina AS bidhaa_jina, m.jina AS mteja
        FROM oda o JOIN bidhaa b ON o.bidhaa_id=b.id JOIN watumiaji m ON o.mteja_id=m.id
        WHERE o.hali='tayari' OR (o.dereva_id=? AND o.hali IN ('inasafirishwa','imekamilika'))
        ORDER BY o.id DESC
    """), (session["user_id"],)).fetchall()
    con.close()
    return render_template("dereva_oda.html", oda=oda)

@app.route("/dereva/chukua/<int:oda_id>", methods=["POST"])
@login_required
@dereva_required
def dereva_chukua(oda_id):
    con = get_db(); con.execute(sql("UPDATE oda SET dereva_id=?, hali='inasafirishwa' WHERE id=? AND hali='tayari'"), (session["user_id"], oda_id)); con.commit(); con.close()
    flash("Umepokea oda.", "success"); return redirect(url_for("dereva_oda"))

@app.route("/dereva/kamilisha/<int:oda_id>", methods=["POST"])
@login_required
@dereva_required
def dereva_kamilisha(oda_id):
    con = get_db(); con.execute(sql("UPDATE oda SET hali='imekamilika' WHERE id=? AND dereva_id=?"), (oda_id, session["user_id"])); con.commit(); con.close()
    flash("Oda imekamilika na malipo yamepokelewa.", "success"); return redirect(url_for("dereva_oda"))

@app.errorhandler(403)
def e403(e): return render_template("403.html"), 403
@app.errorhandler(404)
def e404(e): return render_template("404.html"), 404


@app.route("/admin/watumiaji")
@login_required
@admin_required
def admin_watumiaji():
    con = get_db()
    watumiaji = con.execute(sql("SELECT * FROM watumiaji ORDER BY id DESC")).fetchall()
    con.close()
    return render_template("admin_watumiaji.html", watumiaji=watumiaji)

@app.route("/admin/watumiaji/futa/<int:uid>", methods=["POST"])
@login_required
@admin_required
def admin_futa_mtumiaji(uid):
    if session.get("user_id") == uid:
        flash("Huwezi kufuta akaunti yako mwenyewe.", "danger")
        return redirect(url_for("admin_watumiaji"))
    con = get_db()
    con.execute(sql("DELETE FROM oda WHERE mteja_id=? OR dereva_id=?"), (uid, uid))
    con.execute(sql("DELETE FROM bidhaa WHERE muuzaji_id=?"), (uid,))
    con.execute(sql("DELETE FROM watumiaji WHERE id=?"), (uid,))
    con.commit(); con.close()
    flash("Mtumiaji amefutwa kabisa.", "success")
    return redirect(url_for("admin_watumiaji"))


@app.route("/r/<code>")
def referral(code):
    return redirect(url_for("register", ref=code))


@app.route("/admin/referral")
@login_required
@admin_required
def admin_referral():
    con = get_db()
    users = con.execute(sql("""
        SELECT w.*,
               (SELECT COUNT(*) FROM watumiaji x WHERE x.referred_by = w.id) AS referred_count,
               (SELECT STRING_AGG(x.jina, ', ') FROM watumiaji x WHERE x.referred_by = w.id) AS referred_names
        FROM watumiaji w ORDER BY w.id DESC
    """)).fetchall()
    con.close()
    return render_template("admin_referral.html", users=users)


@app.route("/alika")
@login_required
def alika():
    con = get_db()
    u = con.execute(sql("SELECT * FROM watumiaji WHERE id=?"), (session["user_id"],)).fetchone()
    cnt = con.execute(sql("SELECT COUNT(*) AS c FROM watumiaji WHERE referred_by=?"), (session["user_id"],)).fetchone()["c"]
    con.close()
    return render_template("alika.html", u=u, cnt=cnt)

def tengeneza_admin():
    email = input("Admin email: ").strip().lower()
    siri = input("Password: ")
    jina = input("Jina: ").strip() or "Admin"
    con = get_db()
    try:
        con.execute(sql("INSERT INTO watumiaji (jina,email,neno_la_siri,role,ameshalipa,tarehe) VALUES (?,?,?,?,?,?)"),
                    (jina, email, generate_password_hash(siri), "admin", 1, datetime.now().isoformat()))
        con.commit(); print("Admin ameundwa.")
    except Exception:
        print("Email ipo.")
    con.close()

def tengeneza_admin_auto():
    con = get_db()
    pw = generate_password_hash("NenoLakoGumu2026!")
    try:
        if is_pg():
            cur = con.cursor()
            cur.execute(
                "INSERT INTO watumiaji (jina,email,neno_la_siri,role,ameshalipa,tarehe) VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (email) DO UPDATE SET neno_la_siri=EXCLUDED.neno_la_siri",
                ("Admin", "admin@foxtz.com", pw, "admin", 1, datetime.now().isoformat())
            )
            cur.close()
        else:
            con.execute(
                "INSERT OR REPLACE INTO watumiaji (jina,email,neno_la_siri,role,ameshalipa,tarehe) VALUES (?,?,?,?,?,?)",
                ("Admin", "admin@foxtz.com", pw, "admin", 1, datetime.now().isoformat())
            )
        con.commit()
    finally:
        con.close()

tengeneza_admin_auto()

if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5000)
