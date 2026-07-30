# Restitution 2 — Client Feedback Automation

**Guide Canva** : textes prêts à copier-coller + charte graphique Orange.

---

## Charte graphique Orange (à appliquer dans Canva)

> Un fichier Markdown ne « peint » pas Canva. Applique ces règles pour obtenir un rendu proche de la marque Orange (comme Eya a fait avec Sopra HR).

### Couleurs

| Usage | Couleur | Code |
|--------|---------|------|
| Primaire / accents | Orange | `#FF7900` |
| Titres | Noir | `#000000` |
| Texte secondaire | Gris foncé | `#595959` |
| Fond principal | Blanc | `#FFFFFF` |
| Fond bandeau / cartes | Gris très clair | `#F5F5F5` |
| Intercalaires (option) | Noir + orange | `#000000` + `#FF7900` |

### Typographie

- Titres : **Helvetica Neue / Arial Black / Montserrat Bold** (sans-serif fort)
- Corps : **Helvetica / Arial / Open Sans**
- Éviter : Inter, Roboto par défaut si possible ; rester sobre, corporate

### Mise en page (style Eya adapté Orange)

1. **Page de garde** : logo Esprit (haut gauche) + logo Orange (haut droite)
2. **Plan** : liste numérotée 01→08, icônes triangle/play, bande verticale orange à gauche
3. **Intercalaires de section** : gros numéro + titre, photo ou formes orange/noir, logo Orange bas droite
4. **Slides contenu** : titre en noir, accents orange (puces, traits, chiffres clés), peu de texte
5. **Pieds de page** : logo Orange + numéro de page

### Logos à ajouter dans Canva

- Esprit (université)
- Orange Tunisie / Orange

### Nombre de slides cible

**~30–34 slides** (comme la présentation de référence)

---

# Contenu slide par slide

---

## SLIDE 1 — Page de garde

**Titre :**  
Client Feedback Automation

**Sous-titre :**  
Automatisation des feedbacks clients — Orange Tunisie

**Élaboré par :**  
Aziz Halleb

**Encadrant à Orange Tunisie :**  
Mr Aymen Tlatli

**Année universitaire :**  
2025-2026

**École :** Esprit

---

## SLIDE 2 — PLAN

1. **01** — Contexte et sujet du stage  
2. **02** — Problématique  
3. **03** — Étude de l’existant  
4. **04** — Solution proposée  
5. **05** — Méthodologie  
6. **06** — Conception  
7. **07** — Travail réalisé  
8. **08** — Conclusion et perspectives  

---

# 01 — Contexte et sujet du stage

## SLIDE 3 — Intercalaire

**1**  
Contexte et sujet du stage

---

## SLIDE 4 — Présentation de l’entreprise

**Titre :** Orange Tunisie

**Contenu (bullets) :**
- Opérateur télécoms leader en Tunisie
- Offres mobile, fixe, internet et services numériques
- Enjeu fort : **qualité de relation client** et réactivité sur les canaux digitaux
- Les réseaux sociaux (Facebook) sont un canal majeur de réclamations et d’avis

**À l’oral :**  
« Mon stage s’inscrit dans le contexte du service client digital d’Orange Tunisie. »

---

## SLIDE 5 — Contexte du projet

**Titre :** Contexte du projet

**Contenu :**
- Les clients expriment leurs problèmes sur **Facebook** (commentaires, posts de groupes) et via des fichiers **CSV**
- Les agents traitent encore une grande partie de ces retours **manuellement**
- Besoin d’un **MVP** capable de :
  1. Collecter automatiquement les retours
  2. Les analyser (catégorie, urgence, sentiment)
  3. Déclencher des actions métier (appel, email, SMS, promo)
  4. Offrir un tableau de bord aux opérateurs

**Sujet du stage :**  
Concevoir et développer une plateforme d’**automatisation des feedbacks clients** pour Orange Tunisie, avec une approche **produit + DevOps** (CI/CD, observabilité, qualité de code).

---

# 02 — Problématique

## SLIDE 6 — Intercalaire

**2**  
Problématique

---

## SLIDE 7 — Problématique principale

**Titre :** Problématique

**Phrase centrale (à mettre en grand) :**

> Comment automatiser la collecte, l’analyse et le traitement des feedbacks clients multi-sources afin d’améliorer la réactivité du service client Orange Tunisie ?

**Sous-problèmes :**
- Volume élevé de retours non structurés (Facebook, CSV)
- Difficulté à **prioriser** (urgence / sentiment)
- Processus manuel → délais, erreurs, charge agent
- Absence d’une chaîne outillée : collecte → NLP → action → suivi
- Besoin de **fiabilité technique** : tests, CI/CD, monitoring, qualité

---

## SLIDE 8 — Impact (chiffres / arguments)

**Titre :** Pourquoi c’est critique ?

| Enjeu | Conséquence si non traité |
|--------|---------------------------|
| Réclamations urgentes non détectées | Insatisfaction, churn |
| Analyse manuelle | Temps agent gaspillé |
| Pas de suivi centralisé | Perte d’historique / de traçabilité |
| Pas d’observabilité | Difficulté à maintenir le service |

**Chiffres illustratifs (à adapter si tu as des stats Orange réelles) :**
- **3 sources** à unifier : Facebook comments, veille page/groupe, CSV
- **6 catégories** métier à distinguer
- **4 types d’actions** : alert call, email, SMS, promo

> Si tu n’as pas de stats internes, présente-les comme « enjeux métier » plutôt que comme chiffres mesurés.

---

# 03 — Étude de l’existant

## SLIDE 9 — Intercalaire

**3**  
Étude de l’existant

---

## SLIDE 10 — Situation actuelle

**Titre :** Ce qui existe aujourd’hui

| Approche | Description | Limites |
|----------|-------------|---------|
| Traitement manuel Messenger / inbox FB | L’agent lit et répond au cas par cas | Lent, non scalable, pas de priorisation auto |
| Fichiers CSV / Excel | Import ponctuel des réclamations | Pas d’analyse intelligente ni d’actions auto |
| Outils génériques (CRM, helpdesk) | Suivi tickets classique | Peu adaptés au flux social non structuré + dialecte TN |
| Scripts isolés | Scraping ou classif « one-shot » | Pas d’UI, pas de CI/CD, pas de monitoring |

---

## SLIDE 11 — Synthèse / besoin

**Titre :** Besoin identifié

Une solution **intégrée** qui combine :
1. Collecte multi-sources  
2. NLP adapté (FR + dialecte tunisien)  
3. Moteur de règles métier Orange  
4. Notifications (email / SMS)  
5. Dashboard opérateur  
6. Socle DevOps (tests, déploiement, Prometheus/Grafana, SonarQube)

---

# 04 — Solution proposée

## SLIDE 12 — Intercalaire

**4**  
Solution proposée

---

## SLIDE 13 — Vision de la solution

**Titre :** Client Feedback Automation

**Pipeline (à afficher en 5 blocs horizontaux) :**

`Collecte` → `Catégorisation NLP` → `Règles métier` → `Actions / Notifications` → `Dashboard`

**En une phrase :**  
MVP web qui automatise le cycle de vie d’un feedback client, de la détection à l’action.

---

## SLIDE 14 — Fonctionnalités clés

**Titre :** Fonctionnalités principales

1. **Tableau de bord** — stats (catégories, urgences, sentiments)
2. **Veille Facebook** — détection de posts mentionnant Orange
3. **Scraping Selenium** — collecte des commentaires d’un post / Reel
4. **Import CSV** — ingestion en masse
5. **Assistant NLP** — prévisualisation catégorisation sans sauvegarde
6. **Historique** — consultation, suppression, déclenchement manuel d’actions
7. **Notifications** — email (SMTP) et SMS (Vonage)
8. **Observabilité & qualité** — Prometheus, Grafana, SonarQube

---

## SLIDE 15 — Stack technique

**Titre :** Stack technique

| Couche | Technologies |
|--------|----------------|
| Frontend | React 19, Vite, nginx |
| Backend | Python 3.12, FastAPI, SQLAlchemy |
| Base de données | PostgreSQL 16 |
| Scraping | Selenium + Chrome |
| NLP | Mots-clés FR/TN + OpenAI / Ollama |
| Notifications | SMTP, Vonage SMS |
| Conteneurisation | Docker Compose |
| CI/CD | GitHub Actions → Render |
| Monitoring | Prometheus + Grafana |
| Qualité | pytest (60 % couverture) + SonarQube |

---

# 05 — Méthodologie

## SLIDE 16 — Intercalaire

**5**  
Méthodologie

---

## SLIDE 17 — Approche projet

**Titre :** Méthodologie

**Approche :** développement **itératif** (MVP par lots de valeur)

**Lots livrés successivement :**
1. API + modèle de données + UI de base  
2. Collecte Facebook / CSV  
3. NLP + règles métier + notifications  
4. CI/CD (GitHub Actions + Render)  
5. Observabilité (Prometheus / Grafana) + qualité (SonarQube)

**Pratiques :**
- Tests automatisés backend (~80 tests, seuil 60 % coverage)
- Docker pour reproductibilité locale
- Branches / workflows CI-CD
- Documentation UML (`docs/`)

---

## SLIDE 18 — Cycle DevOps

**Titre :** Chaîne DevOps

```
Code → GitHub → CI (pytest + build) → CD (Render)
                ↓
         SonarQube (qualité)
                ↓
    Prometheus ← /metrics ← API
                ↓
             Grafana
```

**Message clé :**  
Le projet n’est pas seulement une appli métier : c’est une **chaîne complète** développement → qualité → déploiement → supervision.

---

# 06 — Conception

## SLIDE 19 — Intercalaire

**6**  
Conception

---

## SLIDE 20 — Architecture logique

**Titre :** Architecture de la solution

```
[ Opérateur ]
      │
      ▼
[ Frontend React ] ──HTTP──► [ API FastAPI ]
                                  │
                    ┌─────────────┼─────────────┐
                    ▼             ▼             ▼
              [ PostgreSQL ]  [ NLP IA ]   [ SMTP / Vonage ]
                    ▲
              [ Selenium → Facebook ]   (local)
```

**Actors externes :** Facebook, OpenAI/Ollama, SMTP, Vonage SMS

---

## SLIDE 21 — Architecture Docker Compose

**Titre :** Architecture physique (locale)

Services Compose :
- `frontend` (:5173)
- `api` (:18080)
- `db` PostgreSQL (:5432)
- `prometheus` (:9090)
- `grafana` (:3000)
- `sonarqube` + `sonarqube-db` (profil optionnel `:9000`)

**Cloud (Render) :** API + Frontend + PostgreSQL  
*(Selenium Facebook non disponible sur Render — Chrome local requis)*

---

## SLIDE 22 — Modèle de données

**Titre :** Conception données

**Entités principales :**
- **Feedback** — texte, source, catégorie, urgence, sentiment, email, téléphone
- **WorkflowLog** — actions exécutées (alert_call, email, sms, promo, none)
- **FacebookWatchAlert** — alertes de veille (rétention ~30 jours)

**Catégories :** paiement, logistique, produit_technique, relation_client, commercial, autre  
**Urgence :** basse / moyenne / haute  
**Sentiment :** positif / neutre / négatif

---

## SLIDE 23 — Diagrammes UML

**Titre :** Artefacts de conception

Présents dans le dépôt (`docs/`) :
1. Diagramme de cas d’utilisation global  
2. Architecture physique  
3. Diagramme de séquence (scrape → NLP → règles → DB)  
4. Diagramme de classes  

**À l’oral / en annexe Canva :**  
Insérer captures exportées depuis PlantUML.

---

# 07 — Travail réalisé

## SLIDE 24 — Intercalaire

**7**  
Travail réalisé

---

## SLIDE 25 — Vue d’ensemble des livrables

**Titre :** Ce qui a été réalisé

| Domaine | Livrable |
|---------|----------|
| Backend | API FastAPI complète (feedbacks, collect, health, metrics) |
| Frontend | Application React (dashboard, veille, scraping, NLP, historique, CSV) |
| Métier | Ingestion, catégorisation, règles, notifications |
| Data | PostgreSQL + migrations |
| DevOps | Docker Compose, CI/CD GitHub → Render |
| Observabilité | Prometheus + Grafana |
| Qualité | pytest + SonarQube |

---

## SLIDE 26 — Collecte & NLP

**Titre :** Collecte et analyse intelligente

**Collecte :**
- Scraping Selenium des commentaires Facebook
- Veille page / groupe (mots-clés Orange)
- Import CSV en masse

**Analyse :**
- Moteur de mots-clés (FR + indices dialecte tunisien)
- Option OpenAI (`gpt-4o-mini`) ou Ollama (`mistral`)
- Fusion des résultats → catégorie / urgence / sentiment

---

## SLIDE 27 — Règles métier & notifications

**Titre :** Du feedback à l’action

**Moteur de règles (exemples) :**
- Urgence haute → **alert_call**
- Sentiment négatif → **email**
- Paiement / négatif+haute → **promo**
- Logistique négative / technique moyenne-haute → **sms**

**Notifications :**
- Email via SMTP
- SMS via Vonage (normalisation `+216…`)
- Mode simulation si credentials absents

---

## SLIDE 28 — Interface opérateur

**Titre :** Application frontend

Modules UI :
1. Tableau de bord  
2. Veille Facebook  
3. Scraping Selenium  
4. Assistant NLP  
5. Historique  
6. Import CSV  

**À mettre :** 1–2 captures d’écran de ton UI (logo Orange déjà présent dans le frontend).

---

## SLIDE 29 — CI/CD

**Titre :** Intégration et déploiement continus

**CI (GitHub Actions) :**
1. Tests backend + couverture ≥ 60 %  
2. Build frontend  
3. Build images Docker  

**CD :**
- Blueprint Render (`render.yaml`)
- Déploiement API + frontend + Postgres
- Hooks optionnels depuis GitHub

---

## SLIDE 30 — Observabilité : Prometheus & Grafana

**Titre :** Monitoring de l’API

**Prometheus**
- Scrape de l’endpoint `/metrics` toutes les **15 s**
- Job `client-feedback-api`
- Instrumentator FastAPI (`prometheus-fastapi-instrumentator`)

**Grafana**
- Datasource Prometheus provisionnée
- Dashboard **« Client Feedback API »** :
  - Request rate
  - Latence p50 / p95
  - Requêtes par statut
  - Requêtes par endpoint
  - Target UP

**URLs locales :**
- Metrics : `http://127.0.0.1:18080/metrics`
- Prometheus : `http://127.0.0.1:9090`
- Grafana : `http://127.0.0.1:3000`

**À mettre :** capture Grafana + capture target Prometheus UP

---

## SLIDE 31 — Qualité : SonarQube

**Titre :** Analyse de la qualité du code

**SonarQube Community** (profil Docker optionnel) :
- Analyse `backend/app` + `frontend/src`
- Coverage via `coverage.xml` (pytest-cov)
- Scripts : `sonar-up.ps1` / `sonar-scan.ps1`
- Dashboard projet : `client-feedback-automation`

**Objectif :**  
Mesurer bugs, code smells, couverture, et améliorer la maintenabilité avant livraison.

**À mettre :** capture du dashboard SonarQube

---

## SLIDE 32 — Démonstration (checklist orale)

**Titre :** Scénario de démo

1. Lancer `docker compose up -d --build`  
2. Ouvrir le frontend + créer / importer un feedback  
3. Montrer catégorisation + action proposée  
4. Ouvrir Grafana (courbes après quelques appels API)  
5. (Option) Montrer SonarQube après un scan  

---

# 08 — Conclusion et perspectives

## SLIDE 33 — Intercalaire

**8**  
Conclusion et perspectives

---

## SLIDE 34 — Conclusion

**Titre :** Conclusion

**Bilan :**
- MVP fonctionnel pour Orange Tunisie : collecte → NLP → actions → dashboard
- Socle technique solide : FastAPI, React, PostgreSQL, Docker
- Chaîne DevOps : CI/CD, Prometheus/Grafana, SonarQube
- Apports personnels : full-stack, NLP appliqué, automatisation, culture DevOps

---

## SLIDE 35 — Perspectives

**Titre :** Perspectives

1. Brancher l’**API officielle Facebook** (réduire la dépendance Selenium)
2. Étendre le monitoring Grafana en **production** (Render / cloud)
3. Quality gates SonarQube dans le **pipeline CI**
4. Améliorer le NLP dialecte tunisien (dataset annoté)
5. Authentification / rôles opérateurs
6. Alerting Grafana (Slack / email) sur erreurs API

---

## SLIDE 36 — Remerciements

**Titre :** Merci pour votre attention

**Sous-titre :** Des questions ?

**Mentions :**
- Encadrant : Mr Aymen Tlatli — Orange Tunisie  
- Esprit — Année universitaire 2025-2026  
- Aziz Halleb

---

# Aide Canva — structure recommandée (récap)

| # | Type | Titre |
|---|------|--------|
| 1 | Garde | Client Feedback Automation |
| 2 | Plan | PLAN |
| 3 | Intercalaire | 1. Contexte… |
| 4 | Contenu | Orange Tunisie |
| 5 | Contenu | Contexte du projet |
| 6 | Intercalaire | 2. Problématique |
| 7–8 | Contenu | Problème + impacts |
| 9 | Intercalaire | 3. Étude de l’existant |
| 10–11 | Contenu | Existant + besoin |
| 12 | Intercalaire | 4. Solution proposée |
| 13–15 | Contenu | Vision, features, stack |
| 16 | Intercalaire | 5. Méthodologie |
| 17–18 | Contenu | Méthode + DevOps |
| 19 | Intercalaire | 6. Conception |
| 20–23 | Contenu | Archi, Compose, data, UML |
| 24 | Intercalaire | 7. Travail réalisé |
| 25–32 | Contenu | Livrables + focus Prometheus/Grafana/Sonar |
| 33 | Intercalaire | 8. Conclusion |
| 34–36 | Contenu | Bilan, perspectives, merci |

---

# Checklist captures d’écran à préparer

- [ ] Logo Esprit + logo Orange sur la page de garde  
- [ ] Dashboard frontend  
- [ ] Historique / détail d’un feedback catégorisé  
- [ ] Grafana — dashboard « Client Feedback API »  
- [ ] Prometheus — targets UP  
- [ ] SonarQube — overview du projet  
- [ ] (Option) Render ou GitHub Actions (badge CI vert)  
- [ ] (Option) Exports PlantUML des diagrammes `docs/`
