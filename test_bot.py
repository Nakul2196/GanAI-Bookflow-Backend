import asyncio
from services.gemini_service import generate_agent_response, set_request_context

async def run_scenario(name, messages, phone="1234567890"):
    output = []
    output.append(f"=== Scenario: {name} ===")
    
    history = []
    set_request_context(phone, "TestUser")
    
    for user_msg in messages:
        output.append(f"USER: {user_msg}")
        print(f"USER: {user_msg}")
        
        try:
            response = await generate_agent_response(user_msg, history=history)
        except Exception as e:
            response = f"[ERROR] {str(e)}"
            
        output.append(f"BOT: {response}")
        print(f"BOT: {response}")
        
        history.append({"role": "user", "content": user_msg})
        history.append({"role": "model", "content": response}) # History format expects "model"
        
    output.append("\n")
    return "\n".join(output)

async def main():
    scenarios = [
        (
            "1. The 'Fast-Path' Power User", 
            ["Hi, I want a Glow Drip tomorrow at 2 PM, my name is Sarah.", "yes"]
        ),
        (
            "2. Mid-Booking Interruption", 
            ["Hi, book me for a Hydration Boost tomorrow.", "Wait, do you have parking?", "2 PM"]
        ),
        (
            "3. Medical Escalation", 
            ["I want the immunity drip. I am currently doing chemo btw."]
        )
    ]
    
    results = []
    for i, (name, msgs) in enumerate(scenarios):
        # Use a different test phone for each scenario to avoid overlapping state
        res = await run_scenario(name, msgs, phone=f"9715000000{i}")
        results.append(res)
        
    with open("bot_test_results.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(results))
        
    print("Done. Saved to bot_test_results.txt")

if __name__ == "__main__":
    asyncio.run(main())
