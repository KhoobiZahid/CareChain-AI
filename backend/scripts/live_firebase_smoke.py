import base64, json, time, httpx, sys
B = "http://127.0.0.1:8124"
def b64(d): return base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
def tok(uid, email, verified=True, aud="demo-carechain"):
    n = int(time.time())
    return b64({"alg":"none","typ":"JWT"})+"."+b64({"iss":f"https://securetoken.google.com/{aud}","aud":aud,"auth_time":n,"user_id":uid,"sub":uid,"iat":n,"exp":n+3600,"email":email,"email_verified":verified,"firebase":{"identities":{},"sign_in_provider":"password"}})+"."
H = lambda t: {"Authorization": "Bearer "+t}
ok = True
def check(c, m):
    global ok; ok &= bool(c); print(("ok:   " if c else "FAIL: ")+m)
c = httpx.Client(timeout=60)
cfg = c.get(B+"/auth/config").json()
check(cfg["firebase_enabled"] and cfg["firebase"]["project_id"]=="demo-carechain", "GET /auth/config advertises Firebase mode")
pt = tok("live-pat", "live.patient@example.org")
check(c.get(B+"/auth/me", headers=H(pt)).status_code == 403, "valid Firebase token without profile -> 403 profile_missing")
r = c.post(B+"/auth/firebase/register", headers=H(pt), json={"full_name":"Ayesha Khan","role":"patient","sex":"female"})
check(r.status_code == 201, "register patient profile via Firebase token")
code = r.json()["user"]["patient"]["patient_id"]
check(c.get(B+"/auth/me", headers=H(pt)).json()["role"] == "patient", "/auth/me with Firebase token")
check(c.get(B+"/auth/me", headers=H(tok("live-pat","live.patient@example.org",aud="evil-project"))).status_code == 401, "token for another Firebase project rejected")
with open("sample_docs/c02_cbc_report.pdf","rb") as f:
    r = c.post(B+"/documents", headers=H(pt), files={"file":("cbc.pdf", f, "application/pdf")})
check(r.status_code == 202, "upload accepted (202)")
did = r.json()["id"]
for _ in range(30):
    d = c.get(B+f"/documents/{did}", headers=H(pt)).json()
    if d["status"] != "processing": break
    time.sleep(1)
check(d["status"] == "needs_review" and sum(1 for x in d["fields"] if x["kind"]=="lab")==12, "OCR finished: 12 lab rows pending review")
c.post(B+f"/documents/{did}/confirm-high-confidence", headers=H(pt))
for x in c.get(B+f"/documents/{did}", headers=H(pt)).json()["fields"]:
    if x["review_status"]=="pending": c.patch(B+f"/fields/{x['id']}", headers=H(pt), json={"action":"accept"})
dr = tok("live-doc", "live.doctor@example.org")
did_u = c.post(B+"/auth/firebase/register", headers=H(dr), json={"full_name":"Dr Live","role":"provider"}).json()["user"]["id"]
adm = c.post(B+"/auth/login", json={"email":"admin@example.org","password":"AdminPass12345"}).json()["token"]
check(c.post(B+f"/admin/providers/{did_u}/verify", headers=H(adm)).status_code == 200, "admin (local JWT) verifies provider")
check(c.post(B+"/provider/access-requests", headers=H(dr), json={"patient_code":code}).status_code == 201, "doctor requests access")
check(c.get(B+f"/provider/patients/{code}/overview", headers=H(dr)).status_code == 403, "no access before patient approval")
pn = c.get(B+"/notifications", headers=H(pt)).json()
check(any(n["type"]=="access_requested" for n in pn["items"]) and pn["unread"] >= 2, "patient notified: access requested + document ready")
check(any(n["type"]=="provider_pending" for n in c.get(B+"/notifications", headers=H(adm)).json()["items"]), "admin notified: provider awaiting verification")
rid = c.get(B+"/access/requests", headers=H(pt)).json()[0]["id"]
check(c.post(B+f"/access/requests/{rid}/decision", headers=H(pt), json={"approve":True,"minutes":10}).status_code == 200, "patient approves")
check(c.get(B+f"/provider/patients/{code}/overview", headers=H(dr)).status_code == 200, "doctor reads records after approval")
dn = c.get(B+"/notifications", headers=H(dr)).json()
check({"provider_verified","access_approved"} <= {n["type"] for n in dn["items"]}, "doctor notified: verified + access approved")
check(c.post(B+"/notifications/read-all", headers=H(dr)).json()["unread"] == 0 and c.get(B+"/notifications/unread-count", headers=H(dr)).json()["unread"] == 0, "mark all read -> unread 0")
check(c.get(B+"/notifications/unread-count", headers=H(pt)).json()["unread"] >= 1, "notifications are per user (patient unread unaffected)")
ins = c.get(B+f"/provider/patients/{code}/documents/{did}/insights", headers=H(dr)).json()
hgb = next(t for t in ins["tests"] if t["extracted_fact"]["test"]=="Hemoglobin")
check(hgb["extracted_fact"]["result"]==8.5 and hgb["ai_generated"]["warning_signs_and_urgency"], "insights: Hb 8.5 LOW with treatment + warning signs")
check(c.get(B+f"/provider/patients/{code}/documents/{did}/insights", headers=H(pt)).status_code == 403, "patient cannot read insights")
v = c.get(B+"/admin/audit/verify", headers=H(adm)).json()
check(v["valid"] and v["entries"] > 10, f"audit chain valid ({v['entries']} entries)")
r = c.options(B+"/auth/config", headers={"Origin":"http://localhost:49321","Access-Control-Request-Method":"GET"})
check(r.headers.get("access-control-allow-origin")=="http://localhost:49321", "CORS allows Flutter-web dev origin")
print("ALL PASSED" if ok else "FAILURES"); sys.exit(0 if ok else 1)
