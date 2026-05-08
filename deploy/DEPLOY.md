# Розгортання Agency Bot на Apache-сервері (Ubuntu 22.04 / Debian 12)

## Схема роботи

```
Internet → Apache :443 (SSL) → proxy → gunicorn :8000 → FastAPI app
                                            ↓
                                       PostgreSQL
                                            ↓
                                        ClickUp API
```

---

## Вимоги до сервера

| | Мінімум | Рекомендовано |
|---|---|---|
| CPU | 1 vCPU | 2 vCPU |
| RAM | 512 MB | 1 GB |
| Disk | 5 GB | 20 GB |
| OS | Ubuntu 22.04 LTS | Ubuntu 22.04 LTS |
| Python | 3.12+ | 3.12+ |
| Відкриті порти | 80, 443 | 80, 443 |

---

## Перше розгортання (з нуля)

### Крок 1 – Вказати домен та налаштувати DNS

Вкажи A-запис домену → IP сервера і дочекайся поширення (зазвичай 5–30 хвилин).

### Крок 2 – Запустити setup.sh

```bash
# Завантажити скрипт прямо на сервер
curl -o setup.sh https://raw.githubusercontent.com/b4k-cpu/agency_bot/\
claude/multi-platform-chatbot-TR243/deploy/scripts/setup.sh

# Відредагуй змінні у верхній частині скрипта:
#   DOMAIN="your-domain.com"
#   USE_SSL=true        (або false для тестування без SSL)
nano setup.sh

sudo bash setup.sh
```

### Крок 3 – Заповнити токени

```bash
sudo nano /var/www/agency_bot/.env
# Заповни: TELEGRAM_BOT_TOKEN, META_*, CLICKUP_*
# Збережи та вийди (Ctrl+O, Ctrl+X)

sudo systemctl restart agency_bot
```

### Крок 4 – Перевірити

```bash
# Статус сервісу
sudo systemctl status agency_bot

# Логи в реальному часі
sudo journalctl -u agency_bot -f

# Health check
curl https://your-domain.com/health

# Swagger API docs
# Відкрий у браузері: https://your-domain.com/docs
```

---

## Налаштування вебхуків

### Telegram

Telegram webhook встановлюється **автоматично** при запуску застосунку.  
Перевір: `https://api.telegram.org/bot<TOKEN>/getWebhookInfo`

### Instagram Direct

1. Зайди: developers.facebook.com → Твій App → Webhooks
2. Підпишись на продукт **Instagram**
3. Callback URL: `https://your-domain.com/webhooks/instagram`
4. Verify Token: значення `META_VERIFY_TOKEN` з `.env`
5. Підпишись на поля: `messages`, `messaging_postbacks`

### Threads

1. developers.facebook.com → Твій App → Webhooks
2. Підпишись на продукт **Threads**
3. Callback URL: `https://your-domain.com/webhooks/threads`
4. Verify Token: те саме `META_VERIFY_TOKEN`
5. Підпишись на поля: `threads_mention`, `threads_reply`

---

## Оновлення (після перших змін у коді)

```bash
sudo bash /var/www/agency_bot/deploy/scripts/deploy.sh
```

Скрипт:
- робить `git pull`
- оновлює pip якщо змінились залежності
- застосовує нові міграції
- робить graceful reload gunicorn (нульовий downtime)
- перевіряє `/health`

---

## Налаштування ClickUp (опціонально)

### Автоматичне створення задач

Задачі створюються автоматично при кожному новому запиті через бота.

### Зворотна синхронізація статусів (ClickUp → бот)

1. ClickUp → Space Settings → Automations → Create Automation
2. Тригер: "Task status changes"
3. Дія: "Send a webhook" → `https://your-domain.com/api/clickup/webhook`
4. Method: POST

---

## Резервне копіювання БД

```bash
# Ручний бекап
sudo bash /var/www/agency_bot/deploy/scripts/backup.sh

# Автоматичний (щоденно о 03:00)
echo "0 3 * * * root /var/www/agency_bot/deploy/scripts/backup.sh \
  >> /var/log/agency_bot/backup.log 2>&1" | sudo tee /etc/cron.d/agency_bot_backup
```

Бекапи зберігаються в `/var/backups/agency_bot/` (14 днів).

---

## Корисні команди

```bash
# Перезапуск сервісу
sudo systemctl restart agency_bot

# Перегляд логів (останні 100 рядків)
sudo journalctl -u agency_bot -n 100

# Логи Apache
sudo tail -f /var/log/apache2/agency_bot_error.log

# Логи gunicorn
sudo tail -f /var/log/agency_bot/error.log

# Перевірка конфігу Apache
sudo apache2ctl configtest

# Поновлення SSL сертифікату (автоматично через cron, але можна вручну)
sudo certbot renew

# Перегляд контактів через API
curl https://your-domain.com/api/contacts | python3 -m json.tool

# Перегляд нових заявок
curl "https://your-domain.com/api/requests?status=new" | python3 -m json.tool
```

---

## Файлова структура на сервері

```
/var/www/agency_bot/        – код застосунку
├── .env                    – секрети (chmod 600)
├── venv/                   – Python virtualenv
└── ...

/var/log/agency_bot/        – логи gunicorn
/var/backups/agency_bot/    – дампи PostgreSQL

/etc/systemd/system/agency_bot.service   – systemd unit
/etc/apache2/sites-enabled/agency_bot.conf – Apache vhost
```
