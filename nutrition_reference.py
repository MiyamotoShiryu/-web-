"""日本人の食事摂取基準（2025年版）成人の参考値。
厚労省告示第199号（令6厚労告339改正）別表2,5～34・参考1。
https://www.mhlw.go.jp/web/t_doc?dataId=78ab4652&dataType=0&pageNo=1
各値は18–29,30–49,50–64,65–74,75歳以上の順。医療判断には使わない。
"""
# key: (指標, 男性, 女性)
REF = {
'protein':('推奨量',[65,65,65,60,60],[50]*5),
'fiber':('目標量（以上）',[20,22,22,21,20],[18,18,18,18,17]),
'vitamin_a':('推奨量',[850,900,900,850,800],[650,700,700,700,650]),
'vitamin_d':('目安量',[9]*5,[9]*5),
'vitamin_e':('目安量',[6.5,6.5,6.5,7.5,7],[5,6,6,7,6]),
'vitamin_k':('目安量',[150]*5,[150]*5),
'vitamin_b1':('推奨量',[1.1,1.2,1.1,1,1],[.8,.9,.8,.8,.7]),
'vitamin_b2':('推奨量',[1.6,1.7,1.6,1.4,1.4],[1.2,1.2,1.2,1.1,1.1]),
'niacin_eq':('推奨量',[15,16,15,14,13],[11,12,11,11,10]),
'vitamin_b6':('推奨量',[1.5,1.5,1.5,1.4,1.4],[1.2]*5),
'vitamin_b12':('目安量',[4]*5,[4]*5),
'folate':('推奨量',[240]*5,[240]*5),
'pantothenic':('目安量',[6]*5,[5]*5),
'biotin':('目安量',[50]*5,[50]*5),
'vitamin_c':('推奨量',[100]*5,[100]*5),
'potassium':('目標量（以上）',[3000]*5,[2600]*5),
'calcium':('推奨量',[800,750,750,750,750],[650,650,650,650,600]),
'magnesium':('推奨量',[340,380,370,350,330],[280,290,290,280,270]),
'phosphorus':('目安量',[1000]*5,[800]*5),
'iron':('推奨量',[7,7.5,7,7,6.5],[6,6,6,6,5.5]),
'zinc':('推奨量',[9,9.5,9.5,9,9],[7.5,8,8,7.5,7]),
'copper':('推奨量',[.8,.9,.9,.8,.8],[.7]*5),
'manganese':('目安量',[3.5]*5,[3]*5),
'iodine':('推奨量',[140]*5,[140]*5),
'selenium':('推奨量',[30,35,30,30,30],[25]*5),
'chromium':('目安量',[10]*5,[10]*5),
'molybdenum':('推奨量',[30,30,30,30,25],[25]*5),
'salt':('目標量（未満）',[7.5]*5,[6.5]*5),
}
def age_index(age):
    return next((i for i,upper in enumerate([29,49,64,74]) if age<=upper),4)
def reference(key,profile):
    if not profile or key not in REF:return None
    i=age_index(profile['age']); label,m,f=REF[key]
    if key=='iron' and profile['sex']=='female':
        menstruation=profile['menstruation']
        if menstruation=='unknown':return None
        if menstruation=='yes':
            if i>=3:return None
            return dict(label=label,value=[10,10.5,10.5][i])
    return dict(label=label,value=(m if profile['sex']=='male' else f)[i])
def period(group,key):
    if key in ('energy_kcal','energy_kj','protein','fat','carbohydrate'):return 1
    if group=='脂溶性ビタミン':return 30
    return 7
