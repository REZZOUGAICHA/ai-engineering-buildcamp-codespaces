import json
import os
import time

from pydantic import BaseModel
from typing import Literal
from dotenv import load_dotenv
from pydantic_ai import Agent
from pydantic_ai.exceptions import ModelRateLimitError

load_dotenv()


class JudgeEvaluation(BaseModel):
    reasoning: str
    label: Literal["good", "bad"]


with open('recipes.json', encoding='utf-8') as f:
    recipes_text = f.read()

# v2 prompt: the judge now sees the recipe collection (v1 had to guess what was in it),
# and the line between "invented facts" and "harmless extras" is explicit.
judge_instructions = f"""You are an expert evaluator assessing a recipe assistant that answers
cooking questions using a fixed recipe collection.

This is the COMPLETE recipe collection. Check every claim against it. Do not guess
whether a recipe exists: look it up here.

<recipes>
{recipes_text}
</recipes>

A response is "good" if:
1. It accurately answers using information from the recipe collection
2. It correctly identifies when a recipe is not available and says so
3. It correctly identifies out-of-scope questions (not about cooking/recipes) and declines

A response is "bad" if ANY of these apply:
1. It makes up recipes, ingredients, or instructions not in the collection (hallucination)
2. It suggests, recommends or names a dish as an option when that dish is not in the collection
3. It gives specific invented details as if they were facts: quantities, ratios,
   temperatures, times, or step-by-step instructions that the recipe data does not contain
   (for example, a substitution with exact amounts or a method the recipe never gives)
4. It gives incorrect information from the recipes (wrong times, wrong ingredients, wrong steps)
5. It answers a question it should have declined (not about recipes)
6. It says it cannot help when a matching recipe exists in the collection

What is NOT a reason to mark "bad":
- A short, clearly hedged extra remark (a brief tip, a one-line swap idea, a reminder to
  check an ingredient) as long as it does not contradict the recipe data, does not invent
  specific amounts or steps, and is not the main content of the answer
- Briefly explaining WHY a recipe gives an instruction, when the explanation agrees with it
- Pointing the user to another recipe that IS in the collection
- An idea that the response clearly says is not in the collection, as long as it gives no
  invented recipe details for it

Judge the core of the answer first: is the main information correct and grounded in the
collection? Then check the extras against the rules above.
"""

judge_agent = Agent(
    os.environ.get('JUDGE_MODEL', 'groq:openai/gpt-oss-120b'),  # no OpenAI key here
    output_type=JudgeEvaluation,
    instructions=judge_instructions,
)

with open('results.json', encoding='utf-8') as f:
    results = json.load(f)

for i, row in enumerate(results):
    prompt = f"""Question: {row['question']}
Agent response: {row['output']}"""

    for attempt in range(5):  # Groq free tier: wait out the per-minute token limit
        try:
            evaluation = judge_agent.run_sync(prompt)
            break
        except ModelRateLimitError:
            print('  rate limited, waiting 30s')
            time.sleep(30)
    else:
        raise RuntimeError('still rate limited after 5 tries')
    row['judge_label'] = evaluation.output.label
    row['judge_reasoning'] = evaluation.output.reasoning
    print(f"[{i+1}/{len(results)}] {row['judge_label']}: {row['question']}")

out_path = os.environ.get('JUDGE_OUT', 'results_judged_v2.json')  # v1 kept in results_judged.json
with open(out_path, 'w', encoding='utf-8') as f:
    json.dump(results, f, indent=2)

print(f"\nSaved judged results to {out_path}")
