import json, pathlib, re
raw = pathlib.Path("artifacts/round2/reuse_retrieval.raw.jsonl")
log = pathlib.Path("artifacts/round2/reuse_retrieval.jsonl")
def fix(text):
    text = re.sub(r":\s*True", ": true", text)
    text = re.sub(r":\s*False", ": false", text)
    text = re.sub(r":\s*None", ": null", text)
    return text
rows, bad = [], 0
for line in raw.read_text().splitlines():
    if not line.strip():
        continue
    try:
        rows.append(json.loads(fix(line)))
    except ValueError:
        bad += 1
log.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
rr = [r for r in rows if r.get("retrieval") == "reuse" and r.get("task_id") == "RT1b"]
w = [r for r in rr if r.get("with_spec")]
n = [r for r in rr if r.get("with_spec") is False]
out = {"task": "RT1b (target_box_b -> zone_2)",
       "runs_with_spec": len(w), "success_with_spec": sum(1 for r in w if r.get("independent_success") is True),
       "runs_without_spec": len(n), "success_without_spec": sum(1 for r in n if r.get("independent_success") is True),
       "unparsed_lines": bad,
       "note": ("promoted T3-v1 spec carries only budget keys (max_calls/wall_s), so the with/without "
                "difference cannot come from a behavioural repair; this measures reuse plus run-to-run robustness")}
out["advantage"] = out["success_with_spec"] > out["success_without_spec"]
out["verdict"] = "REUSE_ADVANTAGE_OBSERVED" if out["advantage"] else "EVOLUTION_ADVANTAGE_NOT_DEMONSTRATED"
json.dump(out, open("artifacts/round2/P4/reuse_comparison.json", "w"), indent=2, sort_keys=True)
print(json.dumps(out, indent=2, sort_keys=True))
