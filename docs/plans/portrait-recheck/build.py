"""Run from the repository root. Build only from the locked previous proposal."""

import hashlib
import json
from pathlib import Path

here = Path(__file__).resolve().parent
docs = here.parents[1]


def digest(b):
    return hashlib.sha256(b).hexdigest()


def read(name):
    return json.loads((here / name).read_bytes())


def save(name, value):
    (here / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


state = read("state.json")
delta = read("delta.json")
ledger = read("base-ledger.json")
base = (here / "base.md").read_bytes()
assert (docs / "hetaira-development-plan-expanded.md").read_bytes() == base
assert (
    digest(base)
    == delta["base_sha256"]
    == ledger["canonical_sha256"]
    == state["base_sha256"]
)
assert digest((here / "base-ledger.json").read_bytes()) == state["ledger_sha256"]
assert digest((here / "delta.json").read_bytes()) == state["delta_sha256"]
assert (
    ledger["requirements"]
    == json.loads((here.parent / "portrait-revision/target-ledger.json").read_bytes())[
        "requirements"
    ]
)
parts = (here / "appendix.md").read_text().split("## ")
assert not parts[0]
ids = {r["id"] for r in ledger["requirements"]}
candidate = base
checkpoints = {}
for item, section in zip(delta["changes"], parts[1:], strict=True):
    title, content = section.strip().split("\n", 1)
    assert item["operation"] == "ADD"
    assert item["allowed_sections"] == [["Hetaira development plan", title]]
    assert all(content.count(s) == 1 for s in item["required_literals"])
    assert set(item["depends_on"]) <= ids
    (key,) = item["requirement_ids"]
    assert key not in ids
    ids.add(key)
    ledger["requirements"].append(
        {
            "id": key,
            "status": item["status"],
            "section": item["allowed_sections"][0],
            "depends_on": item["depends_on"],
            "anchors": [content.strip()],
            "normative_payload": {
                "text": content.strip(),
                "ordered_blocks": content.strip().split("\n\n"),
                "role": item["reason"],
            },
        }
    )
    candidate += ("## " + section).encode()
    checkpoints[item["feedback_id"]] = digest(candidate)
ledger["candidate_sha256"] = digest(candidate)
assert candidate == base + (here / "appendix.md").read_bytes()
assert all(
    anchor.encode() in candidate
    for r in ledger["requirements"]
    for anchor in r["anchors"]
)
output = docs / "hetaira-development-plan-reviewed.md"
assert not output.exists() or digest(output.read_bytes()) in (
    state.get("candidate_sha256"),
    digest(candidate),
)
output.write_bytes(candidate)
save("target-ledger.json", ledger)
save(
    "state.json",
    dict(
        state,
        phase="PATCHING",
        checkpoints=checkpoints,
        completed_feedback_ids=list(checkpoints),
        candidate_sha256=digest(candidate),
        target_ledger_sha256=digest((here / "target-ledger.json").read_bytes()),
    ),
)
