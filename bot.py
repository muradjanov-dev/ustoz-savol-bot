import asyncio
import logging
import os
import sys

from aiogram import Bot, Dispatcher
from aiogram.enums import ParseMode
from aiogram.client.default import DefaultBotProperties
from aiogram.fsm.storage.memory import MemoryStorage

from config import BOT_TOKEN, SUPER_ADMINS
from database import db
from handlers import user_router, admin_router, teacher_router, registration_router, broadcast_router

# Logging sozlash
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)]
)
logger = logging.getLogger(__name__)

async def on_startup(bot: Bot):
    """Bot ishga tushganda ma'lumotlar bazasini initsializatsiya qilish"""
    logger.info("Initializing database...")
    await db.init_db()
    
    bot_info = await bot.get_me()
    logger.info(f"Bot successfully started as @{bot_info.username} (ID: {bot_info.id})")
    logger.info(f"Super Admins configured: {SUPER_ADMINS}")

    await announce_release(bot)

    # GitHub Actions'da har ~6 soatda qayta ishga tushadi - har safar xabar yubormaslik uchun
    if os.getenv("NOTIFY_STARTUP", "1") != "0":
        await notify_admins_started(bot, bot_info.username)

RELEASE_KEY = "2026-12-16-anketa-va-xabar-yuborish"
RELEASE_TEXT = (
    "🆕 <b>Botda yangi imkoniyatlar</b>\n\n"
    "📝 <b>1. Webinar anketasi</b>\n"
    "Botga kirgan har bir odam endi «Bunyodkor Oila Webinariga xush kelibsiz!» xabarini oladi va "
    "ketma-ket <b>ismi</b>, <b>telefon raqami</b> va <b>qaysi viloyatdan kuzatayotgani</b> so'raladi. "
    "To'ldirilgan har bir anketa darhol barcha adminlarga keladi.\n\n"
    "✉️ <b>2. Bitta odamga xabar</b>\n"
    "Anketa ostidagi «✉️ Xabar yozish» tugmasi yoki ⚙️ Admin Panel → 📢 Xabar yuborish → 👤 Bitta odamga "
    "(ID, @username yoki telefon bo'yicha).\n\n"
    "📢 <b>3. Hammaga xabar</b>\n"
    "⚙️ Admin Panel → 📢 Xabar yuborish → 👥 Hammaga.\n"
    "• Istalgan turdagi xabar: matn, rasm, video, ovozli xabar, audio, fayl, albom, stiker\n"
    "• Bir nechta xabarni birdaniga: ketma-ket yuborasiz, keyin «✅ Tayyor»\n"
    "• «📋 Nusxa» (bot nomidan) yoki «↪️ Forward» (asl manbasi bilan)\n"
    "• Oxirida hisobot: nechtasiga yetdi, nechtasi bloklagan\n\n"
    "📥 <b>4. Anketalar fayli</b> — 📢 Xabar yuborish → «📥 Anketalar» (Excel'da ochiladi). "
    "📊 Statistikada anketa to'ldirganlar soni ham bor.\n\n"
    "🧪 Anketani o'zingiz sinab ko'rish: /anketa"
)


async def announce_release(bot: Bot):
    """Yangilik haqida barcha adminlarga bir marta xabar (qayta ishga tushganda takrorlanmaydi)."""
    if not await db.claim_once(RELEASE_KEY):
        return
    admin_ids = set(SUPER_ADMINS)
    admin_ids.update(admin["telegram_id"] for admin in await db.get_all_admins())
    for admin_id in admin_ids:
        try:
            await bot.send_message(admin_id, RELEASE_TEXT)
        except Exception as e:
            logger.warning(f"Release note could not reach admin {admin_id}: {e}")


async def notify_admins_started(bot: Bot, bot_username: str):
    """Bot ishga tushgani haqida barcha adminlarga xabar yuborish"""
    admin_ids = set(SUPER_ADMINS)
    admin_ids.update(admin["telegram_id"] for admin in await db.get_all_admins())

    text = (
        "✅ <b>Bot endi ishlayapti!</b>\n\n"
        "Uni kanallarda e'lon qilishingiz mumkin.\n\n"
        f"🤖 @{bot_username}\n"
        f"🔗 https://t.me/{bot_username}"
    )

    for admin_id in admin_ids:
        try:
            await bot.send_message(admin_id, text)
            logger.info(f"Startup notification sent to admin {admin_id}")
        except Exception as e:
            # Admin botni hali /start qilmagan yoki bloklagan bo'lishi mumkin
            logger.warning(f"Could not notify admin {admin_id}: {e}")

async def main():
    if not BOT_TOKEN or BOT_TOKEN == "your_telegram_bot_token_here":
        logger.error("BOT_TOKEN aniqlanmadi! Iltimos .env faylini yoki muhit o'zgaruvchilarini tekshiring.")
        return

    bot = Bot(
        token=BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML)
    )
    storage = MemoryStorage()
    dp = Dispatcher(storage=storage)

    # Routerni ro'yxatga olish
    # Tartib muhim: xabar yuborish holatidagi admin xabarlari boshqa routerlarga tushmasin,
    # anketa to'ldirmaganlar esa avval ro'yxatdan o'tadi.
    dp.include_router(broadcast_router)
    dp.include_router(admin_router)
    dp.include_router(teacher_router)
    dp.include_router(registration_router)
    dp.include_router(user_router)

    dp.startup.register(on_startup)

    logger.info("Starting polling...")
    try:
        # Qayta ishga tushish oralig'ida kelgan xabarlar yo'qolmasin
        await bot.delete_webhook(drop_pending_updates=False)
        await dp.start_polling(bot)
    finally:
        await bot.session.close()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bot stopped.")
