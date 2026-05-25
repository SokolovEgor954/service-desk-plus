from aiogram import Bot, Dispatcher, types, Router
from aiogram.filters import Command
from sqlalchemy.future import select
import asyncio

from project_models import Users_in_telegram, async_session

BOT_TOKEN = "YOUR_BOT_TOKEN_HERE"
bot = Bot(token=BOT_TOKEN)
router = Router()
dp = Dispatcher()

async def send_msg(user_site_id, text_message):
    async with async_session() as session:
        user_tg_info = await session.execute(select(Users_in_telegram).filter_by(user_in_site=user_site_id))
        user_tg_info = user_tg_info.scalars().one_or_none()
        if user_tg_info and user_tg_info.user_tg_id:
            try:
                await bot.send_message(chat_id=int(user_tg_info.user_tg_id), text=text_message)
            except Exception as e:
                print(f"Помилка відправки: {e}")

@router.message(Command('start'))
async def start_handler(message: types.Message):
    await message.answer(f"Вітаємо! Для отримки сповіщень з приводу зміни статусу ваших заявок напишіть код який Ви отримати на сайті")

@router.message()
async def process_code_handler(message: types.Message):
    user_code = message.text.strip()
    user_tg_id = str(message.chat.id)
    async with async_session() as session:
        user_check = await session.execute( select(Users_in_telegram).filter_by(tg_code = user_code))
        user_check = user_check.scalars().one_or_none()
        if user_check:
            user_check.user_tg_id = user_tg_id
            session.add(user_check)
            await session.commit()
            await message.answer("Дякуємо! Будемо тримати Вас в курсі усіх подій!)")
        else:
            await message.answer("Щось пішло не так.\\nПереконайтеся що код написано вірно, або спробуйте утворити новий  на сайті {{ПОСИЛАННЯ}}")

async def start():
    dp.include_router(router)
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)

if __name__ == '__main__':
    try:
        asyncio.run(start())
    except KeyboardInterrupt:
        print("Бот вимкнений")