#!/usr/bin/env python3
import requests
import json
import csv
import os
import time
import base64
import mimetypes

from vault.secrets import zimbra_url, zimbra_username, zimbra_token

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

    resp = session.post(url, json=payload, verify=True)  # verify=False if self-signed cert
    #resp.raise_for_status()
    data = resp.json()
    print (data)

    token = data["Body"]["AuthResponse"]["authToken"][0]["_content"]
    print(f"Authenticated! Token: {token[:30]}...")
    return token

# --------------------------------------------------
# Step 2: Send one email with attachment
# --------------------------------------------------
def send_email(to_email, subject, body_text, attachment_path, auth_token):
    if not os.path.isfile(attachment_path):
        print(f"  File not found: {attachment_path}")
        return False

    filename = os.path.basename(attachment_path)

    # Guess correct MIME type (with proper fallback)
    mime_type, _ = mimetypes.guess_type(attachment_path)
    if mime_type is None:
        mime_type = 'application/octet-stream'

    # Supported simple mapping (you can extend this)
    if filename.lower().endswith('.pdf'):
        mime_type = 'application/pdf'
    elif filename.lower().endswith('.txt'):
        mime_type = 'text/plain'

    with open(attachment_path, "rb") as f:
        file_content_b64 = base64.b64encode(f.read()).decode('utf-8')

    m = {
        "e": [
            {"a": to_email, "t": "t"},
            {"a": USERNAME, "t": "f", "p": "Me"}
        ],
        "su": {"_content": subject},
        "mp": [
            {
                "ct": "multipart/mixed",
                "mp": [
                    {
                        "ct": "text/plain; charset=utf-8",
                        "content": {"_content": body_text}
                    },
                    {
                        "ct": mime_type,
                        "filename": filename,
                        "disposition": "attachment",
                        "encoding": "base64",
                        "name": filename,
                        "content": {"_content": file_content_b64},
                        "s": os.path.getsize(attachment_path),
                        "cd": "attachment"
                    }
                ]
            }
        ]
    }

    payload = {
        "Header": {
            "context": {
                "_jsns": "urn:zimbra",
                "authToken": {"_content": auth_token},
                "userAgent": {"name": "python-script", "version": "1.0"}
            }
        },
        "Body": {
            "SendMsgRequest": {
                "_jsns": "urn:zimbraMail",
                "m": m
            }
        }
    }

    resp = session.post(f"{ZIMBRA_HOST}/service/soap", json=payload)
    try:
        resp.raise_for_status()
        print(f"  Sent to {to_email} — {filename}")
        return True
    except requests.exceptions.HTTPError as e:
        print(f"  FAILED {to_email}: {resp.status_code} {resp.text[:200]}")
        return False

def main():
    auth_token = TOKEN #zimbra_auth()
    #return
    with open(CSV_FILE, newline='', encoding='utf-8') as f:
        rows = list(csv.DictReader(f))

    print(f"\nStarting batch: {len(rows)} emails\n")

    for i, row in enumerate(rows, 1):
        email   = row['email'].strip()
        file    = row['filename'].strip()
        subject = row.get('subject', 'Document joint').strip() or 'Document joint'
        body    = "Bonjour,\n\nVeuillez trouver ci-joint le document demandé.\n\nCordialement."

        file=os.path.join('vault', file)
        print(f"[{i}/{len(rows)}] → {email}")
        send_email(email, subject, body, file, auth_token)
        time.sleep(DELAY)

    print("\nAll done!")

if __name__ == "__main__":
    main()
