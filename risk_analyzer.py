def calculate_risk_score(user_data, group_r_eff=1.0):
    """
    Расчет индивидуального риска заражения/тяжести
    Учитывает: возраст, вакцинацию, хронические заболевания, иммуносупрессанты, симптомы
    """
    score = 0
    
    # Базовый риск от группы
    score += int(group_r_eff * 15)
    
    # Возрастные факторы
    age = user_data.get('age', 30)
    if age >= 65:
        score += 20
    elif age >= 50:
        score += 10
    elif age <= 5:
        score += 15
    
    # Симптомы
    temp = user_data.get('temp', 36.6)
    if temp >= 39.0:
        score += 35
    elif temp >= 38.0:
        score += 25
    elif temp >= 37.2:
        score += 15
    
    if user_data.get('cough', False):
        score += 20
    if user_data.get('contact_sick', False):
        score += 20
    if user_data.get('fatigue', False):
        score += 10
    
    extra = user_data.get('extra_symptoms', '').lower()
    if 'одышка' in extra:
        score += 20
    if 'потеря вкуса' in extra:
        score += 15
    if 'насморк' in extra:
        score += 5
    
    # Длительность болезни
    duration = user_data.get('duration', 0)
    if duration > 7:
        score = int(score * 0.7)
    elif duration > 5:
        score = int(score * 0.85)
    
    # Вакцинация (снижает риск)
    if user_data.get('vaccinated', False):
        score = int(score * 0.6)
    
    # Хронические заболевания (повышают риск)
    if user_data.get('chronic', False):
        score = int(score * 1.4)
    
    # Иммуносупрессанты (сильно повышают риск)
    if user_data.get('immunosuppressants', False):
        score = int(score * 1.3)
    
    return min(100, score)

def generate_recommendations(risk_score):
    """Генерация рекомендаций на основе уровня риска"""
    if risk_score < 20:
        return "🟢 Риск минимален. Соблюдайте гигиену."
    elif risk_score < 40:
        return "🟡 Лёгкие симптомы. Отдыхайте, пейте воду."
    elif risk_score < 60:
        return "🟠 Средний риск. При ухудшении - к врачу."
    elif risk_score < 80:
        return "🔴 Высокий риск. Покажитесь врачу."
    else:
        return "💀 КРИТИЧЕСКИЙ РИСК! СРОЧНО К ВРАЧУ!"