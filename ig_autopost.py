import os, io, json, time, sys
import requests
from PIL import Image
from google.oauth2 import service_account
from google.auth.transport.requests import AuthorizedSession

G = "https://graph.facebook.com/v21.0"
SLOT = os.environ["SLOT"]                     # morning / noon / evening
FOLDER = os.environ["FOLDER_ID"]
CAPTION = os.environ.get("CAPTION", "")
N = max(1, min(10, int(os.environ.get("IMAGES_PER_POST", "3"))))
PAGE_ID = os.environ["PAGE_ID"]
USER_TOKEN = os.environ["PAGE_TOKEN"]         # 長效使用者 Token
STATE = "posted_ig.json"


def api(method, path, **kw):
    r = requests.request(method, f"{G}/{path}", timeout=180, **kw)
    d = r.json()
    if r.status_code >= 400 or "error" in d:
        sys.exit(f"API 錯誤 {path}: {d}")
    return d


# 1. 用使用者 Token 換 Page Token，並找出綁定的 IG 帳號
info = api("GET", PAGE_ID, params={
    "fields": "access_token,instagram_business_account",
    "access_token": USER_TOKEN})
PAGE_TOKEN = info["access_token"]
if "instagram_business_account" not in info:
    sys.exit("這個粉專沒有綁定 IG 商業/創作者帳號")
IG_ID = info["instagram_business_account"]["id"]

# 2. 列出該時段資料夾的圖片
creds = service_account.Credentials.from_service_account_info(
    json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"]),
    scopes=["https://www.googleapis.com/auth/drive.readonly"])
drive = AuthorizedSession(creds)
r = drive.get("https://www.googleapis.com/drive/v3/files", params={
    "q": f"'{FOLDER}' in parents and mimeType contains 'image/' and trashed=false",
    "fields": "files(id,name)", "orderBy": "name", "pageSize": 1000})
if not r.ok:
    sys.exit(f"Drive 錯誤: {r.text}")
files = r.json().get("files", [])
if not files:
    sys.exit(f"資料夾 {SLOT} 沒有圖片")

# 3. 挑出還沒發過的；全發完就從頭輪播
state = json.load(open(STATE)) if os.path.exists(STATE) else {}
done = state.get(SLOT, [])
pending = [f for f in files if f["id"] not in done]
if not pending:
    done, pending = [], files
batch = pending[:N]
print(f"[{SLOT}] 本次發 {len(batch)} 張：", [f["name"] for f in batch])


# 4. 下載 → 轉 JPEG → 暫存到 FB（未發布）取得公開網址（IG 只吃網址）
def public_url(f):
    raw = drive.get(f"https://www.googleapis.com/drive/v3/files/{f['id']}",
                    params={"alt": "media"}).content
    buf = io.BytesIO()
    Image.open(io.BytesIO(raw)).convert("RGB").save(buf, "JPEG", quality=92)
    up = api("POST", f"{PAGE_ID}/photos",
             data={"published": "false", "access_token": PAGE_TOKEN},
             files={"source": ("img.jpg", buf.getvalue(), "image/jpeg")})
    im = api("GET", up["id"], params={"fields": "images",
                                      "access_token": PAGE_TOKEN})
    return im["images"][0]["source"]


def wait_ready(cid):
    for _ in range(30):
        s = api("GET", cid, params={"fields": "status_code",
                                    "access_token": PAGE_TOKEN})
        if s["status_code"] == "FINISHED":
            return
        if s["status_code"] in ("ERROR", "EXPIRED"):
            sys.exit(f"媒體容器失敗: {s}")
        time.sleep(4)
    sys.exit("等待媒體處理逾時")


urls = [public_url(f) for f in batch]

# 5. 建立貼文（1 張＝單圖，多張＝輪播）
if len(urls) == 1:
    c = api("POST", f"{IG_ID}/media", data={
        "image_url": urls[0], "caption": CAPTION,
        "access_token": PAGE_TOKEN})["id"]
else:
    kids = []
    for u in urls:
        k = api("POST", f"{IG_ID}/media", data={
            "image_url": u, "is_carousel_item": "true",
            "access_token": PAGE_TOKEN})["id"]
        wait_ready(k)
        kids.append(k)
    c = api("POST", f"{IG_ID}/media", data={
        "media_type": "CAROUSEL", "children": ",".join(kids),
        "caption": CAPTION, "access_token": PAGE_TOKEN})["id"]
wait_ready(c)
pub = api("POST", f"{IG_ID}/media_publish", data={
    "creation_id": c, "access_token": PAGE_TOKEN})
print("發文成功：", pub)

# 6. 記錄已發過的圖
state[SLOT] = done + [f["id"] for f in batch]
json.dump(state, open(STATE, "w"), ensure_ascii=False, indent=1)
