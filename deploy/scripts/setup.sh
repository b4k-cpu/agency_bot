#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────
# setup.sh – первичне розгортання Agency Bot на Ubuntu 22.04 / Debian 12
#
# Запуск (від root або через sudo):
#   chmod +x setup.sh && sudo bash setup.sh
#
# Що робить:
#   1. Встановлює системні залежності (Python 3.12, Apache, PostgreSQL)
#   2. Створює системного користувача www-data (вже є), директорії, лог-файли
#   3. Клонує репозиторій в /var/www/agency_bot
#   4. Створює venv та встановлює Python-залежності
#   5. Налаштовує PostgreSQL (БД + юзер)
#   6. Копіює конфіги Apache та systemd
#   7. Запускає сервіс
# ──────────────────────────────────────────────────────────────────────────────
set -euo pipefail

# ── Змінні – налаштуй перед запуском ─────────────────────────────────────────
APP_DIR="/var/www/agency_bot"
REPO_URL="https://github.com/b4k-cpu/agency_bot.git"
REPO_BRANCH="claude/multi-platform-chatbot-TR243"
APP_USER="www-data"

DB_NAME="agency_bot"
DB_USER="agency"
DB_PASS="$(openssl rand -hex 16)"   # генерується автоматично

DOMAIN="your-domain.com"            # змінити!
USE_SSL=false                       # true після налаштування DNS

# ── Кольори для виводу ────────────────────────────────────────────────────────
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; NC='\033[0m'
info()    { echo -e "${GREEN}[INFO]${NC} $*"; }
warn()    { echo -e "${YELLOW}[WARN]${NC} $*"; }
error()   { echo -e "${RED}[ERROR]${NC} $*"; exit 1; }

# ── 0. Перевірки ──────────────────────────────────────────────────────────────
[[ $EUID -ne 0 ]] && error "Запускай від root: sudo bash $0"
info "Починаємо встановлення Agency Bot..."

# ── 1. Системні пакети ────────────────────────────────────────────────────────
info "Встановлення системних пакетів..."
apt-get update -qq
apt-get install -y --no-install-recommends \
    python3.12 python3.12-venv python3.12-dev \
    python3-pip \
    apache2 \
    postgresql postgresql-contrib libpq-dev \
    git curl certbot python3-certbot-apache \
    build-essential

# ── 2. Apache модулі ──────────────────────────────────────────────────────────
info "Активація Apache модулів..."
a2enmod proxy proxy_http proxy_wstunnel headers rewrite ssl 2>/dev/null || true

# ── 3. Директорії та логи ─────────────────────────────────────────────────────
info "Створення директорій..."
mkdir -p "$APP_DIR" /var/log/agency_bot
chown -R "$APP_USER:$APP_USER" "$APP_DIR" /var/log/agency_bot

# ── 4. Клонування репозиторію ─────────────────────────────────────────────────
if [[ -d "$APP_DIR/.git" ]]; then
    warn "Репозиторій вже існує, пропускаємо клонування"
else
    info "Клонування репозиторію..."
    sudo -u "$APP_USER" git clone --branch "$REPO_BRANCH" "$REPO_URL" "$APP_DIR"
fi

# ── 5. Python venv ────────────────────────────────────────────────────────────
info "Створення virtualenv та встановлення залежностей..."
sudo -u "$APP_USER" python3.12 -m venv "$APP_DIR/venv"
sudo -u "$APP_USER" "$APP_DIR/venv/bin/pip" install --quiet --upgrade pip wheel
sudo -u "$APP_DIR/venv/bin/pip" install --quiet -r "$APP_DIR/requirements.txt" || \
sudo -u "$APP_USER" "$APP_DIR/venv/bin/pip" install --quiet -r "$APP_DIR/requirements.txt"

# ── 6. PostgreSQL ─────────────────────────────────────────────────────────────
info "Налаштування PostgreSQL..."
systemctl start postgresql
systemctl enable postgresql

# Створюємо БД та юзера якщо їх немає
sudo -u postgres psql -tc "SELECT 1 FROM pg_user WHERE usename='$DB_USER'" | grep -q 1 || \
    sudo -u postgres psql -c "CREATE USER $DB_USER WITH PASSWORD '$DB_PASS';"

sudo -u postgres psql -tc "SELECT 1 FROM pg_database WHERE datname='$DB_NAME'" | grep -q 1 || \
    sudo -u postgres psql -c "CREATE DATABASE $DB_NAME OWNER $DB_USER;"

sudo -u postgres psql -c "GRANT ALL PRIVILEGES ON DATABASE $DB_NAME TO $DB_USER;"

info "PostgreSQL: БД=$DB_NAME, USER=$DB_USER, PASS=$DB_PASS"
warn "⚠️  Збережи пароль БД! Він знадобиться для .env"

# ── 7. .env файл ──────────────────────────────────────────────────────────────
if [[ ! -f "$APP_DIR/.env" ]]; then
    info "Створення .env з шаблону..."
    cp "$APP_DIR/.env.example" "$APP_DIR/.env"
    # Підставляємо DATABASE_URL
    sed -i "s|DATABASE_URL=.*|DATABASE_URL=postgresql+asyncpg://$DB_USER:$DB_PASS@localhost:5432/$DB_NAME|" \
        "$APP_DIR/.env"
    sed -i "s|WEBHOOK_BASE_URL=.*|WEBHOOK_BASE_URL=https://$DOMAIN|" "$APP_DIR/.env"
    chown "$APP_USER:$APP_USER" "$APP_DIR/.env"
    chmod 600 "$APP_DIR/.env"
    warn "⚠️  Відредагуй $APP_DIR/.env – встав токени Telegram, Meta, ClickUp!"
else
    warn ".env вже існує, пропускаємо"
fi

# ── 8. Міграції БД ────────────────────────────────────────────────────────────
info "Застосування міграцій..."
cd "$APP_DIR"
sudo -u "$APP_USER" "$APP_DIR/venv/bin/alembic" upgrade head

# ── 9. Apache конфігурація ────────────────────────────────────────────────────
info "Налаштування Apache..."
if [[ "$USE_SSL" == "true" ]]; then
    cp "$APP_DIR/deploy/apache/agency_bot.conf" /etc/apache2/sites-available/agency_bot.conf
    sed -i "s/your-domain.com/$DOMAIN/g" /etc/apache2/sites-available/agency_bot.conf
else
    cp "$APP_DIR/deploy/apache/agency_bot_nossl.conf" /etc/apache2/sites-available/agency_bot.conf
    sed -i "s/your-domain.com/$DOMAIN/g" /etc/apache2/sites-available/agency_bot.conf
fi

a2dissite 000-default.conf 2>/dev/null || true
a2ensite agency_bot.conf
apache2ctl configtest && systemctl reload apache2

# ── 10. systemd сервіс ────────────────────────────────────────────────────────
info "Налаштування systemd сервісу..."
cp "$APP_DIR/deploy/systemd/agency_bot.service" /etc/systemd/system/agency_bot.service
systemctl daemon-reload
systemctl enable agency_bot
systemctl start agency_bot

# ── 11. SSL через Certbot (опціонально) ──────────────────────────────────────
if [[ "$USE_SSL" == "true" ]]; then
    info "Отримання SSL сертифікату через Certbot..."
    certbot --apache -d "$DOMAIN" --non-interactive --agree-tos \
        --email "admin@$DOMAIN" --redirect || \
        warn "Certbot не вдався – перевір DNS та повтори: certbot --apache -d $DOMAIN"
fi

# ── Фінальний статус ──────────────────────────────────────────────────────────
echo ""
echo -e "${GREEN}══════════════════════════════════════════════════════${NC}"
echo -e "${GREEN}  Agency Bot успішно встановлено!${NC}"
echo -e "${GREEN}══════════════════════════════════════════════════════${NC}"
echo ""
echo "  Сервіс:   systemctl status agency_bot"
echo "  Логи:     journalctl -u agency_bot -f"
echo "            tail -f /var/log/agency_bot/error.log"
echo "  API docs: http://$DOMAIN/docs"
echo ""
echo -e "${YELLOW}  Наступні кроки:${NC}"
echo "  1. Відредагуй $APP_DIR/.env (токени Telegram/Meta/ClickUp)"
echo "  2. sudo systemctl restart agency_bot"
if [[ "$USE_SSL" == "false" ]]; then
    echo "  3. Після налаштування DNS: sudo certbot --apache -d $DOMAIN"
fi
echo ""
