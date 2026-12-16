"""Webinar anketasi: botga kirgan har bir odamdan ism → telefon → viloyat so'raladi,
to'ldirilgan anketa darhol barcha adminlarga yuboriladi."""
import html
import logging
import re

from aiogram import Bot, F, Router
from aiogram.filters import BaseFilter, CommandStart, Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, Message,
                           ReplyKeyboardMarkup, ReplyKeyboardRemove)

from database import db
from keyboards import get_main_keyboard

logger = logging.getLogger(__name__)
registration_router = Router()

WELCOME = ("🌿 <b>Bunyodkor Oila Webinariga xush kelibsiz!</b>\n\n"
           "Ro'yxatdan o'tish uchun bir nechta qisqa savolga javob bering.\n\n"
           "✍️ Iltimos, <b>ismingizni</b> kiriting:")
ASK_PHONE = ("📱 Rahmat, <b>{name}</b>!\n\n"
             "Endi <b>telefon raqamingizni</b> yuboring — pastdagi «📱 Raqamni yuborish» tugmasini bosing "
             "yoki raqamni yozing (masalan: <code>+998 90 123 45 67</code>):")
ASK_REGION = "📍 <b>Qaysi viloyatdan</b> kuzatyapsiz? Pastdan tanlang yoki yozing:"
DONE = ("✅ <b>Ro'yxatdan o'tdingiz!</b>\n\n"
        "Webinar havolasi va barcha yangiliklar shu bot orqali yuboriladi. Botni o'chirib qo'ymang 🙏")

REGIONS = (
    "Toshkent shahri", "Toshkent viloyati", "Andijon", "Buxoro", "Farg'ona", "Jizzax",
    "Xorazm", "Namangan", "Navoiy", "Qashqadaryo", "Qoraqalpog'iston", "Samarqand",
    "Sirdaryo", "Surxondaryo", "🌍 Chet eldan",
)


class RegState(StatesGroup):
    name = State()
    phone = State()
    region = State()


class NotRegistered(BaseFilter):
    """Anketa to'ldirmagan oddiy foydalanuvchi (adminlar va ustozlar so'ralmaydi)."""

    async def __call__(self, message: Message) -> bool:
        if message.chat.type != "private" or message.from_user is None:
            return False
        uid = message.from_user.id
        if await db.is_registered(uid):
            return False
        return not (await db.is_admin(uid) or await db.is_teacher(uid))


def phone_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="📱 Raqamni yuborish", request_contact=True)]],
        resize_keyboard=True, one_time_keyboard=True)


def region_keyboard() -> ReplyKeyboardMarkup:
    rows, row = [], []
    for r in REGIONS:
        row.append(KeyboardButton(text=r))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True, one_time_keyboard=True)


def clean_phone(raw: str) -> str | None:
    """+998XXXXXXXXX ko'rinishiga keltiradi; noto'g'ri bo'lsa None."""
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) == 9:
        digits = "998" + digits
    if 10 <= len(digits) <= 15:
        return "+" + digits
    return None


def clean_name(raw: str | None) -> str | None:
    name = " ".join((raw or "").split())
    if not (2 <= len(name) <= 64) or name.startswith("/") or not any(ch.isalpha() for ch in name):
        return None
    return name


def anketa_text(user, name: str, phone: str, region: str, number: int | None = None) -> str:
    uname = f"@{html.escape(user.username)}" if user.username else "—"
    head = f"📝 <b>YANGI ANKETA</b>" + (f" (#{number})" if number else "")
    return (f"{head}\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"👤 <b>Ism:</b> {html.escape(name)}\n"
            f"📱 <b>Telefon:</b> {html.escape(phone)}\n"
            f"📍 <b>Viloyat:</b> {html.escape(region)}\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"🌐 <b>Username:</b> {uname}\n"
            f"🆔 <b>Telegram ID:</b> <code>{user.id}</code>\n"
            f"<a href=\"tg://user?id={user.id}\">🔗 Profilga o'tish</a>")


def anketa_keyboard(user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✉️ Xabar yozish", callback_data=f"bc_to_{user_id}")]])


async def start_registration(message: Message, state: FSMContext):
    await state.clear()
    await state.set_state(RegState.name)
    await message.answer(WELCOME, reply_markup=ReplyKeyboardRemove(), parse_mode="HTML")


@registration_router.message(CommandStart(), NotRegistered())
async def reg_on_start(message: Message, state: FSMContext):
    user = message.from_user
    await db.add_or_update_user(telegram_id=user.id, username=user.username,
                                first_name=user.first_name, last_name=user.last_name)
    await start_registration(message, state)


@registration_router.message(Command("anketa"))
async def reg_again(message: Message, state: FSMContext):
    """Anketani qayta to'ldirish (adminlar sinab ko'rishi uchun ham)."""
    if message.chat.type != "private":
        return
    await start_registration(message, state)


@registration_router.message(RegState.name)
async def reg_name(message: Message, state: FSMContext):
    name = clean_name(message.text)
    if not name:
        await message.answer("Iltimos, ismingizni matn ko'rinishida yozing (masalan: <b>Dilnoza</b>).",
                             parse_mode="HTML")
        return
    await state.update_data(name=name)
    await state.set_state(RegState.phone)
    await message.answer(ASK_PHONE.format(name=html.escape(name)), reply_markup=phone_keyboard(),
                         parse_mode="HTML")


@registration_router.message(RegState.phone)
async def reg_phone(message: Message, state: FSMContext):
    raw = message.contact.phone_number if message.contact else message.text
    phone = clean_phone(raw)
    if not phone:
        await message.answer("Raqam noto'g'ri ko'rinadi. «📱 Raqamni yuborish» tugmasini bosing yoki "
                             "to'liq yozing: <code>+998 90 123 45 67</code>",
                             reply_markup=phone_keyboard(), parse_mode="HTML")
        return
    await state.update_data(phone=phone)
    await state.set_state(RegState.region)
    await message.answer(ASK_REGION, reply_markup=region_keyboard(), parse_mode="HTML")


@registration_router.message(RegState.region)
async def reg_region(message: Message, state: FSMContext, bot: Bot):
    region = " ".join((message.text or "").split())
    if not (2 <= len(region) <= 64) or region.startswith("/"):
        await message.answer("Iltimos, viloyatni pastdagi tugmalardan tanlang.", reply_markup=region_keyboard())
        return
    data = await state.get_data()
    await state.clear()
    user = message.from_user
    await db.add_or_update_user(telegram_id=user.id, username=user.username,
                                first_name=user.first_name, last_name=user.last_name)
    await db.save_registration(user.id, data["name"], data["phone"], region)
    is_admin = await db.is_admin(user.id)
    is_teacher = await db.is_teacher(user.id)
    await message.answer(DONE, reply_markup=get_main_keyboard(is_admin=is_admin, is_teacher=is_teacher),
                         parse_mode="HTML")

    number = (await db.get_stats()).get("registered_users")
    text = anketa_text(user, data["name"], data["phone"], region, number)
    for admin in await db.get_all_admins():
        try:
            await bot.send_message(admin["telegram_id"], text, parse_mode="HTML",
                                   reply_markup=anketa_keyboard(user.id))
        except Exception as e:
            logger.warning("Anketa could not reach admin %s: %s", admin["telegram_id"], e)


@registration_router.message(StateFilter(None), NotRegistered())
async def reg_required(message: Message, state: FSMContext):
    """Anketa to'ldirilmagan bo'lsa — avval ro'yxatdan o'tish."""
    user = message.from_user
    await db.add_or_update_user(telegram_id=user.id, username=user.username,
                                first_name=user.first_name, last_name=user.last_name)
    await start_registration(message, state)
