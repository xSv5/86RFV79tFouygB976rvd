import os
import hashlib
import datetime
import secrets
import requests
import json
from flask import Flask, render_template, request, jsonify, Response, stream_with_context
from werkzeug.utils import secure_filename

app = Flask(__name__)

# Configuration
DISCORD_BOT_TOKEN = "MTE5MDA2NzQ1OTg4NjE3MDI4Mg.GzcgyN.F4_mdIrljgflyynrgmSmphzdtCI6u0iPI42ePE"
DISCORD_CHANNEL_ID = "1485047020053074022"
UPLOAD_FOLDER = 'temp_uploads'
DB_FILE = 'database.json'

os.makedirs(UPLOAD_FOLDER, exist_ok=True)

def save_to_db(file_id, discord_url, filename, expiry_type, encrypted):
    data = {}
    if os.path.exists(DB_FILE):
        with open(DB_FILE, 'r') as f:
            try: data = json.load(f)
            except: data = {}
    
    data[file_id] = {
        "url": discord_url,
        "filename": filename,
        "timestamp": datetime.datetime.now().isoformat(),
        "expiry": expiry_type,
        "encrypted": encrypted == "true",
        "views": 0
    }
    
    with open(DB_FILE, 'w') as f:
        json.dump(data, f)

def get_from_db(file_id):
    if not os.path.exists(DB_FILE): return None
    with open(DB_FILE, 'r') as f:
        try:
            data = json.load(f)
            return data.get(file_id)
        except: return None

def delete_from_db(file_id):
    if os.path.exists(DB_FILE):
        with open(DB_FILE, 'r') as f:
            data = json.load(f)
        if file_id in data:
            del data[file_id]
            with open(DB_FILE, 'w') as f:
                json.dump(data, f)

def update_views(file_id):
    if os.path.exists(DB_FILE):
        with open(DB_FILE, 'r') as f:
            data = json.load(f)
        if file_id in data:
            data[file_id]["views"] = data[file_id].get("views", 0) + 1
            with open(DB_FILE, 'w') as f:
                json.dump(data, f)

app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
app.config['MAX_CONTENT_LENGTH'] = 30 * 1024 * 1024

sessions = {}

def create_session():
    rand_str = hashlib.sha256(str(datetime.datetime.now().timestamp()).encode()).hexdigest()
    sessions[rand_str] = datetime.datetime.now()
    return rand_str

def check_session(session_id):
    if session_id not in sessions: return False
    return (datetime.datetime.now() - sessions[session_id]) < datetime.timedelta(minutes=10)

def upload_to_discord(file_path, filename):
    url = f"https://discord.com/api/v10/channels/{DISCORD_CHANNEL_ID}/messages"
    headers = {"Authorization": f"Bot {DISCORD_BOT_TOKEN}"}
    try:
        with open(file_path, "rb") as f:
            files = {"file": (filename, f)}
            response = requests.post(url, headers=headers, files=files, timeout=30)
        print(f"[Discord] Status Code: {response.status_code}")
        print(f"[Discord] Response: {response.text}")
        if response.status_code == 200:
            attachment = response.json().get('attachments')
            if attachment and len(attachment) > 0:
                print(f"[Discord] File uploaded successfully: {attachment[0]['url']}")
                return attachment[0]['url']
            else:
                print("[Discord] No attachment URL returned.")
        else:
            print("[Discord] Upload failed.")
    except Exception as e:
        print(f"[Discord Error]: {e}")
    return None


@app.route("/api/confirm-decrypt/<file_id>", methods=["POST"])
def confirm_decrypt(file_id):
    file_data = get_from_db(file_id)
    if not file_data: return "File not found.", 404

    if file_data.get('expiry') == 'once':
        delete_from_db(file_id)
        return jsonify({"status": "success", "message": "File deleted after decryption"})

    return jsonify({"status": "success", "message": "Decryption confirmed"})

@app.route("/")
def home():
    return render_template("index.html")

@app.route("/v1/userSession", methods=["POST"])
def user_session():
    return jsonify({"session": create_session()})

@app.route("/upload", methods=["POST"])
def upload():
    session_val = request.form.get("session")
    expiry = request.form.get("expiry", "forever")
    encrypted = request.form.get("encrypted", "false")
    
    print(f"[Upload] Session received: {session_val}")
    if not session_val or not check_session(session_val):
        print("[Upload] Invalid session")
        return jsonify({"status": "error", "message": "Invalid session"}), 401

    if 'file' not in request.files:
        print("[Upload] No file part in request")
        return jsonify({"status": "error", "message": "No file"}), 400

    file = request.files['file']
    if file.filename == "":
        print("[Upload] Empty filename")
        return jsonify({"status": "error", "message": "Empty filename"}), 400

    random_id = secrets.token_hex(32)
    original_filename = secure_filename(file.filename)
    temp_path = os.path.join(app.config['UPLOAD_FOLDER'], f"{random_id}_{original_filename}")
    file.save(temp_path)
    print(f"[Upload] Saved temporary file: {temp_path}")

    discord_url = upload_to_discord(temp_path, original_filename)
    if discord_url:
        print(f"[Upload] Discord URL: {discord_url}")
    else:
        print("[Upload] Discord upload failed")

    os.remove(temp_path)
    print(f"[Upload] Temporary file removed: {temp_path}")

    if discord_url:
        save_to_db(random_id, discord_url, original_filename, expiry, encrypted)
        print(f"[Upload] Saved to DB with ID: {random_id}")
        return jsonify({"status": "success", "id": random_id, "view_url": f"/f/{random_id}"})

    print("[Upload] Upload failed completely")
    return jsonify({"status": "error", "message": "Upload failed"}), 500

@app.route("/f/<file_id>")
def view_page(file_id):
    file_data = get_from_db(file_id)
    if not file_data: return "File not found.", 404
    
    # Return a specialized viewer template
    return render_template("view.html", file_id=file_id, encrypted=file_data.get('encrypted', False))

@app.route("/api/raw/<file_id>")
def get_raw_data(file_id):
    file_data = get_from_db(file_id)
    if not file_data: return "File not found.", 404

    discord_url = file_data.get('url')
    expiry = file_data.get('expiry', 'forever')
    created_at = datetime.datetime.fromisoformat(file_data.get('timestamp'))

    now = datetime.datetime.now()
    if expiry in ['hour', 'day', 'week'] and (
        (expiry == 'hour' and now > created_at + datetime.timedelta(hours=1)) or
        (expiry == 'day' and now > created_at + datetime.timedelta(days=1)) or
        (expiry == 'week' and now > created_at + datetime.timedelta(weeks=1))
    ):
        delete_from_db(file_id)
        return "Link expired.", 410

    try:
        req = requests.get(discord_url, stream=True, timeout=30)
        headers = {
            'Content-Type': req.headers.get('Content-Type', 'application/octet-stream'),
            'Access-Control-Allow-Origin': '*'
        }
        return Response(stream_with_context(req.iter_content(chunk_size=4096)), headers=headers)
    except Exception as e:
        return f"Error: {e}", 500

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
