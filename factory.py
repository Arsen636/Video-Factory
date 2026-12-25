import os
import json
import logging
import requests
import random
from pytrends.request import TrendReq

try:
    from moviepy import ColorClip, CompositeVideoClip, TextClip
    MOVIEPY_AVAILABLE = True
except Exception as e:
    MOVIEPY_AVAILABLE = False

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_URL = "https://" + "api.groq.com/openai/v1/chat/completions"
MODEL_NAME = "qwen/qwen3.8-27b"
BOT1_USERNAME = os.getenv("BOT1_USERNAME", "market_analyst_1_bot")
BOT2_USERNAME = os.getenv("BOT2_USERNAME", "Custdev_research_bot")

# ----------------------------------------------------------------------
# 1. МОДУЛЬ АВТОМАТИЧЕСКОГО ПАРСИНГА ТРЕНДОВ (TREND SCOUT)
# ----------------------------------------------------------------------
def fetch_top_trending_topic(niche_keyword="ИИ бизнес автоматизация", geo="KZ") -> str:
    """Сканирует динамику поисковых трендов и подбирает виральную тему."""
    try:
        pytrend = TrendReq(hl='ru-RU', tz=360, timeout=(5, 10))
        suggestions = pytrend.suggestions(keyword=niche_keyword)
        if suggestions:
            top_title = suggestions[0].get('title', niche_keyword)
            return f"{top_title} в бизнесе"
    except Exception as e:
        logging.warning(f"Trend Scout API Warning: {e}")

    fallback_trends = [
        "Как ИИ-агенты заменяют отдел продаж в 2026 году",
        "Автоматизация клиентского сервиса через WhatsApp и ИИ",
        "Экономия 95% бюджета на маркетинге с помощью ИИ-ботов",
        "Как за 2 минуты проверить спрос на стартап без кода"
    ]
    return random.choice(fallback_trends)

# ----------------------------------------------------------------------
# 2. ИИ-ГЕНЕРАТОР СЦЕНАРИЕВ С ТРЕНД-КОНТЕКСТОМ
# ----------------------------------------------------------------------
PROMPT_SCRIPT_GENERATOR = """
Ты — эксперт по коротким видео.
На основе найденной трендовой темы: "{TOPIC}"
Создай 15-секундный виральный сценарий для привлечения клиентов в ИИ-ботов.

ВЫДАЙ СТРОГО JSON:
{{
  "trend_topic": "{TOPIC}",
  "title": "Заголовок видео",
  "hook": "Первые 3 секунды: завлекающий хук!",
  "body": ["Тезис 1", "Тезис 2", "Тезис 3"],
  "cta": "Призыв: Напиши слово {KEYWORD} в комментарии!",
  "keyword": "{KEYWORD}",
  "deep_link_tag": "reels_{KEYWORD}_v2"
}}
"""

def generate_viral_script_from_trend(keyword="АНАЛИЗ", lang="ru", custom_topic=None) -> dict:
    topic = custom_topic if custom_topic else fetch_top_trending_topic(geo="KZ")
    clean_key = GROQ_API_KEY.strip()

    if not clean_key:
        return {
            "trend_topic": topic,
            "title": "ИИ-Автоматизация 2026",
            "hook": f"Вот как {topic.lower()} экономит $1,000 в месяц предпринимателям!",
            "body": [
                "1. Ответ клиентам за 3 секунды 24/7",
                "2. Авто-квалификация лидов в WhatsApp",
                "3. Синхронизация с CRM и таблицами"
            ],
            "cta": f"Напиши кодовое слово {keyword} для бесплатного разбора!",
            "keyword": keyword,
            "deep_link_tag": f"reels_{keyword.lower()}_v2"
        }

    prompt = PROMPT_SCRIPT_GENERATOR.format(TOPIC=topic, KEYWORD=keyword, LANG=lang)
    headers = {"Authorization": f"Bearer {clean_key}", "Content-Type": "application/json"}
    payload = {
        "model": MODEL_NAME,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.6,
        "max_tokens": 1000
    }
    try:
        res = requests.post(GROQ_URL, json=payload, headers=headers, timeout=30)
        if res.status_code == 200:
            content = res.json()["choices"][0]["message"]["content"]
            content = content.replace("```json", "").replace("```", "").strip()
            return json.loads(content)
    except Exception as e:
        logging.error(f"Ошибка генерации сценария из тренда: {e}")

    return {
        "trend_topic": topic,
        "title": topic,
        "hook": f"Главный тренд 2026: {topic}!",
        "body": ["1. Авто-сканирование рынка", "2. Экономия 95% времени", "3. Бесплатный тест-драйв"],
        "cta": f"Напиши слово {keyword} в ЛС!",
        "keyword": keyword,
        "deep_link_tag": f"reels_{keyword.lower()}_v2"
    }

# ----------------------------------------------------------------------
# 3. АВТОМОНТАЖ И РЕНДЕР (MOVIEPY + FFMPEG)
# ----------------------------------------------------------------------
def render_vertical_video(script_data: dict, output_file="final_reels.mp4") -> str:
    if not MOVIEPY_AVAILABLE:
        print("MoviePy недоступен в окружении")
        return ""

    width, height = 540, 960
    duration = 12.0
    bg_clip = ColorClip(size=(width, height), color=(15, 23, 42), duration=duration)
    clips = [bg_clip]

    try:
        hook_text = script_data.get("hook", "Виральный ИИ-Инструмент")
        hook_clip = TextClip(text=f"{hook_text}", font_size=32, color='yellow', size=(480, None), method='caption').with_position(('center', 180)).with_duration(4.0)
        clips.append(hook_clip)
    except Exception:
        pass

    try:
        body_list = script_data.get("body", [])
        body_text = "\n\n".join([f"• {item}" for item in body_list])
        body_clip = TextClip(text=body_text, font_size=26, color='white', size=(460, None), method='caption').with_position(('center', 380)).with_start(4.0).with_duration(5.0)
        clips.append(body_clip)
    except Exception:
        pass

    try:
        cta_text = script_data.get("cta", "Напиши слово АНАЛИЗ")
        cta_clip = TextClip(text=f"{cta_text}", font_size=30, color='cyan', size=(480, None), method='caption').with_position(('center', 520)).with_start(9.0).with_duration(3.0)
        clips.append(cta_clip)
    except Exception:
        pass

    final_video = CompositeVideoClip(clips)
    final_video.write_videofile(output_file, fps=24, codec="libx264", logger=None)
    return output_file

# ----------------------------------------------------------------------
# 4. ПОЛНЫЙ АВТОМАТИЧЕСКИЙ ЦИКЛ (AUTO PIPELINE)
# ----------------------------------------------------------------------
def run_auto_factory(keyword="АНАЛИЗ"):
    print("1. Сканируем поисковые тренды...")
    script_data = generate_viral_script_from_trend(keyword=keyword)
    print(f"Тренд найден: {script_data.get('trend_topic')}")
    print(f"Хук: {script_data.get('hook')}")

    print("2. Запускаем автоматический монтаж 9:16...")
    video_file = render_vertical_video(script_data, output_file=f"reels_{keyword.lower()}.mp4")
    print(f"Видео сгенерировано: {video_file}")

    deep_link = "https://" + "t.me/" + BOT1_USERNAME + "?start=" + script_data.get('deep_link_tag')
    print("\n--- ГОТОВЫЙ ОПИСАТЕЛЬНЫЙ ПОСТ ДЛЯ СОЦСЕТЕЙ ---")
    print(f"Заголовок: {script_data.get('title')}")
    print(f"Текст поста: {script_data.get('cta')}")
    print(f"Ссылка для клика: {deep_link}")
    return video_file, script_data

if __name__ == "__main__":
    run_auto_factory(keyword="АНАЛИЗ")