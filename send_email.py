#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""send_email.py — 发送简报/回测报告邮件（支持附件）。纯标准库。

用法：
  python send_email.py --subject "NBA 每日简报" --body-file report.md --attach report.html
  python send_email.py --subject "NBA 每周回测" --body-file backtest.md --attach backtest.html
"""
import os, sys, smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email import encoders
from email.utils import formatdate


def send(subject: str, body: str, subtype: str = "plain", attachments: list | None = None) -> bool:
    host = os.environ.get("SMTP_HOST", "")
    port = int(os.environ.get("SMTP_PORT", "465"))
    user = os.environ.get("SMTP_USER", "")
    pwd = os.environ.get("SMTP_PASS", "")
    to_list = [x.strip() for x in os.environ.get("EMAIL_TO", "").split(",") if x.strip()]
    sender = os.environ.get("EMAIL_FROM", user)
    if not all([host, user, pwd, to_list]):
        print("[email] missing SMTP config, skip")
        return False

    msg = MIMEMultipart()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = ", ".join(to_list)
    msg["Date"] = formatdate(localtime=True)
    # 正文（plain 或 html）
    msg.attach(MIMEText(body, subtype, "utf-8"))

    # 附件
    if attachments:
        for fpath in attachments:
            if not os.path.exists(fpath):
                print(f"[email] attachment not found: {fpath}, skip")
                continue
            with open(fpath, "rb") as f:
                part = MIMEBase("application", "octet-stream")
                part.set_payload(f.read())
                encoders.encode_base64(part)
                part.add_header("Content-Disposition", "attachment",
                                filename=os.path.basename(fpath))
                msg.attach(part)
                print(f"[email] attached: {os.path.basename(fpath)}")

    try:
        if port == 465:
            server = smtplib.SMTP_SSL(host, port, timeout=30)
        else:
            server = smtplib.SMTP(host, port, timeout=30)
            server.starttls()
        server.login(user, pwd)
        server.sendmail(sender, to_list, msg.as_string())
        server.quit()
        print(f"[email] sent to {', '.join(to_list)}")
        return True
    except Exception as e:
        print(f"[email] failed: {e}")
        return False


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--subject", required=True)
    ap.add_argument("--body-file", required=True, help="邮件正文文件路径")
    ap.add_argument("--html", action="store_true", help="正文是 HTML 格式")
    ap.add_argument("--attach", help="附件文件路径（可多次传）", action="append")
    args = ap.parse_args()

    with open(args.body_file, encoding="utf-8") as f:
        body = f.read()
    subtype = "html" if args.html else "plain"
    send(args.subject, body, subtype, args.attach or [])
