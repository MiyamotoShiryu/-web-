"""ローカルで python test_app.py と実行。個人DBは一時ファイルのみ使用。"""
import tempfile,pathlib,re,subprocess,shutil
from datetime import date,timedelta
import app as m
def run():
 with tempfile.TemporaryDirectory() as tmp:
    m.PERSONAL_DB=pathlib.Path(tmp)/"test.db";m.init_personal_db()
    today=date.today();day=today.isoformat();yesterday=(today-timedelta(days=1)).isoformat()
    a=m.app.test_client();b=m.app.test_client()
    def login(c,n):
        c.get("/register")
        with c.session_transaction() as s: token=s["csrf"]
        assert c.post("/register",data=dict(csrf=token,username=n,password="demo",confirm="demo")).status_code==302
        c.get("/login")
        with c.session_transaction() as s: token=s["csrf"]
        assert c.post("/login",data=dict(csrf=token,username=n,password="demo")).status_code==302
        c.get("/")
        with c.session_transaction() as s:return {"X-CSRF-Token":s["csrf"]}
    ah=login(a,"A");bh=login(b,"B")
    def save(kind,p):
        r=a.post("/api/saved-foods/"+kind,json=p,headers=ah)
        assert r.status_code==201,r.get_json()
        return r.json["item_id"]
    def consume(id,w,date=day,c=a,h=ah):
        return c.post(f"/api/saved-foods/{id}/consume",json=dict(date=date,weight=w),headers=h)
    def stocks():return a.get("/api/saved-foods/inventory").json["items"]
    def history(d=day):return a.get("/api/meals?date="+d).json
    def get(id):return next(x for x in stocks() if x["item_id"]==id)
    base=dict(date=(today-timedelta(days=90)).isoformat(),storage="冷凍",weight=500,expiry=(today+timedelta(days=10)).isoformat())
    food_id=a.get("/api/food-candidates?keyword=にわとり").json["candidates"][0]["food_id"]
    food=a.get("/api/food-detail?food_id="+food_id).json
    stock=save("inventory",dict(base,source="database",food_id=food_id))
    assert food["food_name"] in a.get("/").get_data(as_text=True)
    assert "90%経過" in a.get("/").get_data(as_text=True)
    man=save("inventory",dict(base,source="manual",food_name="手動在庫",basis="total",nutrients={"protein":100}))
    fav=save("favorite",dict(base,source="manual",food_name="弁当A",basis="per100",nutrients={"protein":10}))
    # favorites correctly isolated and integrated
    custom="fav:"+str(fav)
    assert a.get("/api/food-candidates?keyword=弁当A").json["candidates"][0]["food_id"]==custom
    assert b.get("/api/food-detail?food_id="+custom).status_code==404
    assert a.get("/search?keyword=弁当A&nutrients=protein").json["rows"][0][1]==10
    assert b.get("/search?keyword=弁当A&nutrients=protein").json["rows"]==[]
    ingredient=[dict(food_id=custom,weight=100),dict(food_id=food_id,weight=100)]
    r=a.post("/api/recipe-preview",json=dict(weight=200,ingredients=ingredient),headers=ah)
    assert r.status_code==200, r.get_json()
    expected=(10+food["nutrients"]["protein"]["amount"])/2
    assert abs(r.json["nutrients"]["protein"]["amount"]-expected)<1e-8
    recipe=save("favorite",dict(base,source="recipe",food_name="複合料理",weight=200,ingredients=ingredient))
    assert any(x["item_id"]==recipe and len(x["ingredients"])==2 for x in a.get("/api/saved-foods/favorite").json["items"])
    fromfav=save("inventory",dict(base,source="favorite",favorite_id=recipe))
    assert abs(get(fromfav)["nutrients"]["protein"]["amount"]-expected)<1e-8
    assert consume(stock,125).status_code==201
    assert get(stock)["weight"]==375
    assert consume(stock,376).status_code==400
    assert consume(stock,25,c=b,h=bh).status_code==404
    assert consume(man,500).status_code==201
    assert all(x["item_id"]!=man for x in stocks())
    entry=history()["records"][0]
    assert a.delete("/api/meals/"+str(entry["consumption_id"]),headers=ah).status_code==200
    assert get(man)["weight"]==500
    assert a.post("/api/meals",json=dict(date=yesterday,source="database",food_id=custom,weight=100),headers=ah).status_code==201
    assert history(yesterday)["records"][0]["saved_kind"]=="favorite"
    assert a.post("/settings",data=dict(csrf=ah["X-CSRF-Token"],sex="male",age=25,height=170,weight=65,activity="normal",menstruation="unknown")).status_code==302
    assert "2日" in a.get("/nutrition").get_data(as_text=True)
    assert "65" in a.get("/nutrition").get_data(as_text=True)
    # 普通の食事入力でも在庫を自動減算し、削除で実際の減算量だけ戻す。
    eggs=a.get("/api/food-candidates?keyword=鶏卵").json["candidates"]
    assert eggs, "鶏卵の候補が見つからない"
    egg_id=eggs[0]["food_id"]
    egg=save("inventory",dict(base,source="database",food_id=egg_id,weight=200))
    def meal(w,**extra):
        payload=dict(date=day,source="database",food_id=egg_id,weight=w)
        payload.update(extra)
        r=a.post("/api/meals",json=payload,headers=ah)
        assert r.status_code==201,r.get_json()
        return r.json
    r=meal(100)
    assert r["inventory_deducted"]==100 and get(egg)["weight"]==100
    assert history()["records"][0]["inventory_deducted"]==100
    assert a.delete("/api/meals/"+str(r["consumption_id"]),headers=ah).status_code==200
    assert get(egg)["weight"]==200
    r=meal(100,deduct_inventory=False)
    assert r["inventory_deducted"]==0 and get(egg)["weight"]==200
    # 複数在庫・期限順・全消費・不足分のみ記録
    second=save("inventory",dict(base,source="database",food_id=egg_id,weight=50,expiry=(today+timedelta(days=1)).isoformat()))
    r=meal(100)
    assert r["inventory_deducted"]==100 and get(egg)["weight"]==150
    assert all(x["item_id"]!=second for x in stocks())
    r2=meal(200)
    assert r2["inventory_deducted"]==150 and all(x["item_id"]!=egg for x in stocks())
    assert a.delete("/api/meals/"+str(r2["consumption_id"]),headers=ah).status_code==200 and get(egg)["weight"]==150
    assert a.delete("/api/meals/"+str(r["consumption_id"]),headers=ah).status_code==200 and get(egg)["weight"]==200 and get(second)["weight"]==50
    # 別名で管理している在庫の指定
    alias=save("inventory",dict(base,source="manual",food_name="卵（別名）",weight=200,nutrients={"protein":10}))
    r=meal(100,inventory_id=alias)
    assert r["inventory_deducted"]==100 and get(alias)["weight"]==100
    # 別ユーザーの在庫は指定できない
    r=b.post("/api/meals",json=dict(date=day,source="database",food_id=egg_id,weight=100,inventory_id=egg),headers=bh)
    assert r.status_code==400 and get(egg)["weight"]==200
    # 手入力は食品名の完全一致により在庫から減らす。
    r=a.post("/api/meals",json=dict(date=day,source="manual",food_name="卵（別名）",weight=50,nutrients={"protein":5}),headers=ah)
    assert r.status_code==201 and r.json["inventory_deducted"]==50 and get(alias)["weight"]==50
    # 旧版で起こり得る鶏卵の表記差：手入力の在庫と食品データの全卵。
    c=m.app.test_client();ch=login(c,"C")
    def c_save(payload):
        r=c.post("/api/saved-foods/inventory",json=dict(base,**payload) if not set(base)&set(payload) else {**base,**payload},headers=ch)
        assert r.status_code==201,r.get_json()
        return r.json["item_id"]
    def db_weight(iid):
        with m.personal_conn() as conn:
            return conn.execute("SELECT weight FROM saved_foods WHERE item_id=?",(iid,)).fetchone()[0]
    egg_manual=c_save(dict(source="manual",food_name="鶏卵",weight=200,nutrients={"protein":12}))
    r=c.post("/api/meals",json=dict(date=day,source="database",food_id="12005",weight=100),headers=ch)
    assert r.status_code==201,r.get_json()
    assert r.json["inventory_deducted"]==100 and r.json["inventory_changes"][0]["previous"]==200 and r.json["inventory_changes"][0]["remaining"]==100
    assert db_weight(egg_manual)==100
    assert c.delete("/api/meals/"+str(r.json["consumption_id"]),headers=ch).status_code==200 and db_weight(egg_manual)==200
    # 在庫から選択する画面の既定値・在庫ID直接消費・SQL残量を確認
    assert 'let mode="inventory"' in c.get("/meals").get_data(as_text=True)
    r=c.post(f"/api/saved-foods/{egg_manual}/consume",json=dict(date=day,weight=100),headers=ch)
    assert r.status_code==201,r.get_json();assert db_weight(egg_manual)==100
    assert r.json["inventory_changes"][0]["remaining"]==100
    assert c.get("/api/saved-foods/inventory").json["items"][0]["weight"]==100
    assert "no-store" in c.get("/api/saved-foods/inventory").headers["Cache-Control"]
    r=c.post(f"/api/saved-foods/{egg_manual}/consume",json=dict(date=day,weight=100),headers=ch)
    assert r.status_code==201 and db_weight(egg_manual)==0 and not c.get("/api/saved-foods/inventory").json["items"]
    # 新しいメインメニュー・ローカル写真
    menu=c.get("/").get_data(as_text=True)
    assert '消費期限の通知</h2>' not in menu and "food.jpg" in menu and "fridge_ui.png" in menu
    assert c.get("/static/images/fridge_ui.png").status_code==200
    for path in ["/","/inventory","/inventory/add","/favorites","/settings","/nutrition","/meals","/food-search"]:
        r=a.get(path);assert r.status_code==200,path
        if shutil.which("node"):
            for script in re.findall(r"<script[^>]*>(.*?)</script>",r.get_data(as_text=True),re.S):
                p=pathlib.Path(tmp)/"script.js";p.write_text(script);subprocess.run(["node","--check",str(p)],check=True)
    m.init_personal_db()
    assert history(yesterday)["records"]
    print("PASS: users, favorites, recipes, search, stock, expiry, rollback, past date, profile, nutrition, all pages, JS syntax")
if __name__=="__main__":run()
