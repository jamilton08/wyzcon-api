"""
Settings for the Wyzcon Worlds API.

Everything that differs between a laptop and the server comes from environment variables
(see .env.example). With WYZ_ENV unset this runs in development mode: SQLite, a throwaway
secret key and the local site addresses. With WYZ_ENV=production the secret key, the host
names and the site addresses must be given, and the server refuses to start without them.
"""
import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def env(name, default=''):
    return os.environ.get(name, default)


def env_list(name, default=''):
    return [x.strip() for x in env(name, default).split(',') if x.strip()]


def env_int(name, default):
    return int(env(name, str(default)))


PRODUCTION = env('WYZ_ENV', 'development') == 'production'
DEBUG = not PRODUCTION and env('DEBUG', '1') == '1'

SECRET_KEY = env('SECRET_KEY')
ALLOWED_HOSTS = env_list('ALLOWED_HOSTS')
# The site's own addresses, e.g. https://worlds.wyzcon.com. Only pages from these may call the API.
SITE_ORIGINS = env_list('SITE_ORIGINS')

if PRODUCTION:
    missing = [n for n, v in (('SECRET_KEY', SECRET_KEY), ('ALLOWED_HOSTS', ALLOWED_HOSTS), ('SITE_ORIGINS', SITE_ORIGINS)) if not v]
    if missing:
        raise ImproperlyConfigured('Set these before starting in production: ' + ', '.join(missing))
    if len(SECRET_KEY) < 40:
        raise ImproperlyConfigured('SECRET_KEY is too short. Make one with: openssl rand -hex 32')
else:
    SECRET_KEY = SECRET_KEY or 'development-only-key-never-use-this-on-a-server'
    ALLOWED_HOSTS = ALLOWED_HOSTS or ['localhost', '127.0.0.1', 'testserver']
    SITE_ORIGINS = SITE_ORIGINS or ['http://localhost:5173', 'http://127.0.0.1:5173']

INSTALLED_APPS = [
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'corsheaders',
    'rest_framework',
    'channels',
    'accounts',
    'assignments',
    'teams',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'config.middleware.OriginGate',
]

ROOT_URLCONF = 'config.urls'
WSGI_APPLICATION = 'config.wsgi.application'
ASGI_APPLICATION = 'config.asgi.application'
AUTH_USER_MODEL = 'accounts.User'
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

if env('POSTGRES_HOST'):
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'HOST': env('POSTGRES_HOST'),
            'PORT': env('POSTGRES_PORT', '5432'),
            'NAME': env('POSTGRES_DB', 'wyzcon'),
            'USER': env('POSTGRES_USER', 'wyzcon'),
            'PASSWORD': env('POSTGRES_PASSWORD'),
            'CONN_MAX_AGE': 60,
        }
    }
else:
    DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': BASE_DIR / 'dev.sqlite3'}}

# Shared by the web workers in one container, so a rate limit counts across them.
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.filebased.FileBasedCache',
        'LOCATION': env('CACHE_DIR', '/tmp/wyzcon-api-cache'),
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 10}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_TZ = True
USE_I18N = False

# Team rooms talk through Redis, so every web process sees every message. With no REDIS_URL
# (a laptop, the tests) they talk inside the one process.
if env('REDIS_URL'):
    CHANNEL_LAYERS = {'default': {'BACKEND': 'channels_redis.core.RedisChannelLayer', 'CONFIG': {'hosts': [env('REDIS_URL')], 'capacity': 300, 'expiry': 20}}}
else:
    CHANNEL_LAYERS = {'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}}

# ---- Who may call -----------------------------------------------------------------------
CORS_ALLOWED_ORIGINS = SITE_ORIGINS
CORS_ALLOW_CREDENTIALS = False          # sign-in is a token in a header, never a cookie

# ---- Behind the web server (Caddy) ------------------------------------------------------
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
USE_X_FORWARDED_HOST = False
SECURE_CONTENT_TYPE_NOSNIFF = True
if PRODUCTION:
    SECURE_HSTS_SECONDS = 31536000
    SECURE_REFERRER_POLICY = 'no-referrer'

# ---- Limits (docs/STEP-2-TEACHERS.md, "Rules for the server") ---------------------------
MAX_ENVELOPE_BYTES = env_int('MAX_ENVELOPE_BYTES', 512 * 1024)        # one sealed result
MAX_RESULTS_PER_ASSIGNMENT = env_int('MAX_RESULTS_PER_ASSIGNMENT', 500)
MAX_BACKUP_BYTES = 16 * 1024                                          # one encrypted key backup
DATA_UPLOAD_MAX_MEMORY_SIZE = 1024 * 1024                             # any request body
SESSION_DAYS = env_int('SESSION_DAYS', 14)                            # how long a sign-in lasts
RUN_MAX_AGE_DAYS = env_int('RUN_MAX_AGE_DAYS', 30)                    # how long a run id is good for
RESULTS_RETENTION_DAYS = env_int('RESULTS_RETENTION_DAYS', 180)       # after an assignment closes
# Teams (readable on the server while they play; see teams/models.py)
TEAM_RETENTION_DAYS = env_int('TEAM_RETENTION_DAYS', 7)               # teams are deleted this long after their assignment closes
MAX_TEAMS_PER_ASSIGNMENT = env_int('MAX_TEAMS_PER_ASSIGNMENT', 200)
TEAM_EVENT_CAP = env_int('TEAM_EVENT_CAP', 2000)                      # log entries kept per team
TEAM_STATE_MAX_BYTES = 400 * 1024
# While Wyzcon Worlds is new, sign-up needs this code. Empty means anyone can sign up.
SIGNUP_INVITE_CODE = env('SIGNUP_INVITE_CODE')

# ---- Email (password reset) -------------------------------------------------------------
# Any mail service that gives SMTP details works. With no EMAIL_HOST the API says plainly that
# reset by email is not set up, instead of pretending to send.
EMAIL_HOST = env('EMAIL_HOST')
EMAIL_PORT = env_int('EMAIL_PORT', 587)
EMAIL_HOST_USER = env('EMAIL_HOST_USER')
EMAIL_HOST_PASSWORD = env('EMAIL_HOST_PASSWORD')
EMAIL_USE_TLS = env('EMAIL_USE_TLS', '1') == '1'
EMAIL_TIMEOUT = 15
DEFAULT_FROM_EMAIL = env('MAIL_FROM', 'Wyzcon Worlds <no-reply@wyzcon.com>')
EMAIL_BACKEND = env('EMAIL_BACKEND') or ('django.core.mail.backends.smtp.EmailBackend' if EMAIL_HOST else 'django.core.mail.backends.console.EmailBackend')
EMAIL_FILE_PATH = env('EMAIL_FILE_PATH', '/tmp/wyzcon-mail')        # only for the file backend, in tests
MAIL_READY = bool(EMAIL_HOST) or not PRODUCTION
# Where the site lives: reset links point here. Defaults to the first allowed site address.
SITE_URL = (env('SITE_URL') or SITE_ORIGINS[0]).rstrip('/')
PASSWORD_RESET_TIMEOUT = 60 * 60                                    # a reset link works for one hour

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': ['accounts.auth.BearerAuthentication'],
    'DEFAULT_PERMISSION_CLASSES': ['rest_framework.permissions.IsAuthenticated'],
    'DEFAULT_RENDERER_CLASSES': ['rest_framework.renderers.JSONRenderer'],
    'DEFAULT_PARSER_CLASSES': ['rest_framework.parsers.JSONParser'],
    'DEFAULT_THROTTLE_CLASSES': ['rest_framework.throttling.ScopedRateThrottle'],
    # Per network address. A whole school often shares one address, so the two student
    # routes are generous: a class opening a link in the same minute must not be turned away.
    'DEFAULT_THROTTLE_RATES': {
        'signup': env('RATE_SIGNUP', '10/hour'),
        'login': env('RATE_LOGIN', '30/hour'),
        'reset': env('RATE_RESET', '8/hour'),
        'open': env('RATE_OPEN', '600/min'),
        'submit': env('RATE_SUBMIT', '300/min'),
        'join': env('RATE_JOIN', '300/min'),
    },
    'NUM_PROXIES': env_int('NUM_PROXIES', 1 if PRODUCTION else 0),
    'UNAUTHENTICATED_USER': None,
}

# `manage.py check --deploy` warnings that do not apply here:
#   W003  no CSRF middleware: sign-in is a header token, there are no cookies for another site to ride on.
#   W008  no HTTPS redirect in Django: Caddy, in front, redirects and only passes HTTPS on.
#   W005, W021  HSTS for subdomains and preload are choices for the whole wyzcon.com domain, not for this one name.
SILENCED_SYSTEM_CHECKS = ['security.W003', 'security.W008', 'security.W005', 'security.W021']

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {'console': {'class': 'logging.StreamHandler'}},
    'root': {'handlers': ['console'], 'level': 'INFO' if PRODUCTION else 'WARNING'},
}
