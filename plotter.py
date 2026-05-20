import matplotlib.pyplot as plt
import matplotlib
matplotlib.use('Agg')

plt.rcParams['font.family'] = 'sans-serif'
plt.rcParams['font.sans-serif'] = ['Arial', 'DejaVu Sans', 'Microsoft Sans Serif', 'SimHei']
plt.rcParams['axes.unicode_minus'] = False

def calculate_risk_score_for_plot(user_data):
    score = 0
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
        score += 25
    if user_data.get('fatigue', False):
        score += 10
    extra = user_data.get('extra_symptoms', '').lower()
    if 'одышка' in extra:
        score += 20
    if 'потеря вкуса' in extra:
        score += 15
    if 'насморк' in extra:
        score += 5
    
    if user_data.get('vaccinated', False):
        score = int(score * 0.6)
    if user_data.get('chronic', False):
        score = int(score * 1.4)
    if user_data.get('immunosuppressants', False):
        score = int(score * 1.3)
    
    return min(100, score)

def plot_risk_graph(user_data, group_stats):
    if not user_data:
        plt.figure(figsize=(12, 6))
        plt.text(0.5, 0.5, 'Нет данных. Проведите опрос.', ha='center', va='center', fontsize=14)
        plt.axis('off')
        plt.savefig('risk_chart.png', dpi=150, bbox_inches='tight')
        plt.close()
        return
    
    risks = [calculate_risk_score_for_plot(data) for data in user_data.values()]
    total = len(risks)
    low = sum(1 for r in risks if r < 30)
    mid = sum(1 for r in risks if 30 <= r < 60)
    high = sum(1 for r in risks if r >= 60)
    
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14, 6))
    
    # Гистограмма
    categories = ['Низкий\n(0-29)', 'Средний\n(30-59)', 'Высокий\n(60-100)']
    values = [low, mid, high]
    colors = ['#2ecc71', '#f39c12', '#e74c3c']
    bars = ax1.bar(categories, values, color=colors, edgecolor='black', linewidth=1.5)
    for bar, val in zip(bars, values):
        if val > 0:
            ax1.text(bar.get_x() + bar.get_width()/2, bar.get_height() + 0.2, str(val), 
                    ha='center', va='bottom', fontsize=12, fontweight='bold')
    ax1.set_ylabel('Количество участников', fontsize=12)
    ax1.set_title('Распределение по зонам риска', fontsize=14, fontweight='bold')
    ax1.set_ylim(0, max(values) + 2 if max(values) > 0 else 5)
    ax1.grid(axis='y', alpha=0.3)
    
    # Круговая диаграмма
    infected = group_stats.get('infectious_persons', 0)
    healthy = total - infected
    if infected > 0 and healthy > 0:
        ax2.pie([infected, healthy], labels=[f'Заразные\n({infected})', f'Здоровые\n({healthy})'], 
                colors=['#e74c3c', '#2ecc71'], autopct='%1.0f%%', startangle=90, textprops={'fontsize': 11})
    elif infected > 0:
        ax2.pie([infected], labels=[f'Заразные\n({infected})'], colors=['#e74c3c'], autopct='%1.0f%%')
    elif healthy > 0:
        ax2.pie([healthy], labels=[f'Здоровые\n({healthy})'], colors=['#2ecc71'], autopct='%1.0f%%')
    else:
        ax2.text(0.5, 0.5, 'Нет данных', ha='center', va='center', transform=ax2.transAxes)
    ax2.set_title('Заразные (R_eff > 0.7) vs здоровые', fontsize=14, fontweight='bold')
    
    r_eff = group_stats.get('r_eff', 1.0)
    if r_eff < 0.8:
        status = "🟢 НИЗКИЙ уровень угрозы"
    elif r_eff < 1.2:
        status = "🟡 СРЕДНИЙ уровень угрозы"
    elif r_eff < 1.8:
        status = "🟠 ВЫСОКИЙ уровень угрозы"
    else:
        status = "🔴 КРИТИЧЕСКИЙ уровень угрозы"
    
    fig.suptitle(f'Эпидемиологическая ситуация в группе\n{status}', fontsize=16, fontweight='bold')
    plt.tight_layout()
    plt.savefig('risk_chart.png', dpi=150, bbox_inches='tight', facecolor='white')
    plt.close(fig)