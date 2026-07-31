from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Toujours charger backend/.env même si uvicorn est lancé depuis un autre répertoire.
_ENV_PATH = Path(__file__).resolve().parent.parent / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_ENV_PATH,
        env_file_encoding="utf-8",
        extra="ignore",
        # Une variable d'environnement OPENAI_API_KEY vide ne doit pas écraser la valeur du fichier .env
        env_ignore_empty=True,
    )

    database_url: str = "sqlite:///./dev.db"
    # CORS pour local + Render (CD)
    cors_allow_origin_regex: str = (
        r"http://(localhost|127\.0\.0\.1):\d+|https://[\w-]+\.onrender\.com"
    )

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_database_url(cls, value: object) -> object:
        # Render / Heroku souvent fournissent postgres:// — SQLAlchemy attend postgresql://
        if isinstance(value, str) and value.startswith("postgres://"):
            return "postgresql://" + value[len("postgres://") :]
        return value

    # Selenium — URL d’un **post** Facebook (pas seulement la page) ; Chrome requis sur la machine.
    facebook_selenium_post_url: str = ""
    facebook_selenium_headless: bool = True
    facebook_selenium_max_scrolls: int = 8
    facebook_selenium_scroll_pause_sec: float = 0.45
    facebook_selenium_initial_wait_sec: float = 0.6
    facebook_selenium_idle_scrolls_to_stop: int = 2
    facebook_selenium_skip_first_article: bool = True
    # Mode rapide : pas de tri « All comments » / expand « voir plus » (gros gain de temps).
    facebook_selenium_fast_mode: bool = False
    # Seconde session Chrome uniquement si trop peu de commentaires (lent).
    facebook_selenium_enable_fallback_session: bool = False
    facebook_selenium_fallback_min_comments: int = 2
    facebook_selenium_chrome_user_data_dir: str = ""
    facebook_selenium_chromedriver_path: str = ""
    facebook_watch_source_url: str = ""
    facebook_watch_scheduler_enabled: bool = False
    facebook_watch_interval_minutes: int = 180
    facebook_watch_keywords: str = "Orange Tunisie,OrangeTN,Orange"

    # OpenAI — catégorisation (optionnel, cloud). Mettre False pour désactiver.
    use_openai_categorization: bool = True
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"

    # Ollama — catégorisation locale (ex. Mistral). Activer avec USE_OLLAMA_CATEGORIZATION=true
    use_ollama_categorization: bool = False
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "mistral"
    # Assistant chat (bulle bas-droite) — indépendant de la catégorisation
    use_ollama_chat: bool = True
    ollama_chat_model: str = ""  # vide = même modèle que ollama_model

    # Ordre des moteurs : openai_first = même résultat Chrome/Cursor si OPENAI_API_KEY est définie (OpenAI avant Ollama).
    # ollama_first = ancien comportement (Ollama d’abord si activé).
    categorization_order: str = "openai_first"

    # SMTP — e-mail d’excuse réel quand le workflow déclenche « email » (optionnel)
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_to: str = ""

    # Workflow / règles métier (paramétrables pour le PFE)
    promo_code_default: str = "REMISE10"
    promo_discount_percent: int = 10
    alert_call_sla_minutes: int = 15

    # SMS (optionnel) : mode simulation par défaut
    sms_enabled: bool = False
    sms_provider: str = "vonage"  # vonage
    sms_sender: str = "ServiceClient"
    sms_default_to: str = ""
    vonage_api_key: str = ""
    vonage_api_secret: str = ""
    vonage_from: str = ""

    # Auth JWT — opérateurs service client
    jwt_secret: str = "change-me-client-feedback-dev-secret"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60 * 12


settings = Settings()
