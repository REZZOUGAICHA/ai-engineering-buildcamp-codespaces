import sys

import dotenv
dotenv.load_dotenv()

# Windows terminals default to cp1252, which can't print some characters
# the model uses (e.g. narrow spaces), so print as UTF-8 instead
sys.stdout.reconfigure(encoding='utf-8')

from doc_agent import DocumentationAgentConfig, create_agent, run_agent
from tools import create_documentation_tools_cached


async def run_agent_question():
    user_prompt = "LLM as a judge"
    print(f"Running agent with question: {user_prompt}...")

    tools = create_documentation_tools_cached()
    agent_config = DocumentationAgentConfig()

    agent = create_agent(agent_config, tools)

    result = await run_agent(agent, user_prompt)
    print(result.output)


if __name__ == "__main__":
    import asyncio
    asyncio.run(run_agent_question())
