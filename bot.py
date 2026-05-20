import asyncio
import logging
import os
import json
from datetime import datetime, timedelta
from collections import defaultdict
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import FSInputFile, ReplyKeyboardMarkup, KeyboardButton
from dotenv import load_dotenv
from openai import AsyncOpenAI

from risk_analyzer import calculate_risk_score, generate_recommendations
from plotter import plot_risk_graph

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY")

user_data = defaultdict(dict)
group_stats = {
    'total_members': 0,
    'symptomatic': 0,
    'fever': 0,
    'contacts': 0,
    'vaccinated_count': 0,
    'chronic_count': 0,
    'immunosuppressed_count': 0,
    'risk_score': 0,
    'infectious_persons': 0,
    'outbreak_risk': 0,
    'r_eff': 1.0,
    'projection_7d': 0,
    'projection_growth': 0,
    'last_update': None
}

reminders = {}

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
storage = MemoryStorage()
dp = Dispatcher(storage=storage)

# Клавиатуры
private_keyboard = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text="📋 Начать опрос")], [KeyboardButton(text="📊 Моя статистика")]],
    resize_keyboard=True
)

group_keyboard = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text="📊 Статистика группы")], [KeyboardButton(text="📋 Пройти опрос")]],
    resize_keyboard=True
)

if DEEPSEEK_API_KEY:
    client = AsyncOpenAI(api_key=DEEPSEEK_API_KEY, base_url="https://api.deepseek.com/v1")
else:
    client = None

class Form(StatesGroup):
    age = State()
    vaccine = State()
    chronic = State()
    immunosuppressants = State()
    temp = State()
    cough = State()
    contact = State()
    fatigue = State()
    duration = State()
    extra_q1 = State()
    extra_q2 = State()
    extra_q3 = State()

# ========== НАПОМИНАНИЯ ==========
async def schedule_reminder(user_id, risk_score, days=2):
    if risk_score >= 50:
        next_time = datetime.now() + timedelta(days=days)
        reminders[user_id] = {'next_reminder': next_time.timestamp(), 'last_risk': risk_score, 'reminded': False}

async def check_reminders():
    while True:
        now = datetime.now().timestamp()
        to_remove = []
        for user_id, reminder in reminders.items():
            if now >= reminder['next_reminder'] and not reminder['reminded']:
                try:
                    await bot.send_message(
                        user_id,
                        f"📢 **Напоминание о повторном опросе**\n\n"
                        f"Прошло 2 дня с момента вашего последнего опроса.\n"
                        f"Ваш прошлый уровень риска составлял {reminder['last_risk']}/100.\n\n"
                        f"Пожалуйста, пройдите опрос заново, чтобы отследить динамику вашего состояния.\n\n"
                        f"👉 Нажмите /start и выберите кнопку «📋 Начать опрос»"
                    )
                    reminders[user_id]['reminded'] = True
                    to_remove.append(user_id)
                except:
                    pass
        for user_id in to_remove:
            del reminders[user_id]
        await asyncio.sleep(21600)

# ========== ДИАГНОСТИКА ==========
def diagnose_disease(user_data):
    temp = user_data.get('temp', 36.6)
    cough = user_data.get('cough', False)
    fatigue = user_data.get('fatigue', False)
    runny_nose = user_data.get('runny_nose', False)
    taste_loss = user_data.get('taste_loss', False)
    shortness = user_data.get('shortness', False)
    
    if temp <= 37.0 and not cough and not fatigue and not runny_nose and not taste_loss and not shortness:
        return None
    
    scores = {'COVID-19': 0, 'Грипп': 0, 'ОРВИ': 0}
    
    if taste_loss:
        scores['COVID-19'] += 40
    if fatigue:
        scores['COVID-19'] += 20
    if shortness:
        scores['COVID-19'] += 20
    if cough:
        scores['COVID-19'] += 10
    
    if temp >= 38.5:
        scores['Грипп'] += 35
    elif temp >= 38.0:
        scores['Грипп'] += 20
    if cough:
        scores['Грипп'] += 20
    if fatigue:
        scores['Грипп'] += 15
    if not runny_nose:
        scores['Грипп'] += 10
    
    if runny_nose:
        scores['ОРВИ'] += 35
    if 37.0 <= temp < 38.0:
        scores['ОРВИ'] += 25
    if cough:
        scores['ОРВИ'] += 10
    if not taste_loss and not shortness:
        scores['ОРВИ'] += 15
    
    total = sum(scores.values())
    if total == 0:
        return "Недостаточно данных для определения заболевания"
    
    result = []
    for disease, score in sorted(scores.items(), key=lambda x: -x[1]):
        percent = int(score * 100 / total)
        if percent > 10:
            result.append(f"{disease}: {percent}%")
    return " / ".join(result[:2])

def calculate_infection_risk(user_data, group_r_eff):
    if user_data.get('temp', 36) > 37.0 or user_data.get('cough', False):
        return None
    base_risk = group_r_eff * 10
    if user_data.get('contact_sick', False):
        base_risk *= 2
    if user_data.get('vaccinated', False):
        base_risk *= 0.4
    if user_data.get('chronic', False):
        base_risk *= 1.4
    if user_data.get('immunosuppressants', False):
        base_risk *= 1.3
    return min(90, int(base_risk))

def get_medication_advice(user_data):
    advice = []
    temp = user_data.get('temp', 36.6)
    if temp >= 38.5:
        advice.append("🌡️ **При высокой температуре (выше 38.5°C):** Рекомендуется принять жаропонижающее средство — Парацетамол или Ибупрофен (взрослым). Внимательно следуйте инструкции по дозировке.")
    if user_data.get('cough', False):
        advice.append("🤒 **При кашле:** Для облегчения симптомов можно использовать отхаркивающие препараты — Амбробене, Лазолван или Бромгексин. При сухом кашле возможно применение Синекода (после консультации с врачом).")
    if user_data.get('runny_nose', False):
        advice.append("👃 **При насморке:** Для промывания носа используйте Аквамарис или физиологический раствор. При сильной заложенности — сосудосуживающие капли (Ксилен, Снуп), но не дольше 5 дней.")
    if user_data.get('fatigue', False):
        advice.append("😴 **При слабости и усталости:** Обеспечьте себе полноценный отдых, пейте больше тёплой жидкости (вода, чай с лимоном, морс). Для поддержки иммунитета можно принимать витамин C и витамин D.")
    if not advice:
        advice.append("✅ **Симптомов не выявлено.** Для поддержания иммунитета рекомендуется полноценный сон, проветривание помещений и приём витаминов.")
    
    advice.append("\n⚠️ **ВАЖНОЕ ПРЕДУПРЕЖДЕНИЕ:** Я не являюсь врачом. Все рекомендации носят ознакомительный характер. Перед приёмом любых лекарственных средств обязательно проконсультируйтесь с медицинским специалистом. Самолечение может быть опасным для вашего здоровья!")
    
    return "\n\n".join(advice)

# ========== РАСЧЕТЫ ==========
def calculate_infectiousness_index(user_data):
    temp = user_data.get('temp', 36.6)
    has_symptoms = (temp > 37.0 or user_data.get('cough', False) or 
                    user_data.get('runny_nose', False) or user_data.get('taste_loss', False))
    
    if not has_symptoms and not user_data.get('contact_sick', False):
        return 0.1
    
    score = 0.5
    if temp >= 39.0:
        score += 0.8
    elif temp >= 38.0:
        score += 0.5
    elif temp >= 37.2:
        score += 0.3
    
    if user_data.get('cough', False):
        score += 0.8
    if user_data.get('shortness', False):
        score += 0.5
    if user_data.get('taste_loss', False):
        score += 0.3
    
    duration = user_data.get('duration', 0)
    if duration > 7:
        score *= 0.6
    elif duration > 5:
        score *= 0.8
    
    if user_data.get('vaccinated', False):
        vaccine_effect = 0.4
        if user_data.get('chronic', False) or user_data.get('immunosuppressants', False):
            vaccine_effect = 0.7
        score *= vaccine_effect
    
    return max(0.1, min(2.0, score))

def calculate_outbreak_risk(user_data):
    infectious_users = []
    for data in user_data.values():
        inf = calculate_infectiousness_index(data)
        if inf >= 0.7:
            infectious_users.append(inf)
    
    if not infectious_users:
        return 0.5, 0
    
    total_infectiousness = sum(infectious_users)
    
    susceptible = 0
    for data in user_data.values():
        base_risk = calculate_risk_score(data, group_r_eff=1.0)
        if base_risk < 50:
            individual_susceptibility = 1.0
            if data.get('chronic', False):
                individual_susceptibility *= 1.4
            if data.get('immunosuppressants', False):
                individual_susceptibility *= 1.3
            if data.get('vaccinated', False):
                individual_susceptibility *= 0.5
            susceptible += individual_susceptibility
    
    if susceptible == 0:
        return 0.3, total_infectiousness / len(infectious_users)
    
    avg_inf = total_infectiousness / len(infectious_users)
    total = len(user_data)
    r_eff = avg_inf * (susceptible / total)
    return min(2.5, r_eff), avg_inf

def calculate_projection(current_infected, r_eff, days=7):
    if r_eff <= 0.5 or current_infected == 0:
        return 0, 0
    generations = days / 5
    projected = current_infected * (r_eff ** generations)
    growth_percent = ((projected - current_infected) / current_infected) * 100 if current_infected > 0 else 0
    return int(projected), int(growth_percent)

def update_group_stats():
    global group_stats
    total = len(user_data)
    if total == 0:
        group_stats = {k: 0 for k in group_stats}
        group_stats['last_update'] = None
        return
    group_stats['total_members'] = total
    group_stats['symptomatic'] = sum(1 for u in user_data.values() if u.get('temp', 36) > 37.0 or u.get('cough', False))
    group_stats['fever'] = sum(1 for u in user_data.values() if u.get('temp', 36) > 37.5)
    group_stats['contacts'] = sum(1 for u in user_data.values() if u.get('contact_sick', False))
    group_stats['vaccinated_count'] = sum(1 for u in user_data.values() if u.get('vaccinated', False))
    group_stats['chronic_count'] = sum(1 for u in user_data.values() if u.get('chronic', False))
    group_stats['immunosuppressed_count'] = sum(1 for u in user_data.values() if u.get('immunosuppressants', False))
    group_stats['infectious_persons'] = sum(1 for u in user_data.values() if calculate_infectiousness_index(u) >= 0.7)
    risks = [calculate_risk_score(u, group_stats.get('r_eff', 1.0)) for u in user_data.values()]
    group_stats['risk_score'] = int(sum(risks) / len(risks)) if risks else 0
    group_stats['r_eff'], _ = calculate_outbreak_risk(user_data)
    
    current_infected = group_stats['infectious_persons']
    projected, growth = calculate_projection(current_infected, group_stats['r_eff'], 7)
    group_stats['projection_7d'] = projected
    group_stats['projection_growth'] = growth
    
    group_stats['outbreak_risk'] = int(min(100, group_stats['r_eff'] * 40))
    group_stats['last_update'] = datetime.now().timestamp()

def get_r_eff_explanation(r_eff):
    text = f"📈 **R_eff (эффективное репродуктивное число) = {r_eff:.2f}**\n\n"
    
    if r_eff < 0.8:
        text += "🟢 **Интерпретация:** Эпидемический процесс **ЗАТУХАЕТ**. Каждый инфицированный человек в среднем заражает менее одного здорового. Ситуация находится под контролем.\n\n"
    elif r_eff < 1.2:
        text += "🟡 **Интерпретация:** **СТАБИЛЬНАЯ** эпидемиологическая ситуация. Каждый больной в среднем заражает примерно одного человека. Требуется наблюдение за динамикой.\n\n"
    elif r_eff < 1.8:
        text += "🟠 **Интерпретация:** **ЭПИДЕМИЧЕСКИЙ РОСТ**. Каждый инфицированный заражает более одного здорового человека. Рекомендуется усиление мер предосторожности.\n\n"
    else:
        text += "🔴 **Интерпретация:** **КРИТИЧЕСКИЙ РОСТ** заболеваемости. Каждый больной заражает двух и более человек. Требуются немедленные противоэпидемические меры.\n\n"
    
    text += "📊 **Факторы, влияющие на значение R_eff в вашей группе:**\n"
    text += "• 💉 **Вакцинированные участники** — снижают распространение инфекции на 40-60% (у людей с хроническими заболеваниями эффективность вакцинации ниже)\n"
    text += "• 🩺 **Хронические заболевания** — повышают восприимчивость к инфекции примерно на 40%\n"
    text += "• 💊 **Приём иммуносупрессантов** — повышает восприимчивость к инфекции примерно на 30%\n"
    text += "• 🤒 **Наличие кашля и высокой температуры** — значительно повышает заразность больного человека\n"
    text += "• 📆 **Длительность заболевания (более 7 дней)** — снижает заразность, так как вирусная нагрузка падает\n"
    text += "• 🦠 **Контакт с подтверждёнными больными** — увеличивает индивидуальный риск заражения в 2 раза\n"
    text += "• 👥 **Доля восприимчивых участников** (не болевших и не вакцинированных) — чем их больше, тем выше R_eff\n"
    
    return text

# ========== НОВАЯ ФУНКЦИЯ: РАСШИРЕННЫЕ РЕКОМЕНДАЦИИ ДЛЯ ГРУППЫ ==========
def get_prevention_recommendations(r_eff, infected_count, symptomatic_count, vaccinated_percent, chronic_percent, growth):
    """
    Возвращает расширенные рекомендации по предотвращению вспышки
    в зависимости от текущего уровня развития эпидпроцесса
    """
    recommendations = []
    
    # Базовые рекомендации для всех уровней
    recommendations.append("🔹 **Базовые меры профилактики (для всех уровней угрозы):**\n")
    recommendations.append("   • Регулярно мойте руки с мылом не менее 20 секунд\n")
    recommendations.append("   • Используйте антисептики на спиртовой основе\n")
    recommendations.append("   • Проветривайте помещения каждые 1-2 часа\n")
    recommendations.append("   • При кашле и чихании прикрывайте рот локтем или салфеткой\n")
    recommendations.append("   • Избегайте касания лица немытыми руками\n")
    
    # Рекомендации в зависимости от уровня R_eff
    if r_eff < 0.8:
        recommendations.append("\n🟢 **Уровень угрозы: НИЗКИЙ (R_eff < 0.8)**\n")
        recommendations.append("Эпидемический процесс затухает. Достаточно соблюдения базовых мер.\n")
        recommendations.append("📌 **Дополнительные рекомендации:**\n")
        recommendations.append("   • Продолжайте мониторинг симптомов среди участников\n")
        recommendations.append("   • Поощряйте вакцинацию непривитых участников для поддержания коллективного иммунитета\n")
        recommendations.append("   • При появлении первых симптомов у любого участника — самоизоляция и наблюдение\n")
        
    elif r_eff < 1.2:
        recommendations.append("\n🟡 **Уровень угрозы: СРЕДНИЙ (R_eff = 0.8-1.2)**\n")
        recommendations.append("Ситуация стабильная, но требует внимания.\n")
        recommendations.append("📌 **Дополнительные рекомендации:**\n")
        recommendations.append("   • Рекомендуется носить маски в помещениях при скоплении людей\n")
        recommendations.append("   • Ежедневно измеряйте температуру участникам группы\n")
        recommendations.append("   • При первых симптомах — самоизоляция и прохождение опроса\n")
        recommendations.append("   • Увеличьте частоту влажной уборки и дезинфекции поверхностей\n")
        if vaccinated_percent < 50:
            recommendations.append("   • ⚠️ Уровень вакцинации ниже 50% — рекомендуется усилить информационную работу о важности прививок\n")
        
    elif r_eff < 1.8:
        recommendations.append("\n🟠 **Уровень угрозы: ВЫСОКИЙ (R_eff = 1.2-1.8)**\n")
        recommendations.append("Зафиксирован эпидемический рост. Необходимо срочное усиление мер!\n")
        recommendations.append("📌 **НЕОБХОДИМЫЕ МЕРЫ:**\n")
        recommendations.append("   • **ОБЯЗАТЕЛЬНОЕ** использование масок для всех участников в помещениях\n")
        recommendations.append("   • Введение дистанцирования (минимум 1.5 метра между людьми)\n")
        recommendations.append("   • Регулярная дезинфекция рук и поверхностей (каждые 2 часа)\n")
        recommendations.append("   • При появлении симптомов — НЕМЕДЛЕННАЯ самоизоляция и вызов врача\n")
        recommendations.append("   • Рассмотрите возможность временного перевода встреч/мероприятий в онлайн-формат\n")
        recommendations.append("   • Участникам из групп риска (хронические заболевания) — избегать массовых скоплений\n")
        if infected_count > 3:
            recommendations.append("   • ⚠️ Выявлено несколько заразных участников — рекомендуется тестирование контактных лиц\n")
        
    else:
        recommendations.append("\n🔴 **Уровень угрозы: КРИТИЧЕСКИЙ (R_eff > 1.8)**\n")
        recommendations.append("Зафиксирован критический рост заболеваемости! Требуются экстренные действия!\n")
        recommendations.append("📌 **ЭКСТРЕННЫЕ МЕРЫ ПРЕДОТВРАЩЕНИЯ ВСПЫШКИ:**\n")
        recommendations.append("   • **ПОЛНАЯ ИЗОЛЯЦИЯ** всех заболевших участников\n")
        recommendations.append("   • **МАСКИ ДЛЯ ВСЕХ** находящихся в помещении (включая здоровых)\n")
        recommendations.append("   • **ОТМЕНА ЛИЧНЫХ ВСТРЕЧ** — временный переход на дистанционный формат\n")
        recommendations.append("   • **ЭКСТРЕННОЕ ТЕСТИРОВАНИЕ** всех контактных лиц\n")
        recommendations.append("   • **УСИЛЕННАЯ ДЕЗИНФЕКЦИЯ** всех поверхностей (каждые 1-2 часа)\n")
        recommendations.append("   • **ПРОВЕТРИВАНИЕ** помещений каждые 30 минут\n")
        recommendations.append("   • Рекомендуется вызов врача на дом при первых симптомах\n")
        recommendations.append("   • Участникам из групп риска — строгая самоизоляция до стабилизации ситуации\n")
    
    # Рекомендации по вакцинации
    if vaccinated_percent < 40:
        recommendations.append(f"\n💉 **Вакцинация:** Уровень вакцинации в группе составляет всего {vaccinated_percent}%. Для достижения коллективного иммунитета необходимо не менее 70%. Рекомендуется провести информационную кампанию о важности вакцинации.\n")
    elif vaccinated_percent >= 70:
        recommendations.append(f"\n✅ **Вакцинация:** Уровень вакцинации в группе составляет {vaccinated_percent}%, что соответствует рекомендуемому порогу коллективного иммунитета. Это значительно снижает риск распространения инфекции.\n")
    
    # Рекомендации для групп риска
    if chronic_percent > 15:
        recommendations.append(f"\n🩺 **Группы риска:** В группе {chronic_percent}% участников имеют хронические заболевания. Им рекомендуется:\n")
        recommendations.append("   • Избегать контактов с заболевшими\n")
        recommendations.append("   • При первых симптомах — немедленно обратиться к врачу\n")
        recommendations.append("   • Иметь при себе необходимые лекарства\n")
        recommendations.append("   • Рассмотреть возможность временного перехода на удалённый формат участия\n")
    
    # Рекомендации по прогнозу
    if growth > 30:
        recommendations.append(f"\n📈 **Прогноз роста:** Ожидается рост числа заболевших на {growth}% в ближайшие 7 дней. Настоятельно рекомендуется усилить все меры предосторожности и ограничить контакты.\n")
    elif growth < -20:
        recommendations.append(f"\n📉 **Положительная динамика:** Ожидается снижение числа заболевших на {abs(growth)}%. Продолжайте соблюдать рекомендованные меры для закрепления результата.\n")
    
    # Рекомендация по мониторингу
    recommendations.append("\n📋 **Мониторинг:** Рекомендуется проводить повторный опрос участников каждые 2-3 дня для отслеживания динамики. Участники с высоким уровнем риска будут получать автоматические напоминания.\n")
    
    return "\n".join(recommendations)

def get_group_recommendations(r_eff, vaccinated_percent, chronic_percent, growth):
    """Краткие рекомендации (для совместимости)"""
    if r_eff < 0.8:
        return "Ситуация под контролем. Соблюдайте базовые меры гигиены."
    elif r_eff < 1.2:
        return "Стабильная ситуация. Рекомендуется носить маски при симптомах."
    elif r_eff < 1.8:
        return "РИСК ВСПЫШКИ! Обязательные маски, дистанция, дезинфекция."
    else:
        return "КРИТИЧЕСКИЙ РИСК! Полная изоляция заболевших, маски для всех, отмена встреч."

async def send_group_stats(chat_id):
    if group_stats['total_members'] == 0:
        await bot.send_message(chat_id, "📊 **Нет данных для анализа**\n\nПока ни один участник группы не прошёл опрос.\n\n📋 Для сбора статистики нажмите кнопку «📋 Пройти опрос» и поделитесь инструкцией с участниками.", reply_markup=group_keyboard)
        return
    try:
        plot_risk_graph(user_data, group_stats)
        photo = FSInputFile('risk_chart.png')
        r_eff = group_stats.get('r_eff', 1.0)
        current_infected = group_stats.get('infectious_persons', 0)
        symptomatic = group_stats.get('symptomatic', 0)
        proj = group_stats.get('projection_7d', 0)
        growth = group_stats.get('projection_growth', 0)
        vaccinated = group_stats.get('vaccinated_count', 0)
        chronic = group_stats.get('chronic_count', 0)
        total = group_stats['total_members']
        vaccinated_percent = int(vaccinated / total * 100) if total > 0 else 0
        chronic_percent = int(chronic / total * 100) if total > 0 else 0
        
        caption = f"📊 Эпидемиологический отчёт | R_eff = {r_eff:.2f} | Заразных участников: {current_infected}"
        await bot.send_photo(chat_id, photo=photo, caption=caption, reply_markup=group_keyboard)
        
        prognosis_text = ""
        if current_infected > 0 and r_eff > 0.5:
            if growth > 0:
                prognosis_text = f"\n\n📈 **Прогноз на ближайшие 7 дней:** ожидается примерно {proj} заболевших (прирост составит +{growth}%)"
            elif growth < 0:
                prognosis_text = f"\n\n📉 **Прогноз на ближайшие 7 дней:** ожидается примерно {proj} заболевших (снижение составит {growth}%)"
            else:
                prognosis_text = f"\n\n➡️ **Прогноз на ближайшие 7 дней:** ожидается примерно {proj} заболевших (ситуация стабильна)"
        else:
            prognosis_text = "\n\n📊 **Недостаточно данных для построения прогноза.** Рекомендуется пройти опрос большему числу участников."
        
        report_text = (
            f"📊 **Развёрнутый эпидемиологический отчёт по группе**\n\n"
            f"👥 **Всего участников опроса:** {total}\n"
            f"💉 **Вакцинированных участников:** {vaccinated} ({vaccinated_percent}%)\n"
            f"🩺 **С хроническими заболеваниями:** {chronic} ({chronic_percent}%)\n"
            f"💊 **Принимающих иммуносупрессанты:** {group_stats['immunosuppressed_count']}\n"
            f"🤒 **Имеющих симптомы заболевания:** {symptomatic}\n"
            f"🌡️ **С температурой выше 37.5°C:** {group_stats['fever']}\n"
            f"🦠 **Контактировавших с больными за последние 14 дней:** {group_stats['contacts']}\n"
            f"⚠️ **Потенциально заразных в данный момент:** {current_infected}\n\n"
            f"{get_r_eff_explanation(r_eff)}"
            f"{prognosis_text}\n\n"
            f"🆘 **КРАТКИЕ РЕКОМЕНДАЦИИ:**\n{get_group_recommendations(r_eff, vaccinated_percent, chronic_percent, growth)}\n\n"
        )
        
        # Отправляем основной отчёт
        await bot.send_message(chat_id, report_text, reply_markup=group_keyboard)
        
        # Отправляем РАСШИРЕННЫЕ РЕКОМЕНДАЦИИ по предотвращению вспышки
        prevention_text = (
            f"🛡️ **РЕКОМЕНДАЦИИ ПО ПРЕДОТВРАЩЕНИЮ ВСПЫШКИ ЗАБОЛЕВАНИЯ**\n\n"
            f"{get_prevention_recommendations(r_eff, current_infected, symptomatic, vaccinated_percent, chronic_percent, growth)}"
        )
        await bot.send_message(chat_id, prevention_text, reply_markup=group_keyboard)
        
    except Exception as e:
        await bot.send_message(chat_id, f"❌ Произошла ошибка при формировании отчёта: {e}\n\nПожалуйста, попробуйте позже или обратитесь к администратору.", reply_markup=group_keyboard)

# ========== ХЕНДЛЕРЫ ==========
@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    if message.chat.type in ['group', 'supergroup']:
        await message.answer(
            "👋 **Эпидемический мониторинг**\n\n"
            "📊 Для получения **статистики группы** используйте кнопку внизу\n"
            "📋 Для **прохождения опроса** нажмите кнопку внизу и перейдите в личные сообщения с ботом\n\n"
            "📌 Статистика обновляется автоматически после каждого нового опроса.\n\n"
            "🛡️ Бот предоставляет персонализированные рекомендации по предотвращению вспышки в зависимости от текущей ситуации.",
            reply_markup=group_keyboard
        )
    else:
        await message.answer(
            "🏥 **Эпидемический мониторинг — персональный опрос**\n\n"
            "Я собираю анонимные данные о симптомах и оцениваю риск распространения заболеваний в вашей группе.\n\n"
            "📋 **Пожалуйста, пройдите опрос** — это займёт не более минуты. Нажмите на кнопку «📋 Начать опрос» ниже.\n\n"
            "⚠️ **Важно:** Все данные анонимны. Я не ставлю медицинских диагнозов. При наличии серьёзных симптомов обязательно обратитесь к врачу.",
            reply_markup=private_keyboard
        )

@dp.message(F.text == "📊 Статистика группы")
async def button_stats(message: types.Message):
    await send_group_stats(message.chat.id)

@dp.message(F.text == "📋 Пройти опрос")
async def button_survey_link(message: types.Message):
    await message.answer(
        "📋 **Как пройти опрос и попасть в статистику группы**\n\n"
        "1️⃣ Напишите боту в личную переписку: @EPID84896_bot\n"
        "2️⃣ Нажмите кнопку **«📋 Начать опрос»**\n"
        "3️⃣ Ответьте на 12 вопросов о вашем состоянии здоровья, симптомах, вакцинации и наличии хронических заболеваний\n\n"
        "✅ После завершения опроса ваши анонимные данные автоматически появятся в общей статистике группы.\n\n"
        "🔄 Для отслеживания динамики рекомендуется проходить опрос каждые 2-3 дня.",
        reply_markup=group_keyboard
    )

@dp.message(F.text == "📋 Начать опрос")
async def start_survey(message: types.Message, state: FSMContext):
    if message.chat.type != "private":
        await message.answer("📌 Для прохождения опроса, пожалуйста, напишите мне в личные сообщения: @EPID84896_bot", reply_markup=group_keyboard)
        return
    await state.clear()
    user_id = message.from_user.id
    if user_id in user_data and user_data[user_id].get('collected_at'):
        if datetime.now().timestamp() - user_data[user_id]['collected_at'] < 86400:
            await message.answer("🔄 **Ваши данные уже были собраны сегодня**\n\nОбновить информацию можно будет через 24 часа. Это ограничение введено для отслеживания динамики состояния.\n\nЕсли ваше состояние ухудшилось, пожалуйста, обратитесь к врачу.", reply_markup=private_keyboard)
            return
    await message.answer(
        "📋 **Опрос состояния здоровья**\n\n"
        "Я задам вам 12 вопросов. Пожалуйста, отвечайте честно — это поможет точнее оценить эпидемиологическую ситуацию.\n\n"
        "⬇️ **Начинаем опрос** ⬇️",
        reply_markup=private_keyboard
    )
    await message.answer("🎂 **Вопрос 1 из 12: Сколько вам полных лет?**\n\n_(Пожалуйста, введите число, например: 25)_", reply_markup=private_keyboard)
    await state.set_state(Form.age)

@dp.message(Form.age)
async def q_age(message: types.Message, state: FSMContext):
    try:
        age = int(message.text)
        if 0 <= age <= 120:
            await state.update_data(age=age)
            await message.answer("💉 **Вопрос 2 из 12: Делали ли вы прививку от гриппа или COVID-19 в текущем сезоне?**\n\n_(Пожалуйста, ответьте: Да / Нет)_\n\nЭто поможет оценить уровень коллективного иммунитета в группе.", reply_markup=private_keyboard)
            await state.set_state(Form.vaccine)
        else:
            raise ValueError
    except:
        await message.answer("❌ **Некорректный ввод.** Пожалуйста, введите целое число от 0 до 120.", reply_markup=private_keyboard)

@dp.message(Form.vaccine)
async def q_vaccine(message: types.Message, state: FSMContext):
    val = message.text.lower() in ['да', 'yes', 'true', 'есть', '+', 'ага', 'да', 'конечно', 'разумеется']
    await state.update_data(vaccinated=val)
    await message.answer("🩺 **Вопрос 3 из 12: Есть ли у вас хронические или аутоиммунные заболевания?**\n\n_(Например: сахарный диабет, ревматоидный артрит, заболевания щитовидной железы, онкологические заболевания, ВЗК и т.д.)_\n\n_(Пожалуйста, ответьте: Да / Нет)_\n\nЛюди с хроническими заболеваниями находятся в группе повышенного риска.", reply_markup=private_keyboard)
    await state.set_state(Form.chronic)

@dp.message(Form.chronic)
async def q_chronic(message: types.Message, state: FSMContext):
    val = message.text.lower() in ['да', 'yes', 'true', 'есть', '+', 'ага', 'да', 'конечно']
    await state.update_data(chronic=val)
    await message.answer("💊 **Вопрос 4 из 12: Принимаете ли вы иммуносупрессивные препараты?**\n\n_(Например: метотрексат, ритуксимаб, преднизолон, азатиоприн, циклоспорин и другие препараты, подавляющие иммунитет)_\n\n_(Пожалуйста, ответьте: Да / Нет)_\n\nЭти препараты могут снижать эффективность вакцинации и повышать восприимчивость к инфекциям.", reply_markup=private_keyboard)
    await state.set_state(Form.immunosuppressants)

@dp.message(Form.immunosuppressants)
async def q_immuno(message: types.Message, state: FSMContext):
    val = message.text.lower() in ['да', 'yes', 'true', 'есть', '+', 'ага', 'да', 'конечно']
    await state.update_data(immunosuppressants=val)
    await message.answer("🌡️ **Вопрос 5 из 12: Какая у вас температура тела в данный момент?**\n\n_(Пожалуйста, введите число, например: 36.6)_\n\nТемпература является одним из ключевых маркеров инфекционного процесса.", reply_markup=private_keyboard)
    await state.set_state(Form.temp)

@dp.message(Form.temp)
async def q_temp(message: types.Message, state: FSMContext):
    try:
        temp = float(message.text.replace(',', '.'))
        await state.update_data(temp=temp)
        await message.answer("🤒 **Вопрос 6 из 12: Есть ли у вас кашель?**\n\n_(Пожалуйста, ответьте: Да / Нет)_\n\nКашель — один из основных путей передачи респираторных инфекций.", reply_markup=private_keyboard)
        await state.set_state(Form.cough)
    except:
        await message.answer("❌ **Некорректный ввод.** Пожалуйста, введите число, например: 36.6", reply_markup=private_keyboard)

@dp.message(Form.cough)
async def q_cough(message: types.Message, state: FSMContext):
    val = message.text.lower() in ['да', 'yes', 'true', 'есть', '+', 'ага', 'да', 'конечно']
    await state.update_data(cough=val)
    await message.answer("🦠 **Вопрос 7 из 12: Был ли у вас за последние 14 дней контакт с человеком, у которого подтверждено респираторное заболевание (температура, кашель, насморк)?**\n\n_(Пожалуйста, ответьте: Да / Нет)_\n\nЭто важный фактор для оценки риска инфицирования.", reply_markup=private_keyboard)
    await state.set_state(Form.contact)

@dp.message(Form.contact)
async def q_contact(message: types.Message, state: FSMContext):
    val = message.text.lower() in ['да', 'yes', 'true', 'есть', '+', 'ага', 'да', 'конечно']
    await state.update_data(contact=val)
    await message.answer("😴 **Вопрос 8 из 12: Чувствуете ли вы необычную слабость или повышенную утомляемость?**\n\n_(Пожалуйста, ответьте: Да / Нет)_\n\nСлабость часто является ранним симптомом инфекционных заболеваний.", reply_markup=private_keyboard)
    await state.set_state(Form.fatigue)

@dp.message(Form.fatigue)
async def q_fatigue(message: types.Message, state: FSMContext):
    val = message.text.lower() in ['да', 'yes', 'true', 'есть', '+', 'ага', 'да', 'конечно']
    await state.update_data(fatigue=val)
    await message.answer("📆 **Вопрос 9 из 12: Как долго вы ощущаете описанные выше симптомы (если они у вас есть)?**\n\n_(Если симптомов нет, просто введите 0)_\n\n_(Пожалуйста, введите число — количество дней)_", reply_markup=private_keyboard)
    await state.set_state(Form.duration)

@dp.message(Form.duration)
async def q_duration(message: types.Message, state: FSMContext):
    try:
        days = int(message.text)
        if 0 <= days <= 60:
            await state.update_data(duration=days)
            await message.answer("👃 **Вопрос 10 из 12: Есть ли у вас насморк или заложенность носа?**\n\n_(Пожалуйста, ответьте: Да / Нет)_", reply_markup=private_keyboard)
            await state.set_state(Form.extra_q1)
        else:
            raise ValueError
    except:
        await message.answer("❌ **Некорректный ввод.** Пожалуйста, введите число от 0 до 60.", reply_markup=private_keyboard)

@dp.message(Form.extra_q1)
async def q_extra1(message: types.Message, state: FSMContext):
    val = message.text.lower() in ['да', 'yes', 'true', 'есть', '+', 'ага', 'да', 'конечно']
    await state.update_data(runny_nose=val)
    await message.answer("👃 **Вопрос 11 из 12: Отмечаете ли вы потерю вкуса или обоняния?**\n\n_(Пожалуйста, ответьте: Да / Нет)_\n\nЭтот симптом часто ассоциирован с COVID-19.", reply_markup=private_keyboard)
    await state.set_state(Form.extra_q2)

@dp.message(Form.extra_q2)
async def q_extra2(message: types.Message, state: FSMContext):
    val = message.text.lower() in ['да', 'yes', 'true', 'есть', '+', 'ага', 'да', 'конечно']
    await state.update_data(taste_loss=val)
    await message.answer("🫁 **Вопрос 12 из 12: Испытываете ли вы одышку или затруднение дыхания?**\n\n_(Пожалуйста, ответьте: Да / Нет)_\n\nЭто важный симптом, требующий внимания.", reply_markup=private_keyboard)
    await state.set_state(Form.extra_q3)

@dp.message(Form.extra_q3)
async def finish(message: types.Message, state: FSMContext):
    val = message.text.lower() in ['да', 'yes', 'true', 'есть', '+', 'ага', 'да', 'конечно']
    await state.update_data(shortness=val)
    
    data = await state.get_data()
    user_id = message.from_user.id
    
    extra_symptoms = ""
    if data.get('runny_nose'):
        extra_symptoms += "насморк "
    if data.get('taste_loss'):
        extra_symptoms += "потеря вкуса "
    if data.get('shortness'):
        extra_symptoms += "одышка "
    
    user_data[user_id] = {
        'age': data.get('age', 30),
        'vaccinated': data.get('vaccinated', False),
        'chronic': data.get('chronic', False),
        'immunosuppressants': data.get('immunosuppressants', False),
        'temp': data.get('temp', 36.6),
        'cough': data.get('cough', False),
        'contact_sick': data.get('contact', False),
        'fatigue': data.get('fatigue', False),
        'duration': data.get('duration', 0),
        'extra_symptoms': extra_symptoms,
        'runny_nose': data.get('runny_nose', False),
        'taste_loss': data.get('taste_loss', False),
        'shortness': data.get('shortness', False),
        'collected_at': datetime.now().timestamp()
    }
    
    update_group_stats()
    r_eff = group_stats.get('r_eff', 1.0)
    risk_score = calculate_risk_score(user_data[user_id], r_eff)
    
    await schedule_reminder(user_id, risk_score, days=2)
    
    diagnosis = diagnose_disease(user_data[user_id])
    infection_risk = calculate_infection_risk(user_data[user_id], r_eff)
    
    if diagnosis:
        result_text = f"🩺 **Предположительный диагноз (на основе симптомов):** {diagnosis}\n\n⚠️ **Внимание:** Это не окончательный медицинский диагноз. Пожалуйста, обратитесь к врачу для подтверждения."
    elif infection_risk is not None:
        result_text = f"⚠️ **Оценка риска заражения от окружающих:** {infection_risk}%\n\nВы не указали активных симптомов, но существует вероятность инфицирования при контакте с больными."
    else:
        result_text = "✅ **Симптомов заболевания не выявлено.** На данный момент вы здоровы."
    
    med_advice = get_medication_advice(user_data[user_id])
    
    if risk_score >= 50:
        reminder_text = "\n\n📢 **Плановое напоминание:** Через 2 дня я пришлю вам уведомление с предложением пройти повторный опрос для отслеживания динамики вашего состояния."
    else:
        reminder_text = "\n\n✅ **Напоминания отключены.** Ваш уровень риска оценивается как низкий. Повторный опрос не требуется."
    
    risk_warning = ""
    if user_data[user_id].get('chronic') and user_data[user_id].get('immunosuppressants'):
        risk_warning = "\n\n🔴 **ВЫ НАХОДИТЕСЬ В ГРУППЕ КРИТИЧЕСКОГО РИСКА!** У вас диагностировано хроническое заболевание И вы принимаете иммуносупрессивные препараты. Пожалуйста, будьте предельно внимательны к своему здоровью и при появлении любых симптомов немедленно обращайтесь к врачу."
    elif user_data[user_id].get('chronic'):
        risk_warning = "\n\n⚠️ **ВНИМАНИЕ!** У вас есть хроническое заболевание, что относит вас к группе повышенного риска. Рекомендуется особенно тщательно соблюдать меры профилактики."
    elif user_data[user_id].get('immunosuppressants'):
        risk_warning = "\n\n⚠️ **ВНИМАНИЕ!** Вы принимаете иммуносупрессивные препараты, что может снижать эффективность вакцинации и повышать восприимчивость к инфекциям. Пожалуйста, проконсультируйтесь с вашим лечащим врачом."
    
    await message.answer(
        f"✅ **Опрос успешно завершён!**\n\n"
        f"📊 **Ваш персональный уровень риска:** {risk_score} из 100\n"
        f"{result_text}\n\n"
        f"{med_advice}"
        f"{reminder_text}"
        f"{risk_warning}\n\n"
        f"📊 **Статистика всей группы** доступна администратору по кнопке в групповом чате.",
        reply_markup=private_keyboard
    )
    
    await state.clear()

@dp.message(F.text == "📊 Моя статистика")
async def my_stats(message: types.Message):
    user_id = message.from_user.id
    if user_id not in user_data:
        await message.answer("❌ **Нет данных для отображения**\n\nПожалуйста, сначала пройдите опрос, нажав на кнопку «📋 Начать опрос».", reply_markup=private_keyboard)
        return
    
    data = user_data[user_id]
    r_eff = group_stats.get('r_eff', 1.0)
    score = calculate_risk_score(data, r_eff)
    
    diagnosis = diagnose_disease(data)
    infection_risk = calculate_infection_risk(data, r_eff)
    
    if diagnosis:
        result_text = f"🩺 **Предположительный диагноз:** {diagnosis}"
    elif infection_risk is not None:
        result_text = f"⚠️ **Риск заражения от окружающих:** {infection_risk}%"
    else:
        result_text = "✅ **Вы здоровы** (симптомы не выявлены)"
    
    await message.answer(
        f"📊 **Ваша персональная статистика**\n\n"
        f"🎂 **Возраст:** {data.get('age', 'не указан')} лет\n"
        f"💉 **Вакцинация в текущем сезоне:** {'Да' if data.get('vaccinated') else 'Нет'}\n"
        f"🩺 **Хронические заболевания:** {'Да' if data.get('chronic') else 'Нет'}\n"
        f"💊 **Приём иммуносупрессантов:** {'Да' if data.get('immunosuppressants') else 'Нет'}\n"
        f"📆 **Длительность симптомов (при наличии):** {data.get('duration', 0)} дней\n"
        f"📈 **Уровень риска:** {score} из 100\n"
        f"{result_text}",
        reply_markup=private_keyboard
    )

async def main():
    print("✅ Эпидемический бот успешно запущен!")
    print("📌 Личные сообщения: @EPID84896_bot")
    print("📌 Групповые команды: статистика по кнопке внизу")
    print("📌 Добавлены расширенные рекомендации по предотвращению вспышки")
    asyncio.create_task(check_reminders())
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())