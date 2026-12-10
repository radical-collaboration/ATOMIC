import json,glob,sys
cid=sys.argv[1]; d=json.load(open(f"/home/merzky/atomic-t4/runs/{cid}.final.json"))
print(d["state"],d.get("reason"))
for w in d["workflows"]:
    print(w["id"],w["params"].get("step"),w["state"],[(s["name"],s["state"],s.get("resource"),round((s.get("finished_at") or 0)-(s.get("started_at") or 0),1)) for s in w["stages"]])
    for f in glob.glob(f"/home/merzky/atomic-t4/store/{cid}/{w['id']}/classify/gb.json"): print("  ",json.load(open(f))["summary"])
o=d.get("aucam") or d.get("outcome") or {}
print(json.dumps({k:o.get(k) for k in ("exit_reason","goal_reached","spent","elapsed_s","good","states","best")}))
