from pathlib import Path
import os
from django.contrib.messages import constants as messages

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = 'django-insecure-)tt2fempbj(7=-@hxy9ua*r&&#6wzlts#=!n48_*fz7q7w4*_x'
DEBUG = True
ALLOWED_HOSTS = ["127.0.0.1", "localhost", "sistema.cocalan.cl"]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    'django.contrib.humanize',
    "core",
    "widget_tweaks",
    "pedidos",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "core.middleware.RoleRouteGuardMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

LANGUAGE_CODE = "es-cl"
TIME_ZONE = "America/Santiago"
USE_I18N = True
USE_TZ = True

LANGUAGE_CODE = "es-cl" 
USE_THOUSAND_SEPARATOR = True
THOUSAND_SEPARATOR = "."
DECIMAL_SEPARATOR = ","
NUMBER_GROUPING = 3
FORMAT_MODULE_PATH = "core.formats"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.mysql",
        "NAME": "cocalan",      # nombre exacto de tu base local en XAMPP
        "USER": "root",         # usuario por defecto de XAMPP
        "PASSWORD": "",         # sin contraseña
        "HOST": "127.0.0.1",    # con XAMPP funciona mejor 127.0.0.1 que localhost
        "PORT": "3306",
        "OPTIONS": {
            "charset": "utf8mb4",
            "init_command": "SET sql_mode='STRICT_TRANS_TABLES', time_zone='+00:00'",
        },
    }
}

# Autenticación por email + defaults de login/logout
AUTHENTICATION_BACKENDS = [
    "core.backends.EmailBackend",                 # tu backend por email
    "django.contrib.auth.backends.ModelBackend",  # respaldo por username
]

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "router_dashboard"
LOGOUT_REDIRECT_URL = "login"


STATIC_URL = "/static/"
MEDIA_URL  = "/media/"

STATICFILES_DIRS = [ BASE_DIR / "core" / "static" ]
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_ROOT  = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


MESSAGE_TAGS = {
    messages.DEBUG: 'secondary',
    messages.INFO: 'info',
    messages.SUCCESS: 'success',
    messages.WARNING: 'warning',
    messages.ERROR: 'danger',
}