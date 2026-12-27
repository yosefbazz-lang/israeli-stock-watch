#!/usr/bin/env python3
"""Yemot Hamashiach helper: free tzintuk + voice alert extension.

Token: read from the YEMOT_TOKEN environment variable
(system_number:password). Never commit the token to a repository,
never pass it as a command argument, and never print it.
"""
import argparse
import json
import os
import sys
import urllib.parse
import urllib.request
import uuid

BASE = "https://www.call2all.co.il/ym/api"


def token():
    value = os.environ.get("YEMOT_TOKEN", "")
    if not value:
        raise SystemExit("YEMOT_TOKEN is not set")
    return value


def with_token(url):
    sep = "&" if "?" in url else "?"
    return url + sep + urllib.parse.urlencode({"token": token()})


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise RuntimeError("redirect refused, verify the endpoint")


def call(command, params):
    url = with_token(f"{BASE}/{command}?" + urllib.parse.urlencode(params))
    request = urllib.request.Request(url)
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=30) as resp:
        body = resp.read().decode("utf-8", errors="replace")
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        return {"raw": body[:2000]}


def download_text(path):
    """Download one text file in full (call() truncates raw bodies)."""
    url = with_token(f"{BASE}/DownloadFile?" + urllib.parse.urlencode({"path": path}))
    request = urllib.request.Request(url)
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="replace")


def check_approval(since_date, since_time):
    """Latest phone-approval entries from the folder enter/exit log.

    Extension 1 is a menu: 1/1 means the caller pressed 1 (approve),
    1/2 means pressed 2 (reject). Returns only folder, date and time;
    caller numbers in the log are never printed or returned.
    """
    import datetime

    month = since_date[:7] if since_date else datetime.date.today().strftime("%Y-%m")
    text = download_text(f"ivr2:/Log/LogFolderEnterExit-{month}.ymgr")
    entries = []
    for line in text.splitlines():
        fields = {}
        for part in line.split("%"):
            if "#" in part:
                key, value = part.split("#", 1)
                fields[key] = value
        folder = fields.get("Folder", "")
        if folder not in ("1/1", "1/2", "1/3", "1/4"):
            continue
        date = fields.get("EnterDate", "")  # DD/MM/YYYY
        time = fields.get("EnterTime", "")
        iso_date = ""
        if len(date) == 10:
            iso_date = f"{date[6:]}-{date[3:5]}-{date[0:2]}"
        if since_date and (iso_date, time) < (since_date, since_time or "00:00:00"):
            continue
        entries.append({
            "folder": folder,
            "action": {"1/1": "key_1", "1/2": "key_2", "1/3": "key_3", "1/4": "key_4"}[folder],
            "date": iso_date,
            "time": time,
        })
    return {"entries": entries, "latest": entries[-1] if entries else None}


def upload_audio(local_path, remote_path):
    """Upload one audio file with UploadFile, converted to telephony WAV."""
    with open(local_path, "rb") as fh:
        data = fh.read()
    boundary = uuid.uuid4().hex
    fields = {
        "path": remote_path,
        "convertAudio": "1",
        "autoNumbering": "0",
        "tts": "0",
    }
    body = b""
    for name, value in fields.items():
        body += f"--{boundary}\r\n".encode()
        body += f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode()
        body += f"{value}\r\n".encode()
    filename = os.path.basename(local_path)
    body += f"--{boundary}\r\n".encode()
    body += (
        f'Content-Disposition: form-data; name="qqfile"; filename="{filename}"\r\n'
    ).encode()
    body += b"Content-Type: application/octet-stream\r\n\r\n"
    body += data + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    url = with_token(f"{BASE}/UploadFile")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=60) as resp:
        text = resp.read().decode("utf-8", errors="replace")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"raw": text[:2000]}


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("dir")
    p.add_argument("path", nargs="?", default="ivr2:/")

    p = sub.add_parser("download")
    p.add_argument("path")

    p = sub.add_parser("upload-text")
    p.add_argument("what")
    p.add_argument("contents")

    p = sub.add_parser("tzintuk")
    p.add_argument("list_name", nargs="?", default="1")

    p = sub.add_parser("alert")
    p.add_argument("text")
    p.add_argument("--no-tzintuk", action="store_true")

    p = sub.add_parser("delete")
    p.add_argument("what")

    p = sub.add_parser("upload-audio")
    p.add_argument("local_path")
    p.add_argument("remote_path")

    p = sub.add_parser("alert-audio")
    p.add_argument("local_path")
    p.add_argument("--no-tzintuk", action="store_true")

    p = sub.add_parser("check-approval")
    p.add_argument("--since-date", default=None, help="YYYY-MM-DD")
    p.add_argument("--since-time", default=None, help="HH:MM:SS")

    args = parser.parse_args()

    if args.cmd == "dir":
        result = call("GetIVR2Dir", {"path": args.path})
    elif args.cmd == "download":
        result = call("DownloadFile", {"path": args.path})
    elif args.cmd == "upload-text":
        result = call("UploadTextFile", {"what": args.what, "contents": args.contents})
    elif args.cmd == "tzintuk":
        result = call("RunTzintuk", {
            "phones": f"tzl:{args.list_name}",
        })
    elif args.cmd == "delete":
        result = call("FileAction", {"action": "delete", "what": args.what})
    elif args.cmd == "alert":
        result = {"delete_wav": call("FileAction", {
            "action": "delete",
            "what": "ivr2:/1/M1000.wav",
        })}
        result["upload"] = call("UploadTextFile", {
            "what": "ivr2:/1/M1000.tts",
            "contents": args.text,
        })
        if not args.no_tzintuk:
            result["tzintuk"] = call("RunTzintuk", {
                "phones": "tzl:1",
            })
    elif args.cmd == "upload-audio":
        result = upload_audio(args.local_path, args.remote_path)
    elif args.cmd == "alert-audio":
        result = {"upload": upload_audio(args.local_path, "ivr2:/1/M1000.wav")}
        if not args.no_tzintuk:
            result["tzintuk"] = call("RunTzintuk", {
                "phones": "tzl:1",
            })
    elif args.cmd == "check-approval":
        result = check_approval(args.since_date, args.since_time)
    print("סטטוס:", result.get("responseStatus") if isinstance(result, dict) else "התקבל")


if __name__ == "__main__":
    main()
