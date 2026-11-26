#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path
import requests
from google.oauth2 import service_account
from google.auth.transport.requests import AuthorizedSession

GRAPH = "https://graph.facebook.com/v21.0"
STATE = Path(__file__).resolve().parent / "posted.json"
WARN_DAYS = 14
env = os.environ

def graph(method, path, **kw):
    r = requests.request(method, f"{GRAPH}/{path}", timeout=120, **kw)
    data = r.json()
    if r.status_code >= 400 or "error" in data:
        sys.exit(f"Graph API 錯誤: {data}")
    return data

def drive():
    info = json.loads(env["GOOGLE_SERVICE_ACCOUNT_JSON"])
    creds = service_account.Credentials.from_service_account_info(
        info, scopes=["https://www.googleapis.com/auth/drive.readonly"])
    return AuthorizedSession(creds)

def list_images(s):
    files, token = [], None
    while True:
        params = {
            "q": f"'{env['GDRIVE_FOLDER_ID']}' in parents and mimeType contains 'image/' and trashed=false",
            "fields": "nextPageToken,files(id,name,mimeType,createdTime)",
            "orderBy": "createdTime", "pageSize": 100}
        if token:
            params["pageToken"] = token
        r = s.get("https://www.googleapis.com/drive/v3/files", params=params).json()
        if "error" in r:
            sys.exit(f"Drive 錯誤: {r}")
        files += r["files"]
        token = r.get("nextPageToken")
        if not token:
            return files

def pick(files, n):
    state = json.loads(STATE.read_text()) if STATE.exists() else {"posted": []}
    fresh = [f for f in files if f["id"] not in state["posted"]]
    if len(fresh) < n:
        print("沒有足夠新圖，開始新一輪輪播")
        state["posted"], fresh = [], files
    return fresh[:n], state

def token_days_left():
    d = graph("GET", "debug_token", params={
        "input_token": env["PAGE_TOKEN"],
        "access_token": f"{env['APP_ID']}|{env['APP_SECRET']}"})["data"]
    if not d.get("is_valid"):
        sys.exit("Page Token 已失效，請重新取得")
    exp = d.get("expires_at") or d.get("data_access_expires_at") or 0
    return (exp - time.time()) / 86400 if exp else None

def main():
    s = drive()
    files = list_images(s)
    if not files:
        sys.exit("Drive 資料夾沒有圖片")
    picks, state = pick(files, int(env.get("IMAGES_PER_POST", "1")))

    media = []
    for f in picks:
        img = s.get(f"https://www.googleapis.com/drive/v3/files/{f['id']}?alt=media")
        img.raise_for_status()
        res = graph("POST", f"{env['PAGE_ID']}/photos",
                    data={"published": "false", "access_token": env["PAGE_TOKEN"]},
                    files={"source": (f["name"], img.content, f["mimeType"])})
        media.append({"media_fbid": res["id"]})

    post = graph("POST", f"{env['PAGE_ID']}/feed", data={
        "message": env.get("CAPTION", ""),
        "attached_media": json.dumps(media),
        "access_token": env["PAGE_TOKEN"]})
    state["posted"] += [f["id"] for f in picks]
    STATE.write_text(json.dumps(state, indent=1))
    print(f"已發文 {post['id']}，圖片: {[f['name'] for f in picks]}")

    left = token_days_left()
    if left is not None:
        print(f"Token 剩餘 {left:.1f} 天")
        if left <= WARN_DAYS:
            sys.exit(f"Token 只剩 {left:.0f} 天，請重新取得 Page Token 並更新 GitHub Secret")

if __name__ == "__main__":
    main()
