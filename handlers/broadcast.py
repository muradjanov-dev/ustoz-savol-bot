"""Admin: bitta odamga yoki hammaga istalgan turdagi xabar(lar) yuborish.

Admin bir nechta xabarni ketma-ket yuboradi (matn, rasm, video, ovoz, audio, fayl,
stiker, dumaloq video, albom, boshqa joydan forward qilingan xabar) → «✅ Tayyor» →
«📋 Nusxa (bot nomidan)» yoki «↪️ Forward» tanlaydi. Xabarlar bitta so'rov bilan
(copy_messages / forward_messages) yuboriladi — albomlar albom bo'lib qoladi.
Hammaga yuborish fonda ishlaydi, admin oxirida hisobot oladi."""
import asyncio
import csv
import html
import io
import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (BufferedInputFile, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup,
                           KeyboardButton, Message, ReplyKeyboardMarkup)

from database import db
from keyboards import get_main_keyboard

logger = logging.getLogger(__name__)
broadcast_router = Router()

MAX_MESSAGES = 100          # Telegram copy_messages/forward_messages chegarasi
SEND_DELAY = 0.05           # ~20 ta odam/soniya — Telegram limitidan past
BTN_DONE = "✅ Tayyor"
BTN_CANCEL = "❌ Bekor qilish"

# Yig'ilgan xabarlar: admin chat → message_id lar. FSM emas, chunki albom rasmlari
# bir vaqtda keladi va get_data/update_data orasida bir-birini yo'qotib qo'yadi.
_collected: dict[int, list[int]] = {}
_last_group: dict[int, str | None] = {}


class BroadcastState(StatesGroup):
    target = State()        # bitta odam: ID / @username / telefon kutilmoqda
    collect = State()       # yuboriladigan xabarlar yig'ilmoqda


def collect_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=BTN_DONE), KeyboardButton(text=BTN_CANCEL)]],
                               resize_keyboard=True)


def menu_inline(total: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"👥 Hammaga ({total} ta)", callback_data="bc_all")],
        [InlineKeyboardButton(text="👤 Bitta odamga", callback_data="bc_one")],
        [InlineKeyboardButton(text="📥 Anketalar (Excel uchun CSV)", callback_data="bc_csv")],
        [InlineKeyboardButton(text="⬅️ Orqaga", callback_data="adm_back_main")],
    ])


def mode_inline() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📋 Nusxa (bot nomidan)", callback_data="bc_go_copy")],
        [InlineKeyboardButton(text="↪️ Forward qilib", callback_data="bc_go_fwd")],
        [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="bc_abort")],
    ])


async def _back_to_menu(message: Message, state: FSMContext, text: str):
    await state.clear()
    uid = message.chat.id
    await message.answer(text, reply_markup=get_main_keyboard(is_admin=await db.is_admin(uid),
                                                              is_teacher=await db.is_teacher(uid)))


async def _start_collect(message: Message, state: FSMContext, target: int | None, label: str):
    await state.set_state(BroadcastState.collect)
    await state.update_data(target=target, label=label)
    _collected[message.chat.id] = []
    _last_group.pop(message.chat.id, None)
    await message.answer(
        f"📨 <b>Kimga:</b> {label}\n\n"
        "Yubormoqchi bo'lgan xabarlaringizni shu yerga yuboring — <b>bir nechta</b> bo'lishi mumkin: "
        "matn, rasm, video, ovozli xabar, audio, fayl, albom yoki boshqa joydan forward qilingan xabar.\n\n"
        f"Hammasini yuborgach «{BTN_DONE}» ni bosing.",
        reply_markup=collect_keyboard(), parse_mode="HTML")


# ───────────── menyu ─────────────

@broadcast_router.callback_query(F.data == "adm_broadcast")
async def cb_menu(callback: CallbackQuery, state: FSMContext):
    if not await db.is_admin(callback.from_user.id):
        await callback.answer("Ruxsat berilmagan.", show_alert=True)
        return
    await state.clear()
    total = len(await db.get_all_user_ids())
    await callback.message.edit_text("📢 <b>Xabar yuborish</b>\n\nKimga yuboramiz?",
                                     reply_markup=menu_inline(total), parse_mode="HTML")
    await callback.answer()


@broadcast_router.callback_query(F.data == "bc_all")
async def cb_all(callback: CallbackQuery, state: FSMContext):
    if not await db.is_admin(callback.from_user.id):
        await callback.answer("Ruxsat berilmagan.", show_alert=True)
        return
    await callback.answer()
    total = len(await db.get_all_user_ids())
    await _start_collect(callback.message, state, None, f"👥 hammaga ({total} ta foydalanuvchi)")


@broadcast_router.callback_query(F.data == "bc_one")
async def cb_one(callback: CallbackQuery, state: FSMContext):
    if not await db.is_admin(callback.from_user.id):
        await callback.answer("Ruxsat berilmagan.", show_alert=True)
        return
    await callback.answer()
    await state.set_state(BroadcastState.target)
    await callback.message.answer(
        "👤 Kimga yuboramiz? Odamning <b>Telegram ID</b>, <b>@username</b> yoki <b>telefon raqamini</b> yozing.\n\n"
        "<i>Maslahat: anketa ostidagi «✉️ Xabar yozish» tugmasi ham shu ishni qiladi.</i>",
        reply_markup=collect_keyboard(), parse_mode="HTML")


@broadcast_router.callback_query(F.data.startswith("bc_to_"))
async def cb_to_user(callback: CallbackQuery, state: FSMContext):
    if not await db.is_admin(callback.from_user.id):
        await callback.answer("Ruxsat berilmagan.", show_alert=True)
        return
    uid = int(callback.data.rsplit("_", 1)[1])
    user = await db.get_user(uid) or {"telegram_id": uid}
    await callback.answer()
    await _start_collect(callback.message, state, uid, _user_label(user))


def _user_label(user: dict) -> str:
    name = user.get("reg_name") or " ".join(filter(None, [user.get("first_name"), user.get("last_name")])) or "—"
    extra = f" · @{user['username']}" if user.get("username") else ""
    return f"👤 {html.escape(name)}{html.escape(extra)} (<code>{user['telegram_id']}</code>)"


@broadcast_router.message(BroadcastState.target)
async def got_target(message: Message, state: FSMContext):
    if message.text in (BTN_CANCEL, BTN_DONE):
        await _back_to_menu(message, state, "❌ Bekor qilindi.")
        return
    user = await db.find_user(message.text or "")
    if not user:
        await message.answer("Bunday foydalanuvchi topilmadi (u botga /start bosgan bo'lishi kerak). "
                             "ID, @username yoki telefonni qayta yozing.")
        return
    await _start_collect(message, state, int(user["telegram_id"]), _user_label(user))


# ───────────── xabarlarni yig'ish ─────────────

@broadcast_router.message(BroadcastState.collect, F.text == BTN_CANCEL)
async def collect_cancel(message: Message, state: FSMContext):
    await _back_to_menu(message, state, "❌ Xabar yuborish bekor qilindi.")


@broadcast_router.message(BroadcastState.collect, F.text == BTN_DONE)
async def collect_done(message: Message, state: FSMContext):
    data = await state.get_data()
    ids = _collected.get(message.chat.id) or []
    if not ids:
        await message.answer("Hali birorta xabar yubormadingiz. Avval xabarni yuboring, keyin «✅ Tayyor».")
        return
    await message.answer(
        f"📦 <b>{len(ids)} ta xabar</b> tayyor → {data['label']}\n\n"
        "Qanday yuboramiz?\n"
        "• <b>Nusxa</b> — bot nomidan, «Forwarded from» yozuvisiz\n"
        "• <b>Forward</b> — asl manbasi ko'rinib turadi",
        reply_markup=mode_inline(), parse_mode="HTML")


@broadcast_router.message(BroadcastState.collect)
async def collect_message(message: Message, state: FSMContext):
    chat = message.chat.id
    ids = _collected.setdefault(chat, [])
    if len(ids) >= MAX_MESSAGES:
        await message.answer(f"Bir martada ko'pi bilan {MAX_MESSAGES} ta xabar. «{BTN_DONE}» ni bosing.")
        return
    ids.append(message.message_id)
    # Albomning har bir rasmiga javob yozmaslik uchun — faqat birinchisiga
    group = message.media_group_id
    first_of_group = not group or _last_group.get(chat) != group
    _last_group[chat] = group
    if first_of_group:
        await message.reply(f"✅ Qabul qilindi. Yana yuboring yoki «{BTN_DONE}» ni bosing.")


# ───────────── yuborish ─────────────

@broadcast_router.callback_query(F.data == "bc_abort")
async def cb_abort(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    _collected.pop(callback.message.chat.id, None)
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await _back_to_menu(callback.message, state, "❌ Xabar yuborish bekor qilindi.")


@broadcast_router.callback_query(F.data.in_({"bc_go_copy", "bc_go_fwd"}))
async def cb_go(callback: CallbackQuery, state: FSMContext, bot: Bot):
    if not await db.is_admin(callback.from_user.id):
        await callback.answer("Ruxsat berilmagan.", show_alert=True)
        return
    data = await state.get_data()
    ids = sorted(_collected.pop(callback.message.chat.id, None) or [])
    if not ids:
        await callback.answer("Xabarlar topilmadi — qaytadan boshlang.", show_alert=True)
        return
    forward = callback.data == "bc_go_fwd"
    admin_chat = callback.message.chat.id
    target = data.get("target")
    await callback.answer()
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await _back_to_menu(callback.message, state, "⏳ Yuborilmoqda…")

    if target:
        ok, err = await send_batch(bot, target, admin_chat, ids, forward)
        await bot.send_message(admin_chat, "✅ Yetkazildi." if ok else f"⚠️ Yetkazilmadi: {html.escape(err)}")
        return
    users = await db.get_all_user_ids()
    asyncio.create_task(run_broadcast(bot, admin_chat, users, ids, forward))


async def send_batch(bot: Bot, chat_id: int, from_chat: int, ids: list[int], forward: bool) -> tuple[bool, str]:
    for attempt in range(3):
        try:
            if forward:
                await bot.forward_messages(chat_id=chat_id, from_chat_id=from_chat, message_ids=ids)
            else:
                await bot.copy_messages(chat_id=chat_id, from_chat_id=from_chat, message_ids=ids)
            return True, ""
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
        except TelegramForbiddenError:
            return False, "botni bloklagan"
        except TelegramBadRequest as e:
            return False, e.message
        except Exception as e:
            logger.warning("Broadcast to %s failed: %s", chat_id, e)
            return False, str(e)
    return False, "Telegram cheklovi"


async def run_broadcast(bot: Bot, admin_chat: int, users: list[int], ids: list[int], forward: bool):
    total = len(users)
    status = await bot.send_message(admin_chat, f"📢 Yuborish boshlandi: 0 / {total}")
    sent = blocked = failed = 0
    for i, uid in enumerate(users, 1):
        ok, err = await send_batch(bot, uid, admin_chat, ids, forward)
        if ok:
            sent += 1
        elif err == "botni bloklagan":
            blocked += 1
        else:
            failed += 1
        if i % 50 == 0:
            try:
                await status.edit_text(f"📢 Yuborilmoqda: {i} / {total}")
            except Exception:
                pass
        await asyncio.sleep(SEND_DELAY)
    report = (f"📢 <b>Xabar yuborish tugadi</b>\n\n"
              f"✅ Yetkazildi: <b>{sent}</b>\n"
              f"🚫 Botni bloklagan: {blocked}\n"
              f"⚠️ Boshqa xato: {failed}\n"
              f"👥 Jami: {total}")
    try:
        await status.edit_text(report, parse_mode="HTML")
    except Exception:
        await bot.send_message(admin_chat, report, parse_mode="HTML")


# ───────────── anketalar fayli ─────────────

@broadcast_router.callback_query(F.data == "bc_csv")
async def cb_csv(callback: CallbackQuery):
    if not await db.is_admin(callback.from_user.id):
        await callback.answer("Ruxsat berilmagan.", show_alert=True)
        return
    rows = await db.get_registrations()
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["#", "Ism", "Telefon", "Viloyat", "Username", "Telegram ID", "Sana"])
    for n, r in enumerate(rows, 1):
        w.writerow([n, r.get("reg_name") or "", r.get("phone") or "", r.get("region") or "",
                    f"@{r['username']}" if r.get("username") else "", r["telegram_id"], r.get("registered_at") or ""])
    await callback.answer()
    await callback.message.answer_document(
        BufferedInputFile(buf.getvalue().encode("utf-8-sig"), filename="anketalar.csv"),
        caption=f"📥 Anketalar: {len(rows)} ta")
