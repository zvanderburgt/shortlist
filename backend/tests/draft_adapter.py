"""Expand legacy scripted replies into the production writer and reviewer formats."""

import json

import httpx


def writer_reply(data):
    if "lines" not in data or "duty_map" in data:
        return data
    lines = [
        dict(line, assertions=[dict(text=line["text"], source_ids=line["source_ids"])])
        if "assertions" not in line
        else line
        for line in data["lines"]
    ]
    return dict(data, lines=lines, duty_map=[])


def review_reply(data):
    """Resolve fixture citations from the actual request, including generated claim IDs."""

    def reply(request):
        user = json.loads(request.content)["messages"][1]["content"]

        def field(tag):
            return json.loads(user.split(f"<{tag}>")[1].split(f"</{tag}>")[0])

        changes = field("changes")
        facts = field("facts")
        decisions = []
        for decision in data["decisions"]:
            index = decision["index"]
            if "assertions" in decision or not 0 <= index < len(changes):
                decisions.append(decision)
                continue
            line = changes[index]
            assertion = dict(
                text=line["text"],
                source_ids=line["source_ids"],
                excerpts=[facts[k] for k in line["source_ids"]],
                verdict=decision["verdict"],
                reason="Scripted comparison with the cited original.",
            )
            decisions.append(dict(decision, assertions=[assertion]))
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(dict(data, decisions=decisions))}}],
                "usage": {"prompt_tokens": 600, "completion_tokens": 250},
            },
        )

    return reply
