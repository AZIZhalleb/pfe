"""Notifications e-mail (SMTP) et SMS selon la configuration du projet."""

from __future__ import annotations

import re
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import httpx

from app.config import settings
from app.models import Feedback

_TN_MOBILE_RE = re.compile(r"^\+216[2459]\d{7}$")


def normalize_tunisia_mobile(phone: str) -> tuple[str | None, str | None]:
    """
    Normalise un numéro mobile tunisien en E.164 (+216XXXXXXXX).
    Sans indicatif, Vonage interprète souvent le numéro comme un autre pays (ex. Inde).
    """
    raw = (phone or "").strip().replace(" ", "").replace("-", "")
    if not raw:
        return None, "Numéro manquant."

    if raw.startswith("00"):
        raw = "+" + raw[2:]
    elif raw.startswith("+"):
        pass
    elif raw.startswith("216") and len(raw) >= 11:
        raw = "+" + raw
    elif len(raw) == 8 and raw[0] in "2459":
        raw = f"+216{raw}"
    else:
        return None, (
            "Numéro invalide. Utilisez le format international tunisien, "
            "par ex. +21691234567 (8 chiffres après +216)."
        )

    if not _TN_MOBILE_RE.match(raw):
        return None, (
            "Numéro tunisien invalide. Attendu : +216 suivi de 8 chiffres "
            "(ex. +21691234567 pour un mobile Orange)."
        )
    return raw, None


def send_excuse_email_if_configured(feedback: Feedback) -> str:
    """
    Envoie un e-mail d’excuse lorsque l’hôte SMTP et un destinataire sont disponibles.
    Retourne le texte enregistré dans workflow_logs.
    """
    host = (settings.smtp_host or "").strip()
    to_addr = (feedback.customer_email or "").strip() or (settings.smtp_to or "").strip()
    if not host or not to_addr:
        return "Modèle d’e-mail d’excuse + lien enquête satisfaction."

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


def send_promo_email_if_configured(feedback: Feedback, promo_code: str, promo_percent: int) -> str:
    """
    Envoie un e-mail contenant un code promo.
    Retourne le texte enregistré dans workflow_logs.
    """
    host = (settings.smtp_host or "").strip()
    to_addr = (feedback.customer_email or "").strip() or (settings.smtp_to or "").strip()
    if not host or not to_addr:
        return f"Code promo généré {promo_code} ({promo_percent}%) — email non envoyé (SMTP/destinataire manquant)."

    from_addr = (settings.smtp_from or settings.smtp_user or "").strip() or to_addr
    user = (settings.smtp_user or "").strip()
    password = (settings.smtp_password or "").strip()
    port = int(settings.smtp_port or 587)

    subject = f"[Orange] Votre code promo {promo_code}"
    body = (
        f"Bonjour,\n\n"
        f"Merci pour votre retour. Voici un geste commercial :\n"
        f"- Code promo : {promo_code}\n"
        f"- Réduction : {promo_percent}%\n\n"
        f"Référence dossier : #{feedback.id}\n\n"
        f"Cordialement,\nService client Orange"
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
        return f"E-mail promo envoyé à {to_addr} — code {promo_code} ({promo_percent}%)."
    except OSError as e:
        return f"Échec envoi e-mail promo ({e!s}) — code généré {promo_code} ({promo_percent}%)."


def send_excuse_sms_if_configured(feedback: Feedback) -> str:
    """
    Simule ou confirme l'envoi SMS selon la configuration.
    Le MVP reste volontairement sans intégration opérateur pour éviter les dépendances externes.
    """
    raw_to = (feedback.customer_phone or "").strip() or (settings.sms_default_to or "").strip()
    if not settings.sms_enabled:
        return (
            "SMS d’excuse (simulation) — activez SMS_ENABLED=true "
            "et définissez SMS_DEFAULT_TO pour le mode opérationnel."
        )
    if not raw_to:
        return "SMS activé mais numéro manquant — saisissez +216XXXXXXXX ou SMS_DEFAULT_TO dans .env."

    to_addr, phone_err = normalize_tunisia_mobile(raw_to)
    if phone_err:
        return phone_err
    assert to_addr is not None
    provider = (settings.sms_provider or "vonage").strip().lower()
    if provider != "vonage":
        return "Provider SMS non supporté. Configurez SMS_PROVIDER=vonage."
    body = (
        f"Orange: Nous sommes desoles pour la gene occasionnee (ref #{feedback.id}). "
        "Notre equipe vous recontacte rapidement."
    )

    api_key = (settings.vonage_api_key or "").strip()
    api_secret = (settings.vonage_api_secret or "").strip()
    from_id = (settings.vonage_from or "").strip() or (settings.sms_sender or "ServiceClient").strip()[:11]
    if not api_key or not api_secret or not from_id:
        sender = (settings.sms_sender or "ServiceClient").strip()[:11]
        return (
            f"SMS d’excuse envoyé (simulation) depuis {sender} "
            f"vers {to_addr} — configurez Vonage pour envoi réel."
        )

    url = "https://rest.nexmo.com/sms/json"
    try:
        with httpx.Client(timeout=30) as client:
            resp = client.post(
                url,
                data={
                    "api_key": api_key,
                    "api_secret": api_secret,
                    "to": to_addr,
                    "from": from_id,
                    "text": body,
                },
            )
        if resp.status_code >= 400:
            details = ""
            try:
                details = resp.json().get("messages", [{}])[0].get("error-text", "")
            except ValueError:
                details = ""
            suffix = f": {details}" if details else ""
            return f"Echec envoi SMS Vonage ({resp.status_code}){suffix} — relance manuelle."
        payload = resp.json()
        msg = payload.get("messages", [{}])[0]
        status_code = str(msg.get("status", ""))
        if status_code and status_code != "0":
            details = msg.get("error-text", "Erreur Vonage")
            return f"Echec envoi SMS Vonage (status {status_code}: {details}) — relance manuelle."
        network = str(msg.get("network", "") or "")
        if network and not network.startswith("605"):
            return (
                f"Echec probable : Vonage a routé le SMS vers le réseau {network} (pas Tunisie). "
                f"Vérifiez le numéro au format +216XXXXXXXX. Saisi : {raw_to!r}."
            )
        message_id = str(msg.get("message-id", "") or "")
        suffix = f" (id {message_id})" if message_id else ""
        from_id = (settings.vonage_from or "").strip() or (settings.sms_sender or "ServiceClient").strip()[:11]
        return (
            f"SMS transmis a Vonage vers {to_addr}{suffix} — reseau {network or 'TN'}. "
            "Important : « transmis » ≠ « recu sur le telephone ». "
            f"Expediteur « {from_id} » : pour la Tunisie, enregistrez-le dans Vonage "
            "(Dashboard → Phone numbers → Global Sender ID). "
            "Sinon l’operateur (ex. Ooredoo 60503) peut bloquer le SMS. "
            "Verifiez aussi le credit Vonage et les logs de livraison sur dashboard.vonage.com."
        )
    except OSError as e:
        return f"Echec envoi SMS Vonage ({e!s}) — relance manuelle."
