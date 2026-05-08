#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────
# deploy.sh – оновлення Agency Bot на сервері (нульовий downtime)
#
# Запуск:
#   sudo bash /var/www/agency_bot/deploy/scripts/deploy.sh
#   # або з іншої гілки:
#   sudo bash /var/www/agency_bot/deploy/scripts/deploy.sh main
# ──────────────────────────────────────────────────────────────────────────────
set -euo pipefail

APP_DIR="/var/www/agency_bot"
APP_USER="www-data"
BRANCH="${1:-claude/multi-platform-chatbot-TR243}"

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; NC='\033[0m'
info()  { echo -e "${GREEN}[$(date +%T)]${NC} $*"; }
warn()  { echo -e "${YELLOW}[$(date +%T) WARN]${NC} $*"; }
error() { echo -e "${RED}[$(date +%T) ERROR]${NC} $*"; exit 1; }

[[ $EUID -ne 0 ]] && error "Запускай від root: sudo bash $0"

cd "$APP_DIR"

# ── 1. Отримати останні зміни ─────────────────────────────────────────────────
info "Git pull: гілка $BRANCH..."
sudo -u "$APP_USER" git fetch origin
sudo -u "$APP_USER" git checkout "$BRANCH"
sudo -u "$APP_USER" git reset --hard "origin/$BRANCH"

# ── 2. Оновити залежності (тільки якщо requirements.txt змінився) ─────────────
if git diff HEAD~1 --name-only 2>/dev/null | grep -q "requirements.txt"; then
    info "requirements.txt змінився – оновлення pip залежностей..."
    sudo -u "$APP_USER" "$APP_DIR/venv/bin/pip" install --quiet -r requirements.txt
else
    info "requirements.txt не змінився, пропускаємо pip install"
fi

# ── 3. Застосувати нові міграції ──────────────────────────────────────────────
info "Застосування міграцій Alembic..."
sudo -u "$APP_USER" "$APP_DIR/venv/bin/alembic" upgrade head

# ── 4. Перезапуск сервісу (graceful reload через gunicorn HUP) ────────────────
info "Graceful reload gunicorn..."
if systemctl is-active --quiet agency_bot; then
    systemctl reload agency_bot || systemctl restart agency_bot
else
    systemctl start agency_bot
fi

# ── 5. Перевірка здоров'я ─────────────────────────────────────────────────────
info "Перевірка /health endpoint..."
sleep 2
HTTP_CODE=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8000/health || echo "000")

if [[ "$HTTP_CODE" == "200" ]]; then
    echo ""
    echo -e "${GREEN}✅ Deploy успішний! HTTP 200 /health${NC}"
else
    warn "Health check повернув HTTP $HTTP_CODE"
    warn "Перевір логи: journalctl -u agency_bot -n 50"
    exit 1
fi

# ── 6. Reload Apache (якщо конфіг змінився) ──────────────────────────────────
if git diff HEAD~1 --name-only 2>/dev/null | grep -q "deploy/apache/"; then
    info "Apache конфіг змінився – перезавантаження Apache..."
    apache2ctl configtest && systemctl reload apache2
fi

info "Done. Поточна версія: $(git log -1 --format='%h %s')"
