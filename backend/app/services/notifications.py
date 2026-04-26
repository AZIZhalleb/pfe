"""Notifications réelles (SMTP) si configurées — sinon laisser le workflow en mode simulation."""

from __future__ import annotations

import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import httpx

from app.config import settings
from app.models import Feedback


def send_excuse_email_if_configured(feedback: Feedback) -> str:
    """
    Envoie un e-mail simple d’excuse si SMTP_HOST + SMTP_TO (+ identifiants si besoin) sont définis.
    Retourne le texte à logger dans workflow_logs.
    """
    host = (settings.smtp_host or "").strip()
    to_addr = (feedback.customer_email or "").strip() or (settings.smtp_to or "").strip()
    if not host or not to_addr:
        return (
            "Modèle d’e-mail d’excuse + lien enquête satisfaction (simulation — "
            "configurez SMTP_HOST et SMTP_TO pour un envoi réel)."
        )

    from_addr = (settings.smtp_from or settings.smtp_user or "").strip() or to_addr
    user = (settings.smtp_user or "").strip()
    password = (settings.smtp_password or "").strip()
    port = int(settings.smtp_port or 587)

    subject = f"[Retour client #{feedback.id}] Message d’excuse (automatisé)"
    body = (
        f"Bonjour,\n\n"
        f"Nous avons bien reçu votre retour (réf. interne #{feedback.id}).\n"
        f"Nous sommes désolés pour la gêne occasionnée et revenons vers vous rapidement.\n\n"
        f"--- Extrait du message ---\n{feedback.raw_text[:2000]}\n"
    )

    msg = MIMEMultipart()
    msg["Subject"] = subject
    msg["From"] = from_addr
    msg["To"] = to_addr
    msg.attach(MIMEText(body, "plain", "utf-8"))

    try:
        with smtplib.SMTP(host, port, timeout=30) as server:
            server.starttls()
            if user and password:
                server.login(user, password)
            server.sendmail(from_addr, [to_addr], msg.as_string())
        return f"E-mail d’excuse envoyé par SMTP à {to_addr}."
    except OSError as e:
        return f"Échec envoi SMTP ({e!s}) — prévoir relance manuelle."


def send_excuse_sms_if_configured(feedback: Feedback) -> str:
    """
    Simule ou confirme l'envoi SMS selon la configuration.
    Le MVP reste volontairement sans intégration opérateur pour éviter les dépendances externes.
    """
    to_addr = (feedback.customer_phone or "").strip() or (settings.sms_default_to or "").strip()
    if not settings.sms_enabled:
        return (
            "SMS d’excuse (simulation) — activez SMS_ENABLED=true "
            "et définissez SMS_DEFAULT_TO pour le mode opérationnel."
        )
    if not to_addr:
        return "SMS activé mais SMS_DEFAULT_TO manquant — envoi ignoré."
    provider = (settings.sms_provider or "twilio").strip().lower()
    body = (
        f"Orange: Nous sommes desoles pour la gene occasionnee (ref #{feedback.id}). "
        "Notre equipe vous recontacte rapidement."
    )

    if provider == "infobip":
        base_url = (settings.infobip_base_url or "").strip().rstrip("/")
        api_key = (settings.infobip_api_key or "").strip()
        from_id = (settings.infobip_from or "").strip() or (settings.sms_sender or "ServiceClient").strip()[:11]
        if not base_url or not api_key:
            return "Infobip non configuré (INFOBIP_BASE_URL / INFOBIP_API_KEY) — simulation recommandée."
        url = f"{base_url}/sms/2/text/advanced"
        payload = {"messages": [{"from": from_id, "destinations": [{"to": to_addr}], "text": body}]}
        headers = {"Authorization": f"App {api_key}", "Content-Type": "application/json", "Accept": "application/json"}
        try:
            with httpx.Client(timeout=30) as client:
                resp = client.post(url, headers=headers, json=payload)
            if resp.status_code >= 400:
                details = ""
                try:
                    details = resp.json().get("requestError", {}).get("serviceException", {}).get("text", "")
                except ValueError:
                    details = ""
                suffix = f": {details}" if details else ""
                return f"Echec envoi SMS Infobip ({resp.status_code}){suffix} — relance manuelle."
            return f"SMS d’excuse envoye via Infobip vers {to_addr}."
        except OSError as e:
            return f"Echec envoi SMS Infobip ({e!s}) — relance manuelle."

    sid = (settings.twilio_account_sid or "").strip()
    token = (settings.twilio_auth_token or "").strip()
    from_number = (settings.twilio_from_number or "").strip()
    if not sid or not token or not from_number:
        sender = (settings.sms_sender or "ServiceClient").strip()[:11]
        return (
            f"SMS d’excuse envoyé (simulation) depuis {sender} "
            f"vers {to_addr} — configurez Twilio ou Infobip pour envoi réel."
        )

    url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
    try:
        with httpx.Client(timeout=30) as client:
            resp = client.post(
                url,
                auth=(sid, token),
                data={"To": to_addr, "From": from_number, "Body": body},
            )
        if resp.status_code >= 400:
            details = ""
            try:
                details = resp.json().get("message", "")
            except ValueError:
                details = ""
            suffix = f": {details}" if details else ""
            return f"Echec envoi SMS Twilio ({resp.status_code}){suffix} — relance manuelle."
        return f"SMS d’excuse envoye via Twilio vers {to_addr}."
    except OSError as e:
        return f"Echec envoi SMS Twilio ({e!s}) — relance manuelle."
