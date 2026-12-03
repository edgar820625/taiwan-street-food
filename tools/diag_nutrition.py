"""營養診斷：列出 TFDA 的分析項名稱，以及指定料理每份食譜的逐項營養計算。

  python tools/diag_nutrition.py D461 D112 > data/diag/nutrition.md
"""
import csv
import sys
from collections import Counter

from tsfe import analysis, config, db, nutrition

ids = sys.argv[1:] or ["D461"]
print("# 營養診斷\n")
tf = config.NUTRI_DIR / "tfda.csv"
if tf.exists():
    with open(tf, encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    print("## TFDA 欄位\n\n" + "、".join(rows[0].keys()) + "\n")
    items = Counter(r.get("分析項", "") for r in rows)
    print("## TFDA 分析項（前 60）\n\n" + "、".join(f"{k}×{v}" for k, v in items.most_common(60)) + "\n")
    sample = [r for r in rows if (r.get("樣品名稱") or "") in ("米粉", "豬油", "芋頭", "白米", "米酒")]
    print("## 樣品抽查\n\n| 樣品 | 分析項 | 單位 | 每100克 |\n|---|---|---|---|")
    for r in sample:
        if any(w in r.get("分析項", "") for w in ("熱量", "蛋白", "脂肪", "碳水")):
            print(f"| {r.get('樣品名稱')} | {r.get('分析項')} | {r.get('含量單位')} | {r.get('每100克含量')} |")
con = db.connect()
table = nutrition.per100g(con)
print(f"\n## 營養表\n\n已對應食材 {len(table)} 種\n")
for did in ids:
    d = con.execute("SELECT name FROM dish WHERE id=?", (did,)).fetchone()
    print(f"\n## {did} {d['name'] if d else ''}\n")
    for r in con.execute("SELECT id, title, servings, url FROM recipe WHERE dish_id=?", (did,)):
        methods = [x[0] for x in con.execute("SELECT method FROM recipe_method WHERE recipe_id=?", (r["id"],))]
        print(f"\n### {r['title']}（{r['servings']} 人份，做法 {'、'.join(methods)}）{r['url']}\n")
        print("| 原文 | 標準名 | 克 | kcal/100g | P | F | C | 貢獻 kcal |\n|---|---|---|---|---|---|---|---|")
        tot = [0.0] * 4
        for x in con.execute("SELECT raw, name, grams FROM recipe_ingredient WHERE recipe_id=?", (r["id"],)):
            t = table.get(x["name"])
            if t and x["grams"]:
                c = [x["grams"] * (t[k] or 0) / 100 for k in ("kcal", "protein", "fat", "carb")]
                tot = [a + b for a, b in zip(tot, c)]
            print(f"| {x['raw']} | {x['name'] or '—'} | {x['grams'] or '—'} | " + (" | ".join(str(t[k]) for k in ("kcal", "protein", "fat", "carb")) if t else "— | — | — | —") + f" | {round(c[0]) if t and x['grams'] else '—'} |")
        print(f"\n合計：{round(tot[0])} kcal、P {round(tot[1], 1)}、F {round(tot[2], 1)}、C {round(tot[3], 1)}；4P+9F+4C = {round(4 * tot[1] + 9 * tot[2] + 4 * tot[3])}")
