"""Web Push transport. Notification content deliberately omits household details."""

import json
from urllib.parse import urlparse

from pywebpush import WebPushException, webpush


def validate_endpoint(endpoint: str) -> str:
    url = urlparse(endpoint)
    host = (url.hostname or "").lower()
    allowed = (
        host in {"fcm.googleapis.com", "updates.push.services.mozilla.com"}
        or host == "web.push.apple.com"
        or host.endswith(".push.apple.com")
        or host.endswith(".notify.windows.com")
    )
    if not allowed or url.scheme != "https" or url.port not in (None, 443):
        raise ValueError("Use a subscription from a supported browser push service.")
    if url.username or url.password or url.fragment:
        raise ValueError("Invalid push endpoint.")
    return endpoint


def send_push(subscription: dict, task_id: str, conversation_id: str | None, settings):
    url = f"/?view=planner&notification={task_id}"
    if conversation_id:
        url += f"&conversation={conversation_id}"
    return send_notification(
        subscription, settings, url, task_id, "A household reminder is ready. Open to view it."
    )


def send_birthday_heads_up(subscription, birthday_id, tag, settings):
    return send_notification(
        subscription,
        settings,
        f"/?view=events&birthday={birthday_id}",
        tag,
        "You have an upcoming birthday. Open to view the birthday plan.",
    )


def send_notification(subscription, settings, url, tag, body):
    validate_endpoint(subscription["endpoint"])
    try:
        webpush(
            subscription_info=subscription,
            data=json.dumps(
                {
                    "title": "Mental Loader",
                    "body": body,
                    "url": url,
                    "tag": tag,
                }
            ),
            vapid_private_key=str(settings.vapid_private_key_path),
            vapid_claims={"sub": settings.vapid_subject},
            ttl=3600,
            timeout=10,
        )
    except WebPushException as error:
        if error.response is not None and error.response.status_code in (404, 410):
            return "expired"
        raise
    return "sent"
