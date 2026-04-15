"""
Telegram bot via aiogram 3.x.

Conversation states:
  MAIN_MENU           – show the 4 action buttons
  AWAITING_AUTH_NAME  – ask full name during authorization
  AWAITING_AUTH_EMAIL – ask email
  AWAITING_QUESTION   – collect free-text question
  AWAITING_CONSULTING_BRIEF  – collect consulting brief
  AWAITING_DIGITAL_BRIEF     – collect digital management brief
"""

import logging
from enum import auto, IntEnum

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import CommandStart, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from app.config import settings
from app.database import (
    AsyncSessionLocal,
    Platform,
    RequestType,
)
from app.handlers.contact_service import (
    authorize_contact,
    create_request,
    get_or_create_contact,
    log_interaction,
)
from app.integrations.clickup import clickup

logger = logging.getLogger(__name__)

# ── FSM states ────────────────────────────────────────────────────────────────

class AuthFlow(StatesGroup):
    awaiting_name = State()
    awaiting_email = State()
    awaiting_phone = State()
    awaiting_company = State()


class QuestionFlow(StatesGroup):
    awaiting_question = State()


class ConsultingFlow(StatesGroup):
    awaiting_brief = State()


class DigitalFlow(StatesGroup):
    awaiting_brief = State()


# ── Keyboard helpers ──────────────────────────────────────────────────────────

MAIN_MENU_KB = InlineKeyboardMarkup(
    inline_keyboard=[
        [InlineKeyboardButton(text="🔑 Авторизуватися", callback_data="action:authorize")],
        [InlineKeyboardButton(text="❓ Задати безкоштовне питання", callback_data="action:free_question")],
        [InlineKeyboardButton(text="📊 Замовити консалтинг", callback_data="action:consulting")],
        [InlineKeyboardButton(text="📱 Замовити управління діджитал каналами", callback_data="action:digital_management")],
    ]
)

CANCEL_KB = InlineKeyboardMarkup(
    inline_keyboard=[
        [InlineKeyboardButton(text="❌ Скасувати", callback_data="action:cancel")],
    ]
)

SKIP_KB = InlineKeyboardMarkup(
    inline_keyboard=[
        [InlineKeyboardButton(text="⏩ Пропустити", callback_data="action:skip")],
        [InlineKeyboardButton(text="❌ Скасувати", callback_data="action:cancel")],
    ]
)

# ── Router ────────────────────────────────────────────────────────────────────

router = Router()

WELCOME_TEXT = (
    "👋 Вітаємо в Agency Bot!\n\n"
    "Оберіть дію з меню нижче:"
)


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    async with AsyncSessionLocal() as db:
        tg_user = message.from_user
        contact, is_new = await get_or_create_contact(
            db=db,
            platform=Platform.TELEGRAM,
            platform_user_id=str(tg_user.id),
            first_name=tg_user.first_name,
            last_name=tg_user.last_name,
            username=tg_user.username,
        )
        await log_interaction(db, contact, "/start", "inbound", {"message_id": message.message_id})

        greeting = (
            f"Вітаємо, {contact.display_name()}! Радий бачити вас знову.\n\n"
            if not is_new
            else WELCOME_TEXT
        )
    await message.answer(greeting + "\nОберіть дію:", reply_markup=MAIN_MENU_KB)


@router.message(Command("menu"))
async def cmd_menu(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Головне меню:", reply_markup=MAIN_MENU_KB)


# ── Cancel ────────────────────────────────────────────────────────────────────

@router.callback_query(F.data == "action:cancel")
async def cb_cancel(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await cb.message.edit_text("Скасовано. Повертаємось до меню.")
    await cb.message.answer("Головне меню:", reply_markup=MAIN_MENU_KB)
    await cb.answer()


@router.callback_query(F.data == "action:skip")
async def cb_skip(cb: CallbackQuery, state: FSMContext) -> None:
    current_state = await state.get_state()

    if current_state == AuthFlow.awaiting_phone:
        await state.set_state(AuthFlow.awaiting_company)
        await cb.message.edit_text(
            "Введіть назву вашої компанії (або пропустіть):", reply_markup=SKIP_KB
        )
    elif current_state == AuthFlow.awaiting_company:
        await _finish_auth(cb.message, state, phone=None, company=None)
    else:
        await state.clear()
        await cb.message.edit_text("Повертаємось до меню.")
        await cb.message.answer("Головне меню:", reply_markup=MAIN_MENU_KB)

    await cb.answer()


# ── AUTHORIZE flow ────────────────────────────────────────────────────────────

@router.callback_query(F.data == "action:authorize")
async def cb_authorize(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AuthFlow.awaiting_name)
    await cb.message.edit_text(
        "📝 Авторизація\n\nВведіть ваше ім'я та прізвище:",
        reply_markup=CANCEL_KB,
    )
    await cb.answer()


@router.message(AuthFlow.awaiting_name)
async def auth_name(message: Message, state: FSMContext) -> None:
    name_parts = message.text.strip().split(maxsplit=1)
    await state.update_data(
        first_name=name_parts[0],
        last_name=name_parts[1] if len(name_parts) > 1 else None,
    )
    await state.set_state(AuthFlow.awaiting_email)
    await message.answer("✉️ Введіть ваш email:", reply_markup=CANCEL_KB)


@router.message(AuthFlow.awaiting_email)
async def auth_email(message: Message, state: FSMContext) -> None:
    await state.update_data(email=message.text.strip())
    await state.set_state(AuthFlow.awaiting_phone)
    await message.answer(
        "📞 Введіть номер телефону (або пропустіть):", reply_markup=SKIP_KB
    )


@router.message(AuthFlow.awaiting_phone)
async def auth_phone(message: Message, state: FSMContext) -> None:
    await state.update_data(phone=message.text.strip())
    await state.set_state(AuthFlow.awaiting_company)
    await message.answer(
        "🏢 Введіть назву вашої компанії (або пропустіть):", reply_markup=SKIP_KB
    )


@router.message(AuthFlow.awaiting_company)
async def auth_company(message: Message, state: FSMContext) -> None:
    await _finish_auth(message, state, company=message.text.strip())


async def _finish_auth(
    message: Message,
    state: FSMContext,
    phone: str | None = None,
    company: str | None = None,
) -> None:
    data = await state.get_data()
    await state.clear()

    tg_user = message.from_user if hasattr(message, "from_user") else None
    user_id = tg_user.id if tg_user else data.get("user_id")

    async with AsyncSessionLocal() as db:
        contact, _ = await get_or_create_contact(
            db=db,
            platform=Platform.TELEGRAM,
            platform_user_id=str(user_id),
        )
        contact = await authorize_contact(
            db=db,
            contact=contact,
            phone=data.get("phone") or phone,
            email=data.get("email"),
            company=data.get("company") or company,
            first_name=data.get("first_name"),
            last_name=data.get("last_name"),
        )
        req = await create_request(db, contact, RequestType.AUTHORIZATION)
        await log_interaction(db, contact, "Authorization completed", "inbound")

        # Push to ClickUp
        try:
            task = await clickup.create_contact_task(contact)
            if task:
                contact.clickup_contact_task_id = task.get("id")
                await db.commit()
        except Exception as exc:
            logger.warning("ClickUp contact sync failed: %s", exc)

    await message.answer(
        f"✅ Дякуємо, {contact.display_name()}! Ви успішно авторизовані.\n"
        "Наш менеджер отримав ваші дані і незабаром зв'яжеться з вами.",
        reply_markup=MAIN_MENU_KB,
    )


# ── FREE QUESTION flow ────────────────────────────────────────────────────────

@router.callback_query(F.data == "action:free_question")
async def cb_free_question(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(QuestionFlow.awaiting_question)
    await cb.message.edit_text(
        "❓ Безкоштовне питання\n\n"
        "Напишіть ваше питання і ми підготуємо відповідь протягом 24 годин:",
        reply_markup=CANCEL_KB,
    )
    await cb.answer()


@router.message(QuestionFlow.awaiting_question)
async def receive_question(message: Message, state: FSMContext) -> None:
    question_text = message.text.strip()
    await state.clear()
    tg_user = message.from_user

    async with AsyncSessionLocal() as db:
        contact, _ = await get_or_create_contact(
            db=db,
            platform=Platform.TELEGRAM,
            platform_user_id=str(tg_user.id),
            first_name=tg_user.first_name,
            last_name=tg_user.last_name,
            username=tg_user.username,
        )
        req = await create_request(db, contact, RequestType.FREE_QUESTION, body=question_text)
        await log_interaction(db, contact, question_text, "inbound", {"request_id": req.id})

        try:
            task = await clickup.create_request_task(contact, req)
            if task:
                req.clickup_task_id = task.get("id")
                req.clickup_task_url = task.get("url")
                await db.commit()
        except Exception as exc:
            logger.warning("ClickUp task creation failed: %s", exc)

    await message.answer(
        "✅ Ваше питання прийнято!\n"
        "Ми надамо відповідь протягом 24 годин. Дякуємо за звернення!",
        reply_markup=MAIN_MENU_KB,
    )


# ── CONSULTING flow ───────────────────────────────────────────────────────────

@router.callback_query(F.data == "action:consulting")
async def cb_consulting(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(ConsultingFlow.awaiting_brief)
    await cb.message.edit_text(
        "📊 Замовлення консалтингу\n\n"
        "Опишіть вашу задачу або сферу, в якій потрібна консультація:",
        reply_markup=CANCEL_KB,
    )
    await cb.answer()


@router.message(ConsultingFlow.awaiting_brief)
async def receive_consulting_brief(message: Message, state: FSMContext) -> None:
    brief = message.text.strip()
    await state.clear()
    tg_user = message.from_user

    async with AsyncSessionLocal() as db:
        contact, _ = await get_or_create_contact(
            db=db,
            platform=Platform.TELEGRAM,
            platform_user_id=str(tg_user.id),
            first_name=tg_user.first_name,
            last_name=tg_user.last_name,
            username=tg_user.username,
        )
        req = await create_request(db, contact, RequestType.CONSULTING, body=brief)
        await log_interaction(db, contact, brief, "inbound", {"request_id": req.id})

        try:
            task = await clickup.create_request_task(contact, req)
            if task:
                req.clickup_task_id = task.get("id")
                req.clickup_task_url = task.get("url")
                await db.commit()
        except Exception as exc:
            logger.warning("ClickUp task creation failed: %s", exc)

    await message.answer(
        "✅ Заявку на консалтинг прийнято!\n"
        "Наш менеджер зв'яжеться з вами найближчим часом для уточнення деталей.",
        reply_markup=MAIN_MENU_KB,
    )


# ── DIGITAL MANAGEMENT flow ───────────────────────────────────────────────────

@router.callback_query(F.data == "action:digital_management")
async def cb_digital(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(DigitalFlow.awaiting_brief)
    await cb.message.edit_text(
        "📱 Управління діджитал каналами\n\n"
        "Розкажіть про ваш бізнес та які канали потребують управління "
        "(Instagram, Telegram, Threads, Facebook тощо):",
        reply_markup=CANCEL_KB,
    )
    await cb.answer()


@router.message(DigitalFlow.awaiting_brief)
async def receive_digital_brief(message: Message, state: FSMContext) -> None:
    brief = message.text.strip()
    await state.clear()
    tg_user = message.from_user

    async with AsyncSessionLocal() as db:
        contact, _ = await get_or_create_contact(
            db=db,
            platform=Platform.TELEGRAM,
            platform_user_id=str(tg_user.id),
            first_name=tg_user.first_name,
            last_name=tg_user.last_name,
            username=tg_user.username,
        )
        req = await create_request(db, contact, RequestType.DIGITAL_MANAGEMENT, body=brief)
        await log_interaction(db, contact, brief, "inbound", {"request_id": req.id})

        try:
            task = await clickup.create_request_task(contact, req)
            if task:
                req.clickup_task_id = task.get("id")
                req.clickup_task_url = task.get("url")
                await db.commit()
        except Exception as exc:
            logger.warning("ClickUp task creation failed: %s", exc)

    await message.answer(
        "✅ Заявку на управління діджитал каналами прийнято!\n"
        "Ми підготуємо персоналізовану пропозицію та зв'яжемося з вами найближчим часом.",
        reply_markup=MAIN_MENU_KB,
    )


# ── Fallback ──────────────────────────────────────────────────────────────────

@router.message()
async def fallback(message: Message, state: FSMContext) -> None:
    current = await state.get_state()
    if current:
        # User is mid-flow but sent something unexpected – re-prompt
        return

    tg_user = message.from_user
    async with AsyncSessionLocal() as db:
        contact, _ = await get_or_create_contact(
            db=db,
            platform=Platform.TELEGRAM,
            platform_user_id=str(tg_user.id),
            first_name=tg_user.first_name,
            last_name=tg_user.last_name,
            username=tg_user.username,
        )
        await log_interaction(db, contact, message.text or "", "inbound")

    await message.answer(
        "Оберіть дію з меню нижче:",
        reply_markup=MAIN_MENU_KB,
    )


# ── Bot/Dispatcher factory ────────────────────────────────────────────────────

def create_bot() -> Bot:
    return Bot(token=settings.telegram_bot_token)


def create_dispatcher() -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)
    return dp
