"""Grade a pack: python grader.py tasks.jsonl answers.jsonl
answers.jsonl lines: {"id": ..., "answer": <string the agent passed to submit>}
Scores come from the per-task expected answer and the comparison rule stored in tasks.jsonl
(exact JSON fields, numeric tolerance, or the bundled test cases for coding tasks)."""
import json, sys, subprocess, tempfile, os
def run_code(code, cases):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "billing.py"); open(p, "w").write(code)
        r = subprocess.run([sys.executable, "-I", "-c", RUNNER, p, json.dumps(cases)], capture_output=True, text=True, timeout=20, cwd=d)
    try: return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception: return {"error": r.stderr[-300:]}
RUNNER = """
import json, sys, importlib.util
spec = importlib.util.spec_from_file_location('billing', sys.argv[1]); m = importlib.util.module_from_spec(spec)
try: spec.loader.exec_module(m)
except Exception as e: print(json.dumps({'error': str(e)})); sys.exit(0)
out = []
for c in json.loads(sys.argv[2]):
    try: out.append(round(float(m.compute_total(c['subtotal'], c['region'], c['member'])), 2))
    except Exception as e: out.append(str(e))
print(json.dumps({'results': out}))
"""
def norm(v): return " ".join(str(v).lower().replace("team ", "").replace("the ", "").replace("€", "").split()).strip(" .")
def score(t, ans):
    g = t["grading"]
    if g["kind"] == "tests":
        r = run_code(str(ans), g["cases"])
        if "error" in r: return 0.0
        return sum(isinstance(x, float) and abs(x - e) < 1e-9 for x, e in zip(r["results"], g["expected"])) / len(g["expected"])
    if g["kind"] == "number":
        try: return float(abs(float(str(ans).replace(",", "").replace("$", "")) - g["expected"]) <= g.get("tol", 0))
        except ValueError: return 0.0
    if g["kind"] == "exact":
        return float(norm(ans) == norm(g["expected"]))
    try: a = json.loads(ans) if isinstance(ans, str) else ans
    except Exception: return 0.0
    exp = g["expected"]
    if g["kind"] == "json_groups":      # every key of a group must match
        return sum(all(norm((a.get(k) or {}).get(f, "")) == norm(v) for f, v in grp.items()) for k, grp in exp.items()) / len(exp)
    return sum(norm(a.get(k) if not isinstance(a.get(k), list) else " ".join(map(str, a.get(k)))) ==
               norm(v if not isinstance(v, list) else " ".join(map(str, v))) for k, v in exp.items()) / len(exp)
tasks = {t["id"]: t for t in map(json.loads, open(sys.argv[1]))}
got = {r["id"]: r["answer"] for r in map(json.loads, open(sys.argv[2]))}
s = [score(t, got.get(i, "")) for i, t in tasks.items()]
print(f"tasks {len(s)}  mean {100*sum(s)/len(s):.1f}%  fully correct {sum(x == 1 for x in s)}/{len(s)}")
