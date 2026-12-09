"""A stand-in for the Groq client (same call shape), used to test the Groq path without a key or internet."""

import json
from types import SimpleNamespace as NS


class FakeGroq:
    def __init__(self):
        self.calls = []
        self.chat = NS(completions=NS(create=self.create))

    def create(self, model, messages, temperature=0, response_format=None):
        user = messages[-1]["content"]
        self.calls.append((model, user[:200]))
        if user.startswith("Question:"):  # understand
            out = {
                "action": "resize",
                "type": "shield can",
                "target": None,
                "scale": 0.6,
                "new_size": None,
                "near": None,
                "side": None,
                "count": 1,
            }
            comps = json.loads(user.split("Components on the board: ", 1)[1].split("\n", 1)[0])
            out["target"] = max(comps, key=lambda c: c["size_mm"][0] * c["size_mm"][1])["id"]
        else:  # reason: echo back numbers it was given
            facts = json.loads(user.split("Facts:\n", 1)[1].split("\n\nReturn JSON", 1)[0])
            cr = facts["calculated_result"]
            out = {
                "answer": "possible with changes",
                "recommendation": "Shrinking frees space but the module runs hotter; add a heatsink.",
                "best_option": None,
                "reasoning": [f"calculated verdict: {cr['verdict']}"] + cr["reasons"][:2],
                "risks": ["above the warning temperature"],
                "fixes": ["heatsink on the shield can", "keep 2 mm ring free"],
                "agrees_with_calculation": True,
                "disagreement": None,
            }
        return NS(choices=[NS(message=NS(content=json.dumps(out)))])
