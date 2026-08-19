# -*- coding: utf-8 -*-
"""通知模块：把调仓建议推送到微信。

支持两种渠道（都可不配置，不配置则只打印到控制台）：
  1. Server酱（个人微信）：https://sct.ftqq.com 注册获取 SendKey
  2. 企业微信机器人：群内添加机器人后复制 Webhook 地址
"""
import json
import urllib.parse
import urllib.request

from config import SERVERCHAN_KEY, WECHAT_WEBHOOK


def _post_json(url: str, payload: dict) -> str:
    """发送 JSON POST 请求，返回响应文本。"""
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.read().decode("utf-8")


def _send_serverchan(title: str, content: str) -> bool:
    """通过 Server酱推送，成功返回 True。"""
    if not SERVERCHAN_KEY:
        return False
    try:
        query = urllib.parse.urlencode({"title": title, "desp": content})
        url = f"https://sctapi.ftqq.com/{SERVERCHAN_KEY}.send?{query}"
        with urllib.request.urlopen(url, timeout=10) as resp:
            resp.read()
        print("[notify] 已通过 Server酱 推送")
        return True
    except Exception as e:
        print(f"[notify] Server酱 推送失败: {e}")
        return False


def _send_wecom(title: str, content: str) -> bool:
    """通过企业微信机器人推送，成功返回 True。"""
    if not WECHAT_WEBHOOK:
        return False
    try:
        _post_json(WECHAT_WEBHOOK, {
            "msgtype": "text",
            "text": {"content": f"{title}\n{content}"},
        })
        print("[notify] 已通过企业微信推送")
        return True
    except Exception as e:
        print(f"[notify] 企业微信推送失败: {e}")
        return False


def send_message(title: str, content: str) -> None:
    """推送消息；所有渠道都失败或未配置时给出提示。"""
    ok = _send_serverchan(title, content) or _send_wecom(title, content)
    if not ok:
        print("[notify] 未配置可用推送渠道，建议在 config.py 中配置 Server酱 或企业微信机器人")
