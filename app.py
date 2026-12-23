from flask import Flask, render_template, request, jsonify, session, redirect, url_for, flash
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import date, timedelta
import math
import secrets
import sqlite3
import unicodedata
from pathlib import Path
from contextlib import closing
from nutrition_reference import reference, period

app = Flask(__name__)
app.secret_key = secrets.token_hex(32) # 再起動時は再ログイン
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
DB_PATH = Path(__file__).parent / "my_database.db"

# 添付された raw_food_data の見出し・成分識別子で確認した列番号。
# 14、17 は注記、32 は空欄、61 は備考のため栄養素から除外。
# (識別キー, 列番号, 表示名)
NUTRIENT_GROUPS = {
    "基本成分": [
        ("energy_kcal", 6, "エネルギー (kcal)"),
        ("energy_kj", 5, "エネルギー (kJ)"),
        ("water", 7, "水分 (g)"),
        ("protein", 9, "タンパク質 (g)"),
        ("fat", 12, "脂質 (g)"),
        ("carbohydrate", 20, "炭水化物 (g)"),
        ("fiber", 18, "食物繊維総量 (g)"),
        ("salt", 60, "食塩相当量 (g)"),
    ],
    "その他の一般成分": [
        ("refuse", 4, "廃棄率 (%)"),
        ("protein_amino", 8, "アミノ酸組成によるタンパク質 (g)"),
        ("triacylglycerol", 10, "脂肪酸のトリアシルグリセロール当量 (g)"),
        ("cholesterol", 11, "コレステロール (mg)"),
        ("carb_mono", 13, "利用可能炭水化物・単糖当量 (g)"),
        ("carb_mass", 15, "利用可能炭水化物・質量計 (g)"),
        ("carb_diff", 16, "差引き法による利用可能炭水化物 (g)"),
        ("sugar_alcohol", 19, "糖アルコール (g)"),
        ("organic_acid", 21, "有機酸 (g)"),
        ("ash", 22, "灰分 (g)"),
        ("alcohol", 59, "アルコール (g)"),
    ],
    "ミネラル": [
        ("sodium", 23, "ナトリウム (mg)"),
        ("potassium", 24, "カリウム (mg)"),
        ("calcium", 25, "カルシウム (mg)"),
        ("magnesium", 26, "マグネシウム (mg)"),
        ("phosphorus", 27, "リン (mg)"),
        ("iron", 28, "鉄 (mg)"),
        ("zinc", 29, "亜鉛 (mg)"),
        ("copper", 30, "銅 (mg)"),
        ("manganese", 31, "マンガン (mg)"),
        ("iodine", 33, "ヨウ素 (μg)"),
        ("selenium", 34, "セレン (μg)"),
        ("chromium", 35, "クロム (μg)"),
        ("molybdenum", 36, "モリブデン (μg)"),
    ],
    "脂溶性ビタミン": [
        ("vitamin_a", 42, "ビタミンA・レチノール活性当量 (μg)"),
        ("retinol", 37, "レチノール (μg)"),
        ("alpha_carotene", 38, "α-カロテン (μg)"),
        ("beta_carotene", 39, "β-カロテン (μg)"),
        ("beta_cryptoxanthin", 40, "β-クリプトキサンチン (μg)"),
        ("beta_carotene_eq", 41, "β-カロテン当量 (μg)"),
        ("vitamin_d", 43, "ビタミンD (μg)"),
        ("vitamin_e", 44, "ビタミンE・α-トコフェロール (mg)"),
        ("beta_tocopherol", 45, "β-トコフェロール (mg)"),
        ("gamma_tocopherol", 46, "γ-トコフェロール (mg)"),
        ("delta_tocopherol", 47, "δ-トコフェロール (mg)"),
        ("vitamin_k", 48, "ビタミンK (μg)"),
    ],
    "水溶性ビタミン": [
        ("vitamin_b1", 49, "ビタミンB1 (mg)"),
        ("vitamin_b2", 50, "ビタミンB2 (mg)"),
        ("niacin", 51, "ナイアシン・B3 (mg)"),
        ("niacin_eq", 52, "ナイアシン当量 (mg)"),
        ("pantothenic", 56, "パントテン酸・B5 (mg)"),
        ("vitamin_b6", 53, "ビタミンB6 (mg)"),
        ("biotin", 57, "ビオチン・B7 (μg)"),
        ("folate", 55, "葉酸・B9 (μg)"),
        ("vitamin_b12", 54, "ビタミンB12 (μg)"),
        ("vitamin_c", 58, "ビタミンC (mg)"),
    ],
}

NUTRIENTS = {
    key: (str(column), name)
    for group in NUTRIENT_GROUPS.values()
    for key, column, name in group
}

# Excelから取り込まれた見出し行・注釈行を検索結果に含めない。
FOOD_WHERE = """length(trim("1")) = 5
                AND trim("1") NOT GLOB '*[^0-9]*'
                AND "3" IS NOT NULL AND trim("3") <> ''"""


def connect_db():
    # 誤って空のDBを生成しないように、読み取り専用で開く。
    return sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)


def keyword_conditions(keyword):
    # 空白区切りで複数ワードをAND検索。%や_も普通の文字として扱う。
    words = keyword.split()
    sql = "".join(' AND instr(lower("3"), lower(?)) > 0' for _ in words)
    return sql, words


@app.route("/")
def main_menu():
    return render_template("main_menu.html", notices=expiry_notices())


@app.route("/food-search")
def index():
    return render_template("index.html", groups=NUTRIENT_GROUPS)


@app.route("/search")
def search():
    keyword = request.args.get("keyword", "").strip()
    selected = list(dict.fromkeys(request.args.get("nutrients", "").split(",")))
    columns = ['"3"']
    headers = ["食品名"]

    # 登録済みのキーだけをSQLに使用する。
    for nutrient in selected:
        if nutrient in NUTRIENTS:
            column, name = NUTRIENTS[nutrient]
            columns.append(f'"{column}"')
            headers.append(name)

    if not keyword:
        return jsonify(headers=headers, rows=[])

    conditions, params = keyword_conditions(keyword)
    sql = f"SELECT {', '.join(columns)} FROM raw_food_data WHERE {FOOD_WHERE}"
    sql += conditions
    # 候補を選択した場合は食品名の完全一致で検索。
    if request.args.get("exact") == "1":
        sql += ' AND "3" = ?'
        params.append(keyword)
    sql += ' ORDER BY "1"'

    try:
        with closing(connect_db()) as conn:
            rows = conn.execute(sql, params).fetchall()
    except sqlite3.Error:
        app.logger.exception("Food search failed")
        return jsonify(error="食品データベースを読み込めません。"), 500
    with closing(personal_conn()) as conn:
        for r in conn.execute("SELECT * FROM saved_foods WHERE user_id=? AND kind='favorite'",(session["user_id"],)):
            name=r["food_name"]+"（お気に入り）"
            match=(keyword==name or keyword==r["food_name"]) if request.args.get("exact")=="1" else all(w.casefold() in name.casefold() for w in keyword.split())
            if match:
                vals=saved_values(conn,r["item_id"])
                row=[name]
                for k in selected:
                    if k in NUTRIENTS:
                        v=vals.get(k,{})
                        x=v.get("amount")
                        if x is None: x="Tr" if v.get("status") in ("trace","estimated_trace") else "-"
                        elif v.get("status")=="estimated":x="("+str(round(x,6))+")"
                        row.append(x)
                rows.append(row)
    return jsonify(headers=headers, rows=rows)


@app.route("/suggest")
def suggest():
    keyword = request.args.get("keyword", "").strip()
    if not keyword:
        return jsonify(suggestions=[])
    conditions, params = keyword_conditions(keyword)
    # 部分一致する食品名を最大5件取得。先頭一致・短い食品名を優先。
    sql = f'''
        SELECT DISTINCT "3" FROM raw_food_data
        WHERE {FOOD_WHERE}{conditions}
        ORDER BY CASE WHEN instr(lower("3"), lower(?)) = 1 THEN 0 ELSE 1 END,
                 length("3"), "3"
        LIMIT 5
    '''
    try:
        with closing(connect_db()) as conn:
            rows = conn.execute(sql, [*params, keyword]).fetchall()
    except sqlite3.Error:
        app.logger.exception("Suggestion search failed")
        return jsonify(error="検索候補を取得できません。"), 500
    with closing(personal_conn()) as conn:
        custom=[r["food_name"]+"（お気に入り）" for r in conn.execute("SELECT food_name FROM saved_foods WHERE user_id=? AND kind='favorite'",(session["user_id"],)) if all(w.casefold() in r["food_name"].casefold() for w in keyword.split())]
    return jsonify(suggestions=(custom+[row[0] for row in rows])[:5])



# 個人用データは食品成分表と完全に分離する。
PERSONAL_DB = Path(__file__).parent / "personal_data.db"
MEAL_GROUPS = {g: [n for n in items if n[0] != "refuse"] for g, items in NUTRIENT_GROUPS.items()}
MEAL_NUTRIENTS = {k: (str(c), label) for items in MEAL_GROUPS.values() for k, c, label in items}

def personal_conn():
    conn = sqlite3.connect(PERSONAL_DB)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn

def init_personal_db():
    with closing(personal_conn()) as conn, conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS consumption_history (
            consumption_id INTEGER PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(user_id),
            consumed_date TEXT NOT NULL,
            food_id TEXT,
            food_name TEXT NOT NULL,
            consumed_weight REAL CHECK(consumed_weight > 0),
            source TEXT NOT NULL CHECK(source IN ('database','manual')),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS consumption_nutrients (
            consumption_id INTEGER NOT NULL REFERENCES consumption_history(consumption_id) ON DELETE CASCADE,
            nutrient_key TEXT NOT NULL,
            amount REAL CHECK(amount >= 0),
            status TEXT NOT NULL CHECK(status IN ('known','estimated','trace','estimated_trace','unknown')),
            PRIMARY KEY (consumption_id, nutrient_key)
        );
        CREATE TABLE IF NOT EXISTS saved_foods (
            item_id INTEGER PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(user_id),
            kind TEXT NOT NULL CHECK(kind IN ('inventory','favorite')),
            food_id TEXT,
            food_name TEXT NOT NULL,
            weight REAL NOT NULL CHECK(weight >= 0),
            stored_date TEXT NOT NULL,
            storage TEXT,
            expiry TEXT
        );
        CREATE TABLE IF NOT EXISTS saved_nutrients (
            item_id INTEGER NOT NULL REFERENCES saved_foods(item_id) ON DELETE CASCADE,
            nutrient_key TEXT NOT NULL,
            amount REAL CHECK(amount >= 0),
            status TEXT NOT NULL,
            PRIMARY KEY(item_id,nutrient_key)
        );
        CREATE TABLE IF NOT EXISTS meal_saved_food (
            consumption_id INTEGER PRIMARY KEY REFERENCES consumption_history(consumption_id) ON DELETE CASCADE,
            item_id INTEGER NOT NULL REFERENCES saved_foods(item_id)
        );
        CREATE TABLE IF NOT EXISTS meal_inventory_usage (
            consumption_id INTEGER NOT NULL REFERENCES consumption_history(consumption_id) ON DELETE CASCADE,
            item_id INTEGER NOT NULL REFERENCES saved_foods(item_id),
            quantity REAL NOT NULL CHECK(quantity>0),
            PRIMARY KEY(consumption_id,item_id)
        );
        CREATE TABLE IF NOT EXISTS user_profiles (
            user_id INTEGER PRIMARY KEY REFERENCES users(user_id),
            sex TEXT NOT NULL, age INTEGER NOT NULL, height REAL, weight REAL,
            activity TEXT NOT NULL, menstruation TEXT NOT NULL DEFAULT 'unknown'
        );
        CREATE TABLE IF NOT EXISTS recipe_ingredients (
            item_id INTEGER REFERENCES saved_foods(item_id) ON DELETE CASCADE,
            position INTEGER, food_name TEXT NOT NULL, weight REAL NOT NULL,
            PRIMARY KEY(item_id,position)
        );
        CREATE INDEX IF NOT EXISTS saved_foods_user ON saved_foods(user_id,kind);
        CREATE INDEX IF NOT EXISTS consumption_user_date ON consumption_history(user_id, consumed_date);
        """)

@app.before_request
def require_login():
    if request.endpoint in ("login", "register", "static"):
        return None
    if not session.get("user_id"):
        if request.path.startswith("/api/") or request.path in ("/search", "/suggest"):
            return jsonify(error="ログインしてください。"), 401
        return redirect(url_for("login"))

@app.after_request
def no_cached_personal_data(response):
    if session.get("user_id") or request.path.startswith("/api/"):
        response.headers["Cache-Control"]="no-store, max-age=0"
    return response

@app.context_processor
def shared_context():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(24)
    return dict(csrf=session["csrf"])

def valid_csrf():
    token = request.headers.get("X-CSRF-Token") or request.form.get("csrf", "")
    return bool(session.get("csrf") and secrets.compare_digest(token, session["csrf"]))

@app.route("/login", methods=["GET", "POST"])
def login():
    if session.get("user_id"):
        return redirect(url_for("main_menu"))
    error = ""
    if request.method == "POST":
        if not valid_csrf():
            return render_template("auth.html", register=False, error="画面を再読み込みしてください。"), 400
        name = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        with closing(personal_conn()) as conn:
            user = conn.execute("SELECT * FROM users WHERE username=?", (name,)).fetchone()
        if user and check_password_hash(user["password_hash"], password):
            session.clear()
            session.update(user_id=user["user_id"], username=user["username"])
            return redirect(url_for("main_menu"))
        error = "名前またはパスワードが違います。"
    return render_template("auth.html", register=False, error=error)

@app.route("/register", methods=["GET", "POST"])
def register():
    if session.get("user_id"):
        return redirect(url_for("main_menu"))
    error = ""
    if request.method == "POST":
        if not valid_csrf():
            return render_template("auth.html", register=True, error="画面を再読み込みしてください。"), 400
        name = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        if not name or len(name) > 60 or not password or len(password) > 128:
            error = "名前とパスワードを入力してください（名前60文字、パスワード128文字まで）。"
        elif password != request.form.get("confirm", ""):
            error = "パスワードが一致しません。"
        else:
            try:
                with closing(personal_conn()) as conn, conn:
                    conn.execute("INSERT INTO users(username,password_hash) VALUES (?,?)", (name, generate_password_hash(password)))
                flash("アカウントを作成しました。ログインしてください。")
                return redirect(url_for("login"))
            except sqlite3.IntegrityError:
                error = "この名前は既に登録されています。"
    return render_template("auth.html", register=True, error=error)

@app.route("/logout", methods=["POST"])
def logout():
    if not valid_csrf():
        return "画面を再読み込みしてください。", 400
    session.clear()
    return redirect(url_for("login"))

def parse_amount(raw):
    # 数値、推定値、微量、未測定を区別する。欠損は0にしない。
    if raw is None:
        return None, "unknown"
    s = str(raw).strip().replace("（", "(").replace("）", ")")
    estimated = s.startswith("(") and s.endswith(")")
    if estimated:
        s = s[1:-1].strip()
    if s.lower() == "tr":
        return None, "estimated_trace" if estimated else "trace"
    try:
        value = float(s)
        if math.isfinite(value) and value >= 0:
            return value, "estimated" if estimated else "known"
    except (ValueError, TypeError):
        pass
    return None, "unknown"

def food_details(food_id):
    if str(food_id).startswith("fav:"):
        try: fid=int(str(food_id)[4:])
        except ValueError: return None
        with closing(personal_conn()) as conn:
            row=conn.execute("SELECT * FROM saved_foods WHERE item_id=? AND user_id=? AND kind='favorite'",(fid,session["user_id"])).fetchone()
            if row is None:return None
            return dict(food_id="fav:"+str(fid),food_name=row["food_name"],nutrients=saved_values(conn,fid),favorite_id=fid)
    cols = ['"1"', '"3"'] + [f'"{c}"' for c, _ in MEAL_NUTRIENTS.values()]
    with closing(connect_db()) as conn:
        row = conn.execute(f"SELECT {', '.join(cols)} FROM raw_food_data WHERE {FOOD_WHERE} AND \"1\"=?", (food_id,)).fetchone()
    if row is None:
        return None
    nutrients = {}
    for k, raw in zip(MEAL_NUTRIENTS, row[2:]):
        amount, status = parse_amount(raw)
        nutrients[k] = {"amount": amount, "status": status}
    return dict(food_id=row[0], food_name=row[1], nutrients=nutrients)

@app.route("/api/food-candidates")
def food_candidates():
    keyword = request.args.get("keyword", "").strip()
    if not keyword:
        return jsonify(candidates=[])
    extra, params = keyword_conditions(keyword)
    with closing(connect_db()) as conn:
        rows = conn.execute(f"""SELECT DISTINCT "1","3" FROM raw_food_data
          WHERE {FOOD_WHERE}{extra}
          ORDER BY CASE WHEN instr(lower("3"),lower(?))=1 THEN 0 ELSE 1 END, length("3"), "3" LIMIT 5""", [*params, keyword]).fetchall()
    with closing(personal_conn()) as conn:
        favorites=conn.execute("SELECT item_id,food_name FROM saved_foods WHERE user_id=? AND kind='favorite' ORDER BY item_id DESC",(session["user_id"],)).fetchall()
    custom=[dict(food_id="fav:"+str(r["item_id"]),food_name=r["food_name"]) for r in favorites
            if all(w.casefold() in r["food_name"].casefold() for w in keyword.split())]
    return jsonify(candidates=(custom+[dict(food_id=r[0], food_name=r[1]) for r in rows])[:5])

@app.route("/api/food-detail")
def food_detail():
    food = food_details(request.args.get("food_id", ""))
    return jsonify(food) if food else (jsonify(error="食品が見つかりません。"), 404)

@app.route("/meals")
def meals():
    mode=request.args.get("mode")
    with closing(personal_conn()) as conn:
        has_stock=conn.execute("SELECT 1 FROM saved_foods WHERE user_id=? AND kind='inventory' AND weight>0 LIMIT 1",(session["user_id"],)).fetchone()
    if mode not in ("manual","database","inventory"):mode="inventory" if has_stock else "database"
    return render_template("meals.html",groups=MEAL_GROUPS,mode=mode,today=date.today().isoformat())

def normalized_food_name(name):
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())

def whole_egg_name(name):
    # 一般的な鶏卵の表記と、食品成分表の全卵（生・ゆで・ポーチド）を照合。
    # 卵白、卵黄、卵加工品、別の鳥の卵は対象外。
    n=normalized_food_name(name)
    return n in {"卵","たまご","鶏卵","全卵","鶏卵 全卵","卵(鶏)","鶏卵 全卵 生","鶏卵 全卵 ゆで","鶏卵 全卵 ポーチドエッグ","鶏卵 全卵 目玉焼き"}

def deduct_matching_inventory(conn, uid, record_id, day, food_id, name, weight, enabled, selected_id=None):
    # 履歴保存と同一トランザクションで処理する。異なる食品番号は自動一致にしない。
    if not enabled or weight is None:
        return 0.0
    rows=conn.execute("""SELECT item_id,food_id,food_name,weight FROM saved_foods
        WHERE user_id=? AND kind='inventory' AND weight>0 AND stored_date<=?
        ORDER BY CASE WHEN expiry IS NULL THEN 1 ELSE 0 END, expiry, stored_date, item_id""",(uid,day)).fetchall()
    if selected_id not in (None,""):
        try: selected_id=int(selected_id)
        except (ValueError,TypeError):raise ValueError("在庫の指定が不正です。")
        rows=[row for row in rows if row["item_id"]==selected_id]
        if not rows: raise ValueError("選択した在庫がありません。摂取日・残量を確認してください。")
    else:
        exact=[row for row in rows if (food_id and row["food_id"] and str(row["food_id"])==str(food_id))
               or ((not food_id or not row["food_id"]) and normalized_food_name(row["food_name"])==normalized_food_name(name))]
        # 全卵だけの限定的な別名対応。別種の卵や加工品を減算しない。
        # 複数の異なる候補があれば誤選択を避け、明示選択を求める。
        candidates=[row for row in rows if whole_egg_name(name) and whole_egg_name(row["food_name"])]
        if exact: rows=exact
        elif candidates and len({normalized_food_name(r["food_name"]) for r in candidates})==1:rows=candidates
        elif candidates:raise ValueError("鶏卵の在庫候補が複数あります。差し引く在庫を選択してください。")
        else:rows=[]
    remaining=weight
    for row in rows:
        if remaining<=0:break
        amount=min(remaining,row["weight"])
        conn.execute("UPDATE saved_foods SET weight=MAX(0,weight-?) WHERE item_id=?",(amount,row["item_id"]))
        conn.execute("INSERT INTO meal_inventory_usage VALUES(?,?,?)",(record_id,row["item_id"],amount))
        remaining-=amount
    return max(0.0,weight-remaining)

def inventory_changes(conn, record_id):
    return [dict(r) for r in conn.execute("""SELECT f.item_id, f.food_name, u.quantity AS deducted,
        f.weight AS remaining, f.weight+u.quantity AS previous FROM meal_inventory_usage u
        JOIN saved_foods f ON f.item_id=u.item_id WHERE u.consumption_id=? ORDER BY f.item_id""",(record_id,))]

@app.route("/api/meals", methods=["POST"])
def add_meal():
    if not valid_csrf():
        return jsonify(error="画面を再読み込みしてください。"), 400
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="入力形式が不正です。"), 400
    try:
        day = date.fromisoformat(str(data.get("date", ""))).isoformat()
        if day>date.today().isoformat():raise ValueError("未来の日付には摂取記録を登録できません。")
        mode = data.get("source")
        if mode not in ("database","manual"):
            raise ValueError("入力方法を選択してください。")
        raw_weight = data.get("weight")
        weight = None if raw_weight in (None, "") else float(raw_weight)
        if weight is not None and (not math.isfinite(weight) or not 0 < weight <= 1e8):
            raise ValueError("重量は0より大きい数値を入力してください。")
        favorite_id=None
        if mode == "database":
            if weight is None:
                raise ValueError("摂取重量を入力してください。")
            food = food_details(str(data.get("food_id","")))
            if food is None:
                raise ValueError("食品候補を選択してください。")
            food_id, name = food["food_id"], food["food_name"]
            favorite_id=food.get("favorite_id")
            if favorite_id: food_id=None; mode="manual"
            values = [(k, None if v["amount"] is None else v["amount"]*weight/100, v["status"])
                      for k,v in food["nutrients"].items()]
        else:
            name = str(data.get("food_name","")).strip()
            if not name or len(name) > 300:
                raise ValueError("食品名を入力してください（300文字まで）。")
            food_id = None
            entered = data.get("nutrients")
            if not isinstance(entered,dict):
                raise ValueError("栄養素の入力形式が不正です。")
            values = []
            for k in MEAL_NUTRIENTS:
                raw = entered.get(k, "")
                if raw in ("", None):
                    amount,status = None,"unknown"
                else:
                    try:
                        amount = float(raw)
                    except (TypeError, ValueError):
                        raise ValueError("栄養素には0以上の数値を入力してください。")
                    if not math.isfinite(amount) or not 0 <= amount <= 1e12:
                        raise ValueError("栄養素には0以上の有限な数値を入力してください。")
                    status = "known"
                values.append((k,amount,status))
            if not any(v[1] is not None for v in values):
                raise ValueError("栄養素を1項目以上入力してください。")
        # 一つの食事履歴と全成分値を同一トランザクションで保存。
        with closing(personal_conn()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.execute("""INSERT INTO consumption_history
                (user_id,consumed_date,food_id,food_name,consumed_weight,source) VALUES(?,?,?,?,?,?)""",
                (session["user_id"],day,food_id,name,weight,mode))
            conn.executemany("INSERT INTO consumption_nutrients VALUES(?,?,?,?)",
                             [(cursor.lastrowid,k,amount,status) for k,amount,status in values])
            if favorite_id: conn.execute("INSERT INTO meal_saved_food VALUES(?,?)",(cursor.lastrowid,favorite_id))
            deducted=deduct_matching_inventory(conn,session["user_id"],cursor.lastrowid,day,food_id,name,weight,data.get("deduct_inventory",True) is True,data.get("inventory_id"))
            changes=inventory_changes(conn,cursor.lastrowid)
        return jsonify(ok=True, consumption_id=cursor.lastrowid, inventory_deducted=deducted, inventory_changes=changes), 201
    except (ValueError,TypeError) as e:
        return jsonify(error=str(e) if str(e) else "入力を確認してください。"), 400
    except sqlite3.Error:
        app.logger.exception("Meal save failed")
        return jsonify(error="データの保存に失敗しました。"), 500

@app.route("/api/meals", methods=["GET"])
def meal_history():
    day = request.args.get("date", date.today().isoformat())
    try:
        day = date.fromisoformat(day).isoformat()
    except ValueError:
        return jsonify(error="日付が不正です。"), 400
    with closing(personal_conn()) as conn:
        records = [dict(r) for r in conn.execute("""SELECT h.consumption_id,h.food_name,h.food_id,h.consumed_weight,h.source,
            f.kind AS saved_kind,
            CASE WHEN f.kind='inventory' THEN h.consumed_weight ELSE
                COALESCE((SELECT SUM(quantity) FROM meal_inventory_usage u WHERE u.consumption_id=h.consumption_id),0)
            END AS inventory_deducted FROM consumption_history h LEFT JOIN meal_saved_food l ON l.consumption_id=h.consumption_id
            LEFT JOIN saved_foods f ON f.item_id=l.item_id
            WHERE h.user_id=? AND h.consumed_date=? ORDER BY h.consumption_id DESC""",(session["user_id"],day))]
        all_values = conn.execute("""SELECT n.* FROM consumption_nutrients n JOIN consumption_history h
            ON n.consumption_id=h.consumption_id WHERE h.user_id=? AND h.consumed_date=?""",
            (session["user_id"],day)).fetchall()
    by_id = {r["consumption_id"]:r for r in records}
    for r in records:
        r["nutrients"] = {}
    totals = {k: {"amount":None,"incomplete":False,"estimated":False} for k in MEAL_NUTRIENTS}
    for row in all_values:
        k = row["nutrient_key"]
        if k not in totals:
            continue
        v = {"amount":row["amount"],"status":row["status"]}
        by_id[row["consumption_id"]]["nutrients"][k] = v
        t=totals[k]
        if row["amount"] is not None:
            t["amount"] = (t["amount"] or 0) + row["amount"]
        else:
            t["incomplete"] = True
        if row["status"] in ("estimated","estimated_trace"):
            t["estimated"] = True
    return jsonify(records=records,totals=totals)

@app.route("/api/meals/<int:record_id>", methods=["DELETE"])
def delete_meal(record_id):
    if not valid_csrf():
        return jsonify(error="画面を再読み込みしてください。"), 400
    with closing(personal_conn()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        linked=conn.execute("""SELECT f.item_id,h.consumed_weight FROM meal_saved_food l
            JOIN consumption_history h ON h.consumption_id=l.consumption_id
            JOIN saved_foods f ON f.item_id=l.item_id
            WHERE h.consumption_id=? AND h.user_id=? AND f.user_id=? AND f.kind='inventory'""",
            (record_id,session["user_id"],session["user_id"])).fetchone()
        if linked:
            conn.execute("UPDATE saved_foods SET weight=weight+? WHERE item_id=?", (linked["consumed_weight"],linked["item_id"]))
        for row in conn.execute("""SELECT u.item_id,u.quantity FROM meal_inventory_usage u
            JOIN consumption_history h ON h.consumption_id=u.consumption_id JOIN saved_foods f ON f.item_id=u.item_id
            WHERE u.consumption_id=? AND h.user_id=? AND f.user_id=? AND f.kind='inventory'""",
            (record_id,session["user_id"],session["user_id"])).fetchall():
            conn.execute("UPDATE saved_foods SET weight=weight+? WHERE item_id=?",(row["quantity"],row["item_id"]))
        cursor=conn.execute("DELETE FROM consumption_history WHERE consumption_id=? AND user_id=?", (record_id,session["user_id"]))
        if cursor.rowcount == 0:
            return jsonify(error="記録が見つかりません。"),404
    return jsonify(ok=True)

# 在庫・お気に入り共通: 栄養素は100g当たりのスナップショットで保持。
def positive_weight(raw):
    value=float(raw)
    if not math.isfinite(value) or not 0 < value <= 1e8:
        raise ValueError("重量は0より大きい数値を入力してください。")
    return value

def saved_values(conn, item_id):
    return {r["nutrient_key"]:{"amount":r["amount"],"status":r["status"]}
            for r in conn.execute("SELECT * FROM saved_nutrients WHERE item_id=?", (item_id,))}

@app.route("/inventory")
@app.route("/inventory/add")
@app.route("/favorites")
def saved_page():
    kind="inventory" if request.path.startswith("/inventory") else "favorite"
    return render_template("saved_foods.html",kind=kind, show_form=request.path!="/inventory",show_list=request.path!="/inventory/add",groups=MEAL_GROUPS,today=date.today().isoformat())

@app.route("/api/saved-foods/<kind>", methods=["GET","POST"])
def saved_foods(kind):
    if kind not in ("inventory","favorite"):
        return jsonify(error="登録先が不正です。"),404
    uid=session["user_id"]
    if request.method=="GET":
        with closing(personal_conn()) as conn:
            items=[dict(r) for r in conn.execute("SELECT * FROM saved_foods WHERE user_id=? AND kind=? AND (kind='favorite' OR weight>0) ORDER BY item_id DESC",(uid,kind))]
            for item in items:
                item["nutrients"]=saved_values(conn,item["item_id"])
                item["ingredients"]=[dict(r) for r in conn.execute("SELECT food_name,weight FROM recipe_ingredients WHERE item_id=? ORDER BY position",(item["item_id"],))]
        return jsonify(items=items)
    if not valid_csrf():
        return jsonify(error="画面を再読み込みしてください。"),400
    data=request.get_json(silent=True)
    if not isinstance(data,dict):
        return jsonify(error="入力形式が不正です。"),400
    try:
        weight=positive_weight(data.get("weight"))
        day=date.fromisoformat(str(data.get("date",""))).isoformat()
        storage=data.get("storage") if kind=="inventory" else None
        if kind=="inventory" and storage not in ("冷蔵","冷凍","常温","その他"):
            raise ValueError("保存方法を選んでください。")
        expiry=date.fromisoformat(str(data["expiry"])).isoformat() if kind=="inventory" and data.get("expiry") else None
        if expiry and expiry<day: raise ValueError("消費期限は購入・保存日以降にしてください。")
        source=data.get("source")
        ingredients=[]
        with closing(personal_conn()) as conn, conn:
            if source=="database":
                food=food_details(str(data.get("food_id","")))
                if not food: raise ValueError("食品候補を選択してください。")
                name,food_id,values=food["food_name"],food["food_id"],food["nutrients"]
                if food.get("favorite_id"): food_id=None
            elif source=="favorite" and kind=="inventory":
                fav=conn.execute("SELECT * FROM saved_foods WHERE item_id=? AND user_id=? AND kind='favorite'",(data.get("favorite_id"),uid)).fetchone()
                if not fav: raise ValueError("お気に入りを選択してください。")
                name,food_id,values=fav["food_name"],fav["food_id"],saved_values(conn,fav["item_id"])
            elif source=="recipe" and kind=="favorite":
                name=str(data.get("food_name","")).strip()
                if not name or len(name)>300: raise ValueError("料理名を入力してください。")
                food_id=None
                ingredients,values=calculate_recipe(data.get("ingredients"),weight)
            elif source=="manual":
                name=str(data.get("food_name","")).strip()
                if not name or len(name)>300: raise ValueError("食品・料理名を入力してください（300文字まで）。")
                food_id=None
                entered=data.get("nutrients")
                if not isinstance(entered,dict): raise ValueError("栄養素の入力形式が不正です。")
                values={}
                for k in MEAL_NUTRIENTS:
                    raw=entered.get(k)
                    if raw in (None,""):
                        values[k]={"amount":None,"status":"unknown"}
                    else:
                        v=float(raw)
                        if not math.isfinite(v) or not 0<=v<=1e12: raise ValueError("栄養素は0以上の有限な数値を入力してください。")
                        values[k]={"amount":v*100/weight if data.get("basis")=="total" else v,"status":"known"}
            else: raise ValueError("入力方法を選んでください。")
            cursor=conn.execute("INSERT INTO saved_foods(user_id,kind,food_id,food_name,weight,stored_date,storage,expiry) VALUES(?,?,?,?,?,?,?,?)",
                (uid,kind,food_id,name,weight,day,storage,expiry))
            item_id=cursor.lastrowid
            conn.executemany("INSERT INTO saved_nutrients VALUES(?,?,?,?)",
                [(item_id,k,v["amount"],v["status"]) for k,v in values.items()])
            conn.executemany("INSERT INTO recipe_ingredients VALUES(?,?,?,?)",[(item_id,i,r["food_name"],r["weight"]) for i,r in enumerate(ingredients)])
        return jsonify(ok=True,item_id=item_id),201
    except (TypeError,ValueError,OverflowError) as e:
        return jsonify(error=str(e) or "入力を確認してください。"),400

@app.route("/api/saved-foods/<int:item_id>/consume", methods=["POST"])
def consume_saved_food(item_id):
    if not valid_csrf(): return jsonify(error="画面を再読み込みしてください。"),400
    data=request.get_json(silent=True)
    if not isinstance(data,dict): return jsonify(error="入力形式が不正です。"),400
    try:
        weight=positive_weight(data.get("weight"))
        day=date.fromisoformat(str(data.get("date",""))).isoformat()
        if day>date.today().isoformat():raise ValueError("未来の日付には摂取記録を登録できません。")
        uid=session["user_id"]
        with closing(personal_conn()) as conn, conn:
            # 残量確認と減算、履歴の作成を原子的に実行する。
            conn.execute("BEGIN IMMEDIATE")
            item=conn.execute("SELECT * FROM saved_foods WHERE item_id=? AND user_id=?",(item_id,uid)).fetchone()
            if not item: return jsonify(error="登録済みの食品が見つかりません。"),404
            if item["kind"]=="inventory":
                if day<item["stored_date"]:return jsonify(error="摂取日が購入・保存日より前です。"),400
                if weight>item["weight"]+1e-9: return jsonify(error="摂取量が在庫の残量を超えています。"),400
                weight=min(weight,item["weight"])
                if weight<=0: return jsonify(error="在庫がありません。"),400
                conn.execute("UPDATE saved_foods SET weight=CASE WHEN weight-?<=1e-9 THEN 0 ELSE weight-? END WHERE item_id=?",(weight,weight,item_id))
            values=saved_values(conn,item_id)
            cursor=conn.execute("""INSERT INTO consumption_history(user_id,consumed_date,food_id,food_name,consumed_weight,source)
                VALUES(?,?,?,?,?,?)""",(uid,day,item["food_id"],item["food_name"],weight,"database" if item["food_id"] else "manual"))
            record_id=cursor.lastrowid
            conn.executemany("INSERT INTO consumption_nutrients VALUES(?,?,?,?)",[
                (record_id,k,None if v["amount"] is None else v["amount"]*weight/100,v["status"]) for k,v in values.items()])
            conn.execute("INSERT INTO meal_saved_food VALUES(?,?)",(record_id,item_id))
            deducted=weight if item["kind"]=="inventory" else deduct_matching_inventory(conn,uid,record_id,day,item["food_id"],item["food_name"],weight,data.get("deduct_inventory",True) is True)
            changes=([dict(item_id=item_id,food_name=item["food_name"],deducted=weight,previous=item["weight"],remaining=conn.execute("SELECT weight FROM saved_foods WHERE item_id=?",(item_id,)).fetchone()[0])]
                     if item["kind"]=="inventory" else inventory_changes(conn,record_id))
        return jsonify(ok=True,consumption_id=record_id,inventory_deducted=deducted,inventory_changes=changes),201
    except (TypeError,ValueError,OverflowError) as e:
        return jsonify(error=str(e) or "入力を確認してください。"),400

def expiry_notices():
    today=date.today()
    with closing(personal_conn()) as conn:
        rows=conn.execute("SELECT food_name,weight,stored_date,expiry FROM saved_foods WHERE user_id=? AND kind='inventory' AND weight>0 AND expiry IS NOT NULL",(session["user_id"],)).fetchall()
    notices=[]
    for r in rows:
        try: start,end=date.fromisoformat(r["stored_date"]),date.fromisoformat(r["expiry"])
        except ValueError: continue
        left=(end-today).days; duration=(end-start).days
        progress=100*(today-start).days/duration if duration>0 else None
        if left<=2 or (progress is not None and progress>=90):
            notices.append(dict(name=r["food_name"],weight=r["weight"],expiry=r["expiry"],left=left,progress=progress))
    return sorted(notices,key=lambda x:x["left"])

def calculate_recipe(entries,final_weight):
    if not isinstance(entries,list) or not 1<=len(entries)<=100: raise ValueError("材料を1～100件登録してください。")
    ingredients=[]; parts=[]
    for entry in entries:
        if not isinstance(entry,dict):raise ValueError("材料の形式が不正です。")
        amount=positive_weight(entry.get("weight"))
        food=food_details(str(entry.get("food_id","")))
        if not food:raise ValueError("材料の食品候補を選択してください。")
        ingredients.append(dict(food_name=food["food_name"],weight=amount))
        parts.append((food["nutrients"],amount))
    result={}
    for key in MEAL_NUTRIENTS:
        vals=[(nutrients.get(key,{"amount":None,"status":"unknown"}),w) for nutrients,w in parts]
        # 不明は0にしない。微量しかない場合も数値化しない。
        if any(v["status"]=="unknown" for v,w in vals):
            result[key]=dict(amount=None,status="unknown")
        elif all(v["amount"] is None for v,w in vals):
            result[key]=dict(amount=None,status="estimated_trace")
        else:
            result[key]=dict(amount=sum(v["amount"]*w/100 for v,w in vals if v["amount"] is not None)*100/final_weight,status="estimated")
    return ingredients,result

@app.route("/api/recipe-preview",methods=["POST"])
def recipe_preview():
    if not valid_csrf():return jsonify(error="画面を再読み込みしてください。"),400
    try:
        data=request.get_json()
        ingredients,values=calculate_recipe(data.get("ingredients"),positive_weight(data.get("weight")))
        return jsonify(ingredients=ingredients,nutrients=values)
    except (ValueError,TypeError,AttributeError) as e:return jsonify(error=str(e)),400

@app.route("/settings",methods=["GET","POST"])
def settings():
    uid=session["user_id"]; error=""
    with closing(personal_conn()) as conn, conn:
        if request.method=="POST":
            if not valid_csrf():return "再読み込みしてください。",400
            try:
                sex=request.form.get("sex")
                age=int(request.form.get("age",""))
                height=positive_weight(request.form.get("height"))
                weight=positive_weight(request.form.get("weight"))
                activity=request.form.get("activity")
                menstruation=request.form.get("menstruation","unknown")
                if sex not in ("male","female") or not 18<=age<=120 or not 50<=height<=250 or not 15<=weight<=500 or activity not in ("low","normal","high") or menstruation not in ("yes","no","unknown"):
                    raise ValueError("年齢・身体情報・選択項目を確認してください。")
                conn.execute("""INSERT INTO user_profiles VALUES(?,?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET
                     sex=excluded.sex,age=excluded.age,height=excluded.height,weight=excluded.weight,activity=excluded.activity,menstruation=excluded.menstruation""",(uid,sex,age,height,weight,activity,menstruation))
                flash("設定を保存しました。")
                return redirect(url_for("settings"))
            except (ValueError,TypeError):error="入力内容を確認してください（18歳以上の成人向けです）。"
        r=conn.execute("SELECT * FROM user_profiles WHERE user_id=?",(uid,)).fetchone()
    return render_template("settings.html",profile=dict(r) if r else {},error=error)

@app.route("/nutrition")
def nutrition():
    today=date.today(); uid=session["user_id"]
    with closing(personal_conn()) as conn:
        pr=conn.execute("SELECT * FROM user_profiles WHERE user_id=?",(uid,)).fetchone()
        profile=dict(pr) if pr else None
        records=conn.execute("SELECT consumption_id,consumed_date FROM consumption_history WHERE user_id=? AND consumed_date BETWEEN ? AND ?",(uid,(today-timedelta(days=29)).isoformat(),today.isoformat())).fetchall()
        values=conn.execute("""SELECT h.consumption_id,n.nutrient_key,n.amount,n.status FROM consumption_history h
            JOIN consumption_nutrients n ON n.consumption_id=h.consumption_id WHERE h.user_id=? AND h.consumed_date BETWEEN ? AND ?""",(uid,(today-timedelta(days=29)).isoformat(),today.isoformat())).fetchall()
    vmap={(r["consumption_id"],r["nutrient_key"]):r for r in values}
    def summary(key,days):
        cutoff=(today-timedelta(days=days-1)).isoformat()
        recs=[r for r in records if r["consumed_date"]>=cutoff]
        count=len(set(r["consumed_date"] for r in recs))
        vals=[vmap.get((r["consumption_id"],key)) for r in recs]
        known=[v["amount"] for v in vals if v is not None and v["amount"] is not None]
        missing=any(v is None or v["amount"] is None for v in vals)
        return dict(value=sum(known)/count if known and count else None,days=count,missing=missing,estimated=any(v and v["status"]=="estimated" for v in vals))
    groups=[]
    for group,ns in MEAL_GROUPS.items():
        items=[]
        for key,c,label in ns:
            days=period(group,key); ref=reference(key,profile)
            short=summary(key,days); long=summary(key,30)
            status="比較対象なし"
            if ref:
                if long["value"] is None or long["missing"]:status="集計値不足・判定保留"
                elif long["days"]<30:
                    if ref["label"]=="目標量（未満）": status="参考：目標量未満" if long["value"]<ref["value"] else "参考：目標量以上"
                    else: status="参考：基準値より少ない" if long["value"]<ref["value"] else "参考：基準値以上"
                elif ref["label"]=="目標量（未満）":status="目標量未満" if long["value"]<ref["value"] else "目標量以上"
                elif long["value"]<ref["value"]:status="基準値より少ない（記録上）"
                else:status="基準値以上（記録上）"
            items.append(dict(label=label,days=days,short=short,long=long,ref=ref,status=status))
        groups.append((group,items))
    return render_template("nutrition.html",profile=profile,groups=groups,record_days=len(set(r["consumed_date"] for r in records)),today=today.isoformat())


if __name__ == "__main__":
    init_personal_db()
    app.run(host="127.0.0.1", port=5000)
