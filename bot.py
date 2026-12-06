
import asyncio
import logging
import re
import os
import cv2
import numpy as np
import easyocr

from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove


# ========== НАСТРОЙКИ ========== 
reader = easyocr.Reader(['ru', 'en'], gpu=False, verbose=False, download_enabled=True, model_storage_directory='./')
TOKEN = "9129110708:AAGQmbkWDz4bM9hz2qqL85BY4V2nDtdrndQ"

PRICES = {
    "1": {"name": "Classic", "price": 400},
    "2": {"name": "Premium", "price": 450},
    "3": {"name": "Бауф Негорючий", "price": 800}
}

DOPS = {
    "1": {"name": "Световые линии", "price": 3000},
    "2": {"name": "Теневой профиль", "price": 1200},
    "3": {"name": "Парящий с подсветкой", "price": 2300},
    "4": {"name": "Черная вставка", "price": 200}
}

MIN_AREA = 15
MIN_PRICE_URUS = 6000
MIN_PRICE_OTHER = 7000

bot = Bot(token=TOKEN)
dp = Dispatcher()




# ========== СОСТОЯНИЯ ==========

class CalcStates(StatesGroup):
    waiting_width = State()
    waiting_length = State()
    confirm_sizes = State()
    waiting_ceiling = State()
    waiting_dop = State()
    waiting_dop_lengths = State()
    waiting_district = State()
    add_room = State()


# ========== ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ==========

def number(text):
    found = re.findall(r"\d+(?:[.,]\d+)?", text)
    if not found:
        raise ValueError
    value = float(found[0].replace(",", "."))
    if not 0 < value <= 100:
        raise ValueError
    return value


def money(value):
    return f"{value:,.0f}".replace(",", " ") + " ₽"


async def ask_ceiling(message, state):
    await message.answer(
        "Выберите материал потолка:\n\n"
        "1 — Classic (400 ₽/м²)\n"
        "2 — Premium (450 ₽/м²)\n"
        "3 — Бауф Негорючий (800 ₽/м²)"
    )
    await state.set_state(CalcStates.waiting_ceiling)


async def ask_dops(message, state):
    await message.answer(
        "Выберите дополнительные элементы.\n"
        "Можно выбрать несколько через запятую:\n\n"
        "1 — Световые линии (3000 ₽/п.м)\n"
        "2 — Теневой профиль (1200 ₽/п.м)\n"
        "3 — Парящий с подсветкой (2300 ₽/п.м)\n"
        "4 — Черная вставка (200 ₽/п.м)\n"
        "0 — Без допов\n\n"
        "Например: 1,2,4"
    )
    await state.set_state(CalcStates.waiting_dop)


async def ask_dop_length(message, state):
    data = await state.get_data()
    keys = data["dop_keys"]
    index = data.get("dop_index", 0)

    if index < len(keys):
        key = keys[index]
        await message.answer(
            f"Введите длину элемента:\n"
            f"<b>{DOPS[key]['name']}</b>\n"
            f"В погонных метрах:",
            parse_mode="HTML"
        )
        await state.set_state(CalcStates.waiting_dop_lengths)
    else:
        await after_dops(message, state)


async def after_dops(message, state):
    data = await state.get_data()
    area = data["width"] * data["length"]

    if area <= MIN_AREA:
        kb = ReplyKeyboardMarkup(
            keyboard=[
                [KeyboardButton(text="Урус-Мартановский район")],
                [KeyboardButton(text="Другой район")]
            ],
            resize_keyboard=True
        )
        await message.answer(
            f"Площадь: {area:.2f} м².\n"
            "Укажите район:",
            reply_markup=kb
        )
        await state.set_state(CalcStates.waiting_district)
    else:
        await save_room(message, state)


async def save_room(message, state):
    data = await state.get_data()

    room = {
        "width": data["width"],
        "length": data["length"],
        "ceiling": data["ceiling"],
        "dop_lengths": data.get("dop_lengths", {}),
        "district": data.get("district", "other")
    }

    rooms = data.get("rooms", [])
    rooms.append(room)

    await state.update_data(rooms=rooms)

    kb = ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="Да, добавить помещение")],
            [KeyboardButton(text="Нет, рассчитать заказ")]
        ],
        resize_keyboard=True
    )

    await message.answer(
        f"Помещение №{len(rooms)} сохранено!\n"
        "Добавить ещё одно помещение?",
        reply_markup=kb
    )
    await state.set_state(CalcStates.add_room)


# ========== СТАРТ ==========

@dp.message(CommandStart())
async def start(message: types.Message, state: FSMContext):
    await state.clear()

    await message.answer(
        "Здравствуйте! Я калькулятор натяжных потолков ШАРП.\n\n"
        "Отправьте фото чертежа или введите ширину помещения:",
        reply_markup=ReplyKeyboardRemove()
    )

    await state.set_state(CalcStates.waiting_width)


# ========== РАСПОЗНАВАНИЕ ФОТО ==========

@dp.message(F.photo)
async def handle_photo(message: types.Message, state: FSMContext):
    await message.answer("Получил фото. Распознаю размеры...")

    file_path = f"temp_{message.from_user.id}.jpg"
    processed_path = f"processed_{message.from_user.id}.jpg"

    try:
        photo = message.photo[-1]
        file = await bot.get_file(photo.file_id)
        await bot.download_file(file.file_path, file_path)

        img = cv2.imread(file_path)

        if img is None:
            raise ValueError("Ошибка изображения")

        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        gray = cv2.convertScaleAbs(gray, alpha=1.8, beta=20)

        _, binary = cv2.threshold(
            gray, 0, 255,
            cv2.THRESH_BINARY + cv2.THRESH_OTSU
        )

        cv2.imwrite(processed_path, binary)

        result = reader.readtext(processed_path, detail=1)

        full_text = " ".join(
            text.lower()
            for box, text, conf in result
            if conf >= 0.20
        )

        print("OCR:", full_text)

        numbers = re.findall(r"\d+[.,]?\d*", full_text)

        sizes = []

        for n in numbers:
            try:
                value = float(n.replace(",", "."))
                if 0.8 <= value <= 25:
                    sizes.append(value)
            except ValueError:
                pass

        if len(sizes) < 2:
            raise ValueError("Не найдены два размера")

        await state.update_data(found_sizes=sizes)

        await message.answer(
            f"Нашёл размеры:\n\n"
            f"1 — {sizes[0]} м\n"
            f"2 — {sizes[1]} м\n\n"
            "Если правильно — напишите ДА.\n"
            "Если неправильно — введите ширину и длину через пробел.\n"
            "Например: 4.5 6.8"
        )

        await state.set_state(CalcStates.confirm_sizes)

    except Exception as e:
        print("Ошибка OCR:", e)

        await message.answer(
            "Не удалось уверенно распознать размеры.\n"
            "Введите ширину вручную:"
        )

        await state.set_state(CalcStates.waiting_width)

    finally:
        for path in (file_path, processed_path):
            if os.path.exists(path):
                os.remove(path)


# ========== ПОДТВЕРЖДЕНИЕ РАЗМЕРОВ ==========

@dp.message(CalcStates.confirm_sizes)
async def confirm_sizes(message: types.Message, state: FSMContext):
    text = message.text.strip().lower()

    if text in ("да", "дa", "верно", "правильно"):
        data = await state.get_data()
        sizes = data.get("found_sizes", [])

        if len(sizes) < 2:
            await message.answer("Введите ширину:")
            await state.set_state(CalcStates.waiting_width)
            return

        width, length = sizes[0], sizes[1]

    else:
        parts = re.findall(r"\d+(?:[.,]\d+)?", text)

        if len(parts) != 2:
            await message.answer(
                "Введите ДА или два размера через пробел."
            )
            return

        width, length = [
            float(x.replace(",", ".")) for x in parts
        ]

        if not (0 < width <= 50 and 0 < length <= 50):
            await message.answer("Проверьте размеры.")
            return

    await state.update_data(width=width, length=length)
    await ask_ceiling(message, state)


# ========== РУЧНОЙ ВВОД РАЗМЕРОВ ==========

@dp.message(CalcStates.waiting_width)
async def get_width(message: types.Message, state: FSMContext):
    try:
        width = number(message.text)

        if width > 50:
            raise ValueError

        await state.update_data(width=width)

        await message.answer("Введите длину помещения:")

        await state.set_state(CalcStates.waiting_length)

    except (ValueError, TypeError):
        await message.answer("Введите ширину числом, например 4.5")


@dp.message(CalcStates.waiting_length)
async def get_length(message: types.Message, state: FSMContext):
    try:
        length = number(message.text)

        if length > 50:
            raise ValueError

        await state.update_data(length=length)
        await ask_ceiling(message, state)

    except (ValueError, TypeError):
        await message.answer("Введите длину числом, например 6.8")


# ========== ВЫБОР ПОТОЛКА ==========

@dp.message(CalcStates.waiting_ceiling)
async def get_ceiling(message: types.Message, state: FSMContext):
    choice = message.text.strip()

    if choice not in PRICES:
        await message.answer("Выберите 1, 2 или 3.")
        return

    await state.update_data(ceiling=choice)
    await ask_dops(message, state)


# ========== ВЫБОР НЕСКОЛЬКИХ ДОПОВ ==========

@dp.message(CalcStates.waiting_dop)
async def get_dop(message: types.Message, state: FSMContext):
    text = message.text.strip()

    if text == "0":
        keys = []
    else:
        keys = [x.strip() for x in re.split(r"[,;\s]+", text) if x.strip()]

        if not keys or any(x not in DOPS for x in keys):
            await message.answer(
                "Введите номера допов от 1 до 4 через запятую.\n"
                "Например: 1,2,4\n"
                "Или 0 — без допов."
            )
            return

        if len(keys) != len(set(keys)):
            await message.answer("Один и тот же доп нельзя выбирать дважды.")
            return

    await state.update_data(
        dop_keys=keys,
        dop_index=0,
        dop_lengths={}
    )

    if not keys:
        await after_dops(message, state)
    else:
        await ask_dop_length(message, state)


# ========== ВВОД МЕТРАЖА КАЖДОГО ДОПА ==========

@dp.message(CalcStates.waiting_dop_lengths)
async def get_dop_length(message: types.Message, state: FSMContext):
    try:
        length = number(message.text)

        data = await state.get_data()
        keys = data["dop_keys"]
        index = data["dop_index"]

        key = keys[index]

        lengths = data.get("dop_lengths", {})
        lengths[key] = length

        index += 1

        await state.update_data(
            dop_lengths=lengths,
            dop_index=index
        )

        await ask_dop_length(message, state)

    except (ValueError, TypeError):
        await message.answer(
            "Введите длину числом, например 5.5 метра."
        )


# ========== ВЫБОР РАЙОНА ==========

@dp.message(CalcStates.waiting_district)
async def get_district(message: types.Message, state: FSMContext):
    text = message.text.lower()

    if "урус" in text:
        district = "urus"
    elif "другой" in text:
        district = "other"
    else:
        await message.answer(
            "Выберите Урус-Мартановский район или Другой район."
        )
        return

    await state.update_data(district=district)
    await save_room(message, state)


# ========== ДОБАВЛЕНИЕ ПОМЕЩЕНИЙ ==========

@dp.message(CalcStates.add_room)
async def add_room(message: types.Message, state: FSMContext):
    text = message.text.lower()

    if text in ("да, добавить помещение", "да", "добавить"):
        await message.answer(
            "Введите ширину следующего помещения:",
            reply_markup=ReplyKeyboardRemove()
        )
        await state.set_state(CalcStates.waiting_width)

    elif text in ("нет, рассчитать заказ", "нет", "рассчитать"):
        data = await state.get_data()
        rooms = data.get("rooms", [])

        total = 0
        report = "<b>РАСЧЁТ ЗАКАЗА ШАРП</b>\n\n"

        for i, room in enumerate(rooms, 1):

            area = room["width"] * room["length"]
            perimeter = 2 * (room["width"] + room["length"])

            ceiling = PRICES[room["ceiling"]]

            canvas_price = area * ceiling["price"]

            if area <= MIN_AREA:
                minimum = (
                    MIN_PRICE_URUS
                    if room["district"] == "urus"
                    else MIN_PRICE_OTHER
                )
                canvas_price = max(canvas_price, minimum)

            dop_total = 0
            dop_text = ""

            for key, length in room["dop_lengths"].items():
                price = length * DOPS[key]["price"]
                dop_total += price

                dop_text += (
                    f"{DOPS[key]['name']}: "
                    f"{length:g} п.м × "
                    f"{money(DOPS[key]['price'])} = "
                    f"{money(price)}\n"
                )

            room_total = canvas_price + dop_total
            total += room_total

            report += (
                f"<b>ПОМЕЩЕНИЕ №{i}</b>\n"
                f"Размер: {room['width']:g} × {room['length']:g} м\n"
                f"Площадь: {area:.2f} м²\n"
                f"Периметр: {perimeter:.2f} п.м\n\n"
                f"Потолок {ceiling['name']}: "
                f"{money(canvas_price)}\n"
            )

            if dop_text:
                report += "\n<b>Дополнительные элементы:</b>\n"
                report += dop_text

            report += (
                f"\nДопы всего: {money(dop_total)}\n"
                f"<b>Итого за помещение: {money(room_total)}</b>\n\n"
                "--------------------\n\n"
            )

        report += f"<b>ОБЩАЯ СУММА ЗАКАЗА: {money(total)}</b>"

        await message.answer(
            report,
            parse_mode="HTML",
            reply_markup=ReplyKeyboardRemove()
        )

        await state.clear()
        await message.answer("Для нового расчёта нажмите /start")

    else:
        await message.answer(
            "Выберите: Да, добавить помещение или Нет, рассчитать заказ."
        )


# ========== ЗАПУСК ==========

async def main():
    logging.basicConfig(level=logging.INFO)
    print("Бот ШАРП запущен!")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())





