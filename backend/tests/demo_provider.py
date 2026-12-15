"""Loopback smoke-test fixture. Only use with the documented synthetic inputs."""

import json

from fastapi import FastAPI

app = FastAPI()


@app.get("/v1/models")
async def models():
    return {
        "data": [
            {
                "id": mid,
                "pricing": {"input_per_1m": 0, "output_per_1m": 0},
                "capabilities": {"reasoning": {"supported": True, "effort": ["low", "high"]}},
            }
            for mid in ("synthetic-fast", "synthetic-deep")
        ]
    }


@app.post("/v1/chat/completions")
async def complete(body: dict):
    task = body["response_format"]["json_schema"]["name"]
    text = body["messages"][-1]["content"]
    assert "alex@example.test" not in text and "Alex Maple" not in text
    claim = {
        "category": "project",
        "employer_or_context": "Lake Labs",
        "claim_text": "Built Python APIs serving 1,500 users.",
    }
    if task == "Probe":
        result = {"ok": True}
    elif task == "ExtractedClaimsPayload":
        result = {"claims": [claim]}
    elif task == "ExtractedJob":
        result = {
            "required_skills": ["Python"],
            "preferred_skills": ["Rust"],
            "role_family": "Backend Developer",
            "location": "Toronto, ON",
            "seniority": "intermediate",
            "work_mode": "hybrid",
            "canada_eligible": True,
        }
    else:
        assert task == "TailoringPlan"
        source = json.loads(text.split("<verified_claims>")[1].split("</verified_claims>")[0])[0]
        result = {
            "bullet_suggestions": [
                {
                    "source_claim_ids": [source["id"]],
                    "employer_or_context": source["employer_or_context"],
                    "proposed_text": bullet,
                }
                for bullet in (
                    "Built Python APIs for 1.5k users.",
                    "Built Rust APIs for 9000 users.",
                )
            ],
            "gap_flags": ["No verified Rust experience."],
        }
    return {
        "choices": [{"message": {"content": json.dumps(result)}}],
        "usage": {"prompt_tokens": 400, "completion_tokens": 150},
    }
