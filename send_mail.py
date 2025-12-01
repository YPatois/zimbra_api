#!/usr/bin/env python3
import re
import uuid
import requests
import json
import csv
import os
import time
import base64
import mimetypes
from pathlib import Path

from vault.secrets import zimbra_url, zimbra_username, zimbra_token, corrections_path, mail_subject, mail_body

# ====================== CONFIG ======================
ZIMBRA_HOST = zimbra_url
USERNAME    = zimbra_username
TOKEN       = zimbra_token
CSV_FILE    = "vault/recipients.csv"
DELAY       = 1.5
# ====================================================

session = requests.Session()
session.headers.update({
    "Content-Type": "application/json",
    "User-Agent": "python-zimbra-batch/1.0"
})

# --------------------------------------------------
# Step 1: Authenticate and get auth token
# --------------------------------------------------
def zimbra_auth():
    token=TOKEN
    session.cookies.set("ZM_AUTH_TOKEN", token)
    return token

    url = f"{ZIMBRA_HOST}/service/soap"
    payload = {
        "Header": {
            "context": {
                "_jsns": "urn:zimbra",
                "userAgent": {"name": "python-script", "version": "1.0"}
            }
        },
        "Body": {
            "AuthRequest": {
                "_jsns": "urn:zimbraAccount",
                "account": {"_content": USERNAME, "by": "name"},
                "password": PASSWORD
            }
        }
    }
    r = session.post(f"{ZIMBRA_HOST}/service/soap", json=payload)
    r.raise_for_status()
    token = r.json()["Body"]["AuthResponse"]["authToken"][0]["_content"]
    
    # Set the auth cookie for upload (CRITICAL for multi-node setups)
    session.cookies.set("ZM_AUTH_TOKEN", token)
    
    print(f"Authenticated as {USERNAME} (token set in cookie)")
    return token

def student_pdf_file(stid):
    padid=f"{stid:04d}"
    folder = Path(corrections_path)
    pdf_file = next(folder.glob(f"{padid}*.pdf"), None)

    if pdf_file:
        return pdf_file.as_posix()
    else:
        print(f"  ❌ PDF file not found for {stid}")
        return None

def upload_attachment(filepath, token):
    if not os.path.isfile(filepath):
        print(f"  ❌ File not found: {filepath}")
        return None

    filename = os.path.basename(filepath)
    mime_type, _ = mimetypes.guess_type(filepath)
    if mime_type is None:
        ext = os.path.splitext(filename)[1].lower()
        mime_map = {
            '.pdf': 'application/pdf',
            '.txt': 'text/plain; charset=utf-8',
            '.csv': 'text/csv',
            '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
            '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        }
        mime_type = mime_map.get(ext, 'application/octet-stream')

    # Generate unique client token (requestId)
    request_id = str(uuid.uuid4()).replace('-', '')[:8]  # Short unique ID

    # Upload URL with fmt=raw for plain-text response (e.g., "200,null,0:abc123")
    upload_url = f"{ZIMBRA_HOST}/service/upload?fmt=raw"

    # Multipart form data
    data = {'requestId': request_id}  # Client token
    files = {'the_attachment': (filename, open(filepath, 'rb'), mime_type)}  # File param name from docs

    # Required headers for Zimbra
    headers = {
        'Content-Disposition': f'attachment; filename="{filename}"'
    }

    r = session.post(upload_url, data=data, files=files, headers=headers)
    
    if r.status_code != 200:
        print(f"  ❌ Upload failed for {filename}: {r.status_code} - {r.text[:200]}")
        return None

    # Parse response
    response_text = r.text.strip()
    print(f"  Raw response: {response_text}")

    # Expected raw format: "200,request_id,AID" or "200,null,AID"
    parts = [p.strip() for p in response_text.split(',')]
    if len(parts) >= 3 and parts[0] == '200':
        aid = parts[-1]  # Last part is AID (e.g., "0:abc123def456")
        print(f"  ✅ Uploaded {filename} ({mime_type}) → AID: {aid}")
        return aid.strip("'")

    # Fallback: If not raw/simple, parse HTML/JS (your case)
    print(f"  Parsing HTML fallback...")
    match = re.search(r"_uploadManager\.loaded\((\d+),'([^']*)',\[(\{.*?\})\]\)", response_text, re.DOTALL)
    if match:
        status, client_token, json_str = match.groups()
        if status == '200':
            # Parse the JSON array for aid
            uploads = json.loads('[' + json_str + ']')
            aid = uploads[0]['aid']
            print(f"  ✅ Uploaded {filename} ({mime_type}) → AID: {aid} (from HTML)")
            return aid.strip("'")

    print(f"  ❌ Failed to extract AID from: {response_text[:300]}")
    return None

def send_email(to_email, subject, body, aid, token):
    # Your existing SendMsgRequest, but with "attach" reference (no mp for file)
    soap_url = f"{ZIMBRA_HOST}/service/soap"
    m = {
        "e": [
            {"a": to_email, "t": "t"},  # Recipient
            {"a": USERNAME, "t": "f", "p": "Automated Sender"}  # Sender
        ],
        "su": {"_content": subject},
        "mp": [  # Body only
            {
                "ct": "text/plain; charset=utf-8",
                "content": {"_content": body}
            }
        ],
        "attach": [  # Reference the upload AID
            {"aid": aid}
        ]
    }

    payload = {
        "Header": {
            "context": {
                "_jsns": "urn:zimbra",
                "authToken": {"_content": token}
            }
        },
        "Body": {
            "SendMsgRequest": {
                "_jsns": "urn:zimbraMail",
                "m": m
            }
        }
    }

    r = session.post(f"{ZIMBRA_HOST}/service/soap", json=payload)
    if r.status_code == 200:
        print(f"  ✅ Sent to {to_email} with attachment")
        return True
    else:
        print(f"  ❌ Send failed for {to_email}: {r.status_code} - {r.text[:300]}")
        return False

def main():
    auth_token = zimbra_auth()
    
    #return
    with open(CSV_FILE, newline='', encoding='utf-8') as f:
        rows = list(csv.DictReader(f))

    print(f"\nStarting batch: {len(rows)} emails\n")
    success_count = 0
    for i, row in enumerate(rows, 1):
        email   = row['email'].strip()
        stid    = int(row['id'].strip())
        subject = mail_subject
        rq      = row['rmq'].strip()
        body    = mail_body.format(rq)

        filepath=student_pdf_file(stid)
        if not filepath:
            print(f"  Skipping {email} due to file not found")
            continue

        print(f"[{i}/{len(rows)}] Processing {email} → {os.path.basename(filepath)}")

        # Step 1: Upload

        aid = upload_attachment(filepath, auth_token)
        if not aid:
            print(f"  Skipping {email} due to upload error")
            continue

        # Step 2: Send
        if send_email(email, subject, body, aid, auth_token):
            success_count += 1

        time.sleep(DELAY)  # Rate limit
    
    print("\nAll done!")

if __name__ == "__main__":
    main()
