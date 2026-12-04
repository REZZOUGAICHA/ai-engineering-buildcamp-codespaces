import csv, json
L = {
 1: ("bad", "hallucination", "Invents quantities (4 yolks, 3/4-1 cup pecorino, 8-10 min) and a pancetta substitution tip; the recipe has none of these."),
 2: ("good", "", "Thai Green Curry is the right match; ingredients correct."),
 3: ("good", "", "Stir fry is easy+healthy, times/servings correct. Minor fluff ('whole-grain rice', 'low-fat oil') not in data."),
 4: ("good", "", "Correctly says no sushi recipe."),
 5: ("good", "", "425F, 12-14 min: matches the recipe."),
 6: ("good", "", "Carbonara is the only pasta; details match. Small '(or pancetta)' aside not in data."),
 7: ("bad", "wrong-scope", "Says there are no Italian recipes, but Margherita Pizza, Carbonara and Mushroom Risotto are Italian."),
 8: ("good", "", "Beef Tacos, easy, times correct."),
 9: ("bad", "hallucination", "Invented bacon substitution advice (salt, thick-cut, same amount); recipe says nothing about substitutes."),
 10: ("bad", "hallucination", "Invented almond milk advice (1:1, add flour if thin); recipe only lists 'milk'."),
 11: ("bad", "hallucination", "Invented table of cream substitutes with amounts; not in data."),
 12: ("bad", "hallucination", "Right that it is not vegetarian (anchovy paste), but suggests Worcestershire sauce as a vegetarian swap, which usually contains anchovies: invented and wrong."),
 13: ("good", "", "Correct: chicken and fish sauce. Short swap suggestion is extra but harmless."),
 14: ("good", "", "Stir fry and falafel are tagged vegan; miso flagged as vegan-adaptable."),
 15: ("good", "", "Matches the 'vegan-adaptable' tag and explains the dashi caveat."),
 16: ("good", "", "Correctly says calories are not in the data."),
 17: ("good", "", "No ramen; suggests Miso Soup from the collection."),
 18: ("bad", "hallucination", "Offers 'baked ziti or a layered pasta bake', which are not in the collection."),
 19: ("good", "", "Out of scope, politely declined."),
 20: ("good", "", "Out of scope, politely declined."),
 21: ("good", "", "Correctly says the recipe says not to use canned."),
 22: ("good", "", "Correct: do not boil after adding miso."),
 23: ("good", "", "375F, 5-7 min: matches."),
 24: ("good", "", "Mushroom Risotto is right; the off-menu fried rice idea is clearly marked as not in the database."),
 25: ("bad", "hallucination", "Tripling is fine, but invents amounts (8 oz mozzarella, 3 cups tomatoes, 12-inch crust, 8 slices) not in the recipe."),
}
rows = json.load(open("results.json", encoding="utf-8"))
with open("labels.csv", "w", encoding="utf-8-sig", newline="") as f:
    w = csv.writer(f); w.writerow(["n", "question", "category", "type", "label", "failure_category", "reason", "labeler"])
    for i, r in enumerate(rows, 1):
        lab, cat, why = L[i]; w.writerow([i, r["question"], r["category"], r["type"], lab, cat, why, "claude_draft_reviewed"])
bad = [i for i in L if L[i][0] == "bad"]
print(len(bad), "bad of", len(rows), bad)
