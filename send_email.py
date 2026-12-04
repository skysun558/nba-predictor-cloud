#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""send_email.py — 发送简报/回测报告邮件。纯标准库，无第三方依赖。

GitHub Actions Secrets 配置：
  SMTP_HOST     smtp.qq.com / smtp.163.com / smtp.gmail.com 等
  SMTP_PORT     465 (SSL) 或 587 (TLS)
  SMTP_USER     发件邮箱地址
  SMTP_PASS     邮箱授权码（非登录密码，QQ/163在设置里生成）
  EMAIL_TO      收件邮箱（多个用逗号分隔）
  EMAIL_FROM    发件人地址（默认等于 SMTP_USER）

用法：
  python send_email.py --subject "NBA 每日简报 2026-12-05" --body-file nba_report_20261205.md
  python send_email.py --subject "NBA 每周回测" --body-file nba_backtest_report.md
"""
import os, sys, smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.utils import formatdate


def send(subject: str, body: str, html_body: str | None = None) -> bool:
    host = os.environ.get("SMTP_HOST", "")
    port = int(os.environ.get("SMTP_PORT", "465"))
    user = os.environ.get("SMTP_USER", "")
    pwd = os.environ.get("SMTP_PASS", "")
    to_list = [x.strip() for x in os.environ.get("EMAIL_TO", "").split(",") if x.strip()]
    sender = os.environ.get("EMAIL_FROM", user)
    if not all([host, user, pwd, to_list]):
        print("[email] missing SMTP config, skip")
        return False

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = ", ".join(to_list)
    msg["Date"] = formatdate(localtime=True)
    msg.attach(MIMEText(body, "plain", "utf-8"))
    if html_body:
        msg.attach(MIMEText(html_body, "html", "utf-8"))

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
    ap.add_argument("--html-file", help="HTML 版本文件路径（可选）")
    args = ap.parse_args()

    with open(args.body_file, encoding="utf-8") as f:
        body = f.read()
    html_body = None
    if args.html_file and os.path.exists(args.html_file):
        with open(args.html_file, encoding="utf-8") as f:
            html_body = f.read()

    send(args.subject, body, html_body)
