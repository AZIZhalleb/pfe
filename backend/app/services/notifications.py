"""Notifications réelles (SMTP) si configurées — sinon laisser le workflow en mode simulation."""

from __future__ import annotations

import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from app.config import settings
from app.models import Feedback


def send_excuse_email_if_configured(feedback: Feedback) -> str:
    """
    Envoie un e-mail simple d’excuse si SMTP_HOST + SMTP_TO (+ identifiants si besoin) sont définis.
    Retourne le texte à logger dans workflow_logs.
    """
    host = (settings.smtp_host or "").strip()
    to_addr = (settings.smtp_to or "").strip()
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
